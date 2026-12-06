# Read-only UI snapshot. Turns the real state.json, the vault, the
# approval request and telemetry into the shape the mockup screens
# already render. No approve/reject/kill route is added: screens stay
# read only and the buttons remain on GPIO.
#
# Fail safe: a malformed or unreadable source yields an "offline"
# snapshot, never a stale or half drawn screen. The browser already
# treats an unknown console_state as offline.
"""Build the GET /api/ui/state snapshot from real sources."""

from __future__ import annotations

import datetime as dt
import re

from si_console import config, state_machine, strings, telemetry
from si_console.errors import ConsoleError
from si_console.state_store import StateStore
from si_console.vault import VaultError, list_tasks

OFFLINE = {
    "console_state": "offline",
    "round": 0,
    "max_rounds": config.ROUND_LIMIT,
    "mode": config.MODE,
    "replay": config.REPLAY_SCENARIO,
    "lang": config.LANG,
    "agents": {"coord": "off", "a1": "off", "a2": "off", "guard": "off"},
    "kill_active": False,
    "resume_required": False,
    "software_freeze": False,
    "approval": None,
    "sector": None,
    "outcome": None,
    "cost": {"usd": 0.0, "cap": config.DEEPSEEK_DAILY_CAP_USD, "calls": 0},
    "judge": None,
    "faults": {"net": False, "mic": False, "models": False, "vault": True, "cost_cap": False},
    "degraded": [],
    "said": "",
}

_ROLE_LED = {
    "coordinator": "coord",
    "signal": "a1",
    "risk": "guard",
    "execution": "a2",
}


def _agents(state: dict, task) -> dict:
    base = {"coord": "off", "a1": "off", "a2": "off", "guard": "off"}
    if task is not None:
        led = _ROLE_LED.get(task.agent)
        if led:
            base[led] = {
                "queued": "queued",
                "working": "working",
                "done": "done",
                "blocked": "blocked",
            }.get(task.status, "off")
    if state.get("kill_active") or state.get("resume_required"):
        return {k: "off" for k in base}
    return base


def _approval(request: dict, task, state: dict) -> dict | None:
    if not state.get("approval_pending") or not request:
        return None
    # Priority: frozen overrides an approval. A killed console never
    # offers a green button, even if the request file is still around.
    if state.get("kill_active") or state.get("resume_required"):
        return None
    if task is None:
        return None
    try:
        requested = float(request.get("requested_at", 0))
    except (TypeError, ValueError):
        return None
    expires = requested + config.APPROVAL_TIMEOUT_SECONDS
    try:
        expires_iso = dt.datetime.fromtimestamp(expires, dt.timezone.utc).isoformat()
    except (OverflowError, ValueError, OSError):
        # A corrupt requested_at (huge value) used to raise
        # OverflowError out of build() and 500 /api/ui/state.
        return None
    seconds_left = max(0, int(expires - __import__("time").time()))
    risk = "high" if task.type == "order" else "medium"
    verdict = "ui_guard_pass" if task.risk_check == "pass" else "ui_guard_block"
    if task.id.startswith("sim-"):
        # The sim proposes a portfolio weight, not a dollar order:
        # amount is the invested weight (0..1), so "Buy 0.67 of XLK"
        # would be nonsense on the screen. The action line states the
        # weight instead, and the why line gets the real 12-month
        # ranking window the fund rules use.
        try:
            invested = float(task.amount)
        except (TypeError, ValueError):
            invested = 0.0
        if task.ticker:
            action = {"id": "ui_act_sim_buy",
                      "params": {"ticker": task.ticker, "pct": f"{invested:.0%}"}}
        else:
            action = {"id": "ui_act_sim_cash", "params": {}}
        why = {"id": "ui_why_rank",
               "params": {"ticker": task.ticker, "months": 12}}
    else:
        action = {"id": "ui_act_buy" if task.type == "order" else "ui_act_slides",
                  "params": {"ticker": task.ticker, "amount": task.amount}}
        why = {"id": "ui_why_rank", "params": {}}
    checks = [
        ["ui_chk_kill", not (state.get("kill_active") or state.get("resume_required"))],
        ["ui_chk_tool", True],
        ["ui_chk_risk_pass", task.risk_check != "fail"],
        ["ui_chk_human", True],
    ]
    return {
        "task_id": task.id,
        "agent": _ROLE_LED.get(task.agent, "coord"),
        "risk": risk,
        "action": action,
        "command": str(request.get("command", "")),
        "why": why,
        "checks": checks,
        "verdict": verdict,
        "expires_at": expires_iso,
        "secondsLeft": seconds_left,
        "timeout": config.APPROVAL_TIMEOUT_SECONDS,
        "reject_proposed": False,
    }


def _telemetry_rows() -> list[dict]:
    return telemetry.rows(limit=200)


def _cost(rows: list[dict]) -> dict:
    """Today's spend, from the same SQL aggregate the cap enforcement
    reads (telemetry.daily_spend), so the screen and the enforcement
    can never disagree. The rows argument is kept for the caller's
    signature; the spend is not computed from it."""
    spend = telemetry.daily_spend()
    return {
        "usd": spend["usd"],
        "cap": config.DEEPSEEK_DAILY_CAP_USD,
        "calls": spend["calls"],
    }


def _judge(rows: list[dict]) -> dict | None:
    """Newest judge attempt. The score is the model's own claim, not a
    measured accuracy; the screen shows it as a claim. Entropy (how spread
    out the options were) is added only when the stored values are valid.
    If the newest judge call failed, show nothing rather than an old score."""
    for row in rows:
        if row.get("kind") != "judge":
            continue
        if not row.get("ok") or row.get("confidence") is None:
            return None
        try:
            score = float(row["confidence"])
        except (TypeError, ValueError):
            return None
        if not 0.0 <= score <= 1.0:
            return None
        result = {
            "score": round(score, 4),
            "tier": str(row.get("slot", "")),
        }
        for source, target in (
            ("judge_entropy_norm", "entropy_norm"),
            ("judge_entropy_bits", "entropy_bits"),
        ):
            raw = row.get(source)
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value >= 0 and (target != "entropy_norm" or value <= 1):
                result[target] = round(value, 4)
        count = row.get("judge_probability_count")
        if count is not None:
            try:
                result["probability_count"] = int(count)
            except (TypeError, ValueError):
                pass
        return result
    return None


def _models_fault(rows: list[dict], last_error: str) -> bool:
    """True when the most recent model call failed or a model error is
    recorded in state.json. A single old failure must not leave the
    screen stuck: only the newest row decides."""
    if "API" in last_error or "MODEL" in last_error:
        return True
    for row in rows:
        return row.get("ok") == 0
    return False


def _sector(task, state: dict, approval: dict | None, judge: dict | None) -> dict | None:
    """Sector rotation checkpoint for the monitor, or None.

    Only sim tasks (id sim-<checkpoint>) carry one. The checkpoint
    date is the task's replay_date, the proposed move is the task
    proposal text the sim already wrote, confidence is the newest
    judge score, and the approval state follows the approval request
    and the task status. No holdings are recomputed here: the sim
    already decided, and the screen must show that decision, not a
    second one. A sim task that is not a checkpoint (or a non-sim
    task) yields None, so the monitor panel stays hidden."""
    if task is None or not str(task.id).startswith("sim-"):
        return None
    checkpoint = task.replay_date or str(state.get("replay", ""))
    if approval is not None:
        approval_state = "pending"
    elif task.status == "done":
        approval_state = "approved"
    elif task.status == "blocked":
        approval_state = "rejected"
    else:
        approval_state = None
    source = ""
    match = re.search(r"\((\w+) rules\)", task.proposal or "")
    if match:
        source = match.group(1)
    try:
        invested = float(task.amount)
    except (TypeError, ValueError):
        invested = 0.0
    return {
        "checkpoint": checkpoint,
        "source": source,
        "proposal": task.proposal or "",
        "ticker": task.ticker or "",
        "invested": invested,
        "confidence": judge["score"] if judge else None,
        "approval": approval_state,
    }


def build(store: StateStore | None = None, request: dict | None = None) -> dict:
    """One snapshot. Any source failure returns the offline snapshot."""
    from si_console import approval

    try:
        state = (store or StateStore()).read()
        if not state:
            return dict(OFFLINE)
        req = request if request is not None else approval.read_request()
        tasks = list_tasks()
        task = None
        task_id = state.get("current_task_id") or (req.get("task_id") if req else "")
        for candidate in tasks:
            if candidate.id == task_id:
                task = candidate
                break
        if task is None and tasks:
            task = tasks[0]
        last_error = str(state.get("last_error", "")).upper()
        # Replay drives the screen word from the recorded script. It is
        # still the same id space, and kill still wins: a frozen console
        # must never show "approve" because a recording said so.
        replay_word = str(state.get("replay_word", ""))
        in_replay = bool(replay_word)
        word = replay_word or "ui_w_ready"
        if state.get("kill_active"):
            word = "ui_w_frozen"
        elif state.get("resume_required"):
            word = "ui_w_still_frozen"
        elif "VAULT" in last_error:
            word = "ui_w_offline"
        elif (
            "STT" in last_error
            and not state.get("approval_pending")
            and (task is None or task.status in ("blocked", "done"))
        ):
            # Voice is off (STT unavailable). Show it when the console
            # is otherwise idle: an approval waiting or a live task
            # owns the word, and a task that starts later takes it
            # back. last_error is sticky, so the word stays VOICE OFF
            # while idle until voice is fixed, which is accurate.
            word = "ui_w_novoice"
        elif not in_replay and state.get("approval_pending") and task is not None:
            word = "ui_w_waiting"
        elif not in_replay and task is not None:
            word = {
                "working": "ui_w_working",
                "blocked": "ui_w_blocked",
                "done": "ui_w_done",
            }.get(task.status, "ui_w_ready")
        rows = _telemetry_rows()
        cost = _cost(rows)
        judge = _judge(rows)
        approval_snap = _approval(req, task, state)
        sector = _sector(task, state, approval_snap, judge)
        faults = {
            # No net probe exists in this build yet. Keep it false
            # rather than invent a fault; the event log is where a
            # real failure will be recorded when wired. Mic is a real
            # fault when STT is unavailable: the voice path is down.
            "net": False,
            "mic": "STT" in last_error,
            "models": _models_fault(rows, last_error),
            "vault": "VAULT" in last_error,
            "cost_cap": cost["usd"] >= cost["cap"],
        }
        snapshot = {
            "console_state": word,
            "machine_state": state_machine.from_state(state),
            "round": int(task.round) if task else 0,
            "max_rounds": config.ROUND_LIMIT,
            "mode": str(state.get("mode", config.MODE)),
            "replay": str(state.get("replay", config.REPLAY_SCENARIO)),
            "replay_word": replay_word,
            "banner": "ui_f_replay" if in_replay else "",
            "lang": str(state.get("lang", config.LANG)),
            "agents": _agents(state, task),
            "kill_active": bool(state.get("kill_active")),
            "resume_required": bool(state.get("resume_required")),
            "software_freeze": bool(state.get("software_freeze")),
            "approval": approval_snap,
            "sector": sector,
            "outcome": (
                {"id": f"ui_reason_{task.risk_reason}", "params": {}}
                if task is not None and task.risk_reason else None
            ),
            "cost": cost,
            "judge": judge,
            "faults": faults,
            # Degraded modes come from config as well as state: the
            # GPIO layer writes them to state at start, but with GPIO
            # off the layer never starts, and the screens must still
            # say what is missing. Merge both, deduped, config first.
            "degraded": list(
                dict.fromkeys(
                    [*config.degraded_summary(), *(state.get("degraded") or [])]
                )
            ),
            "said": str(state.get("last_voice_text", "")),
            "current_task_id": task.id if task else "",
            "current_status": task.status if task else "",
            "last_message_id": state.get("last_message_id", ""),
            "last_message_lang": state.get("last_message_lang", ""),
        }
        # The screen text must resolve: a broken id is a fault, not a
        # raw id painted on the kiosk.
        for key in ("last_message_id",):
            if snapshot[key] and not strings.has(snapshot[key], snapshot["lang"]):
                snapshot["faults"]["vault"] = True
        return snapshot
    except (ConsoleError, VaultError, OSError, ValueError, TypeError, OverflowError):
        return dict(OFFLINE)
