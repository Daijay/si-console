# The bridge is a small Python program that connects the vault to the
# hardware. It watches the vault, updates screens and LEDs, routes
# button events, and serves a local HTTP API. It does not trade. It
# does not call an LLM for decisions. It does not call DeepSeek or
# web search. Only the bridge touches GPIO, so no agent can touch hardware.
# It watches the vault continuously, so the screens follow a change
# without anyone asking. Watch method: watchdog with inotify first,
# poll every 1 second as fallback, because the booth must keep working
# if inotify fails. Handle created, modified, deleted, and moved
# events. Debounce 200 ms after the last event. Keep a hash map of file
# path to last parsed hash and skip a file when the hash did not
# change. Ignore .tmp files. A file must be stable for 200 ms before it
# is parsed, so a half written note is never read.
# Button rule: on a button press the bridge updates the task note,
# not state.json only. The note is the truth. state.json follows.
# API rules: token protected, Bearer token from .env, home LAN only,
# off in booth mode, rate limit 10 requests per minute per token, max
# 1 claim at a time per agent. External agents can claim research and
# narration tasks only. They can never approve, never execute, never
# propose trades, never edit code, never touch GPIO, never set a task
# to done for a trade task. Those actions belong to the person at the
# buttons. Kill cancels all claims at once. A write during kill returns
# 423. Ports: bridge API 8001, dashboard 8000. Do not expose the API to
# the internet. Do not port forward it.
"""Bridge. Vault watcher, LEDs, buttons, and the external agent API."""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from si_console import approval, config, intake, outbox, parts_api, telemetry, ui_snapshot
from si_console.errors import ConsoleError, VaultError
from si_console.state_store import ClaimStore, StateStore
from si_console.vault import (
    list_tasks,
    read_note,
    update_status,
    write_research_note,
    append_log,
    write_note,
)

# --- State ---------------------------------------------------------------
# The bridge owns kill state and approval state in memory. The vault
# owns task state. state.json is a cache for the screens. If state
# and the vault disagree, the vault wins on the next scan.
kill_active = False
# Set when the kill switch is pressed. Leaving the killed state takes a
# switch reset and then one green press, so releasing the switch alone
# never restarts work.
resume_required = False
approval_pending = False
approval_task_id = ""
# One button press must have exactly one effect. The GPIO callback, the
# approval poll and the HTTP API can all reach these handlers at once.
# Without a lock, two threads can both read approval_pending=True before
# either clears it and both approve the same task.
button_lock = threading.RLock()
# Rate-limit buckets, one per token (keyed by a hash of the token,
# never the token itself). The old code kept one global list, so one
# agent could starve every other agent; the header comment already
# promised "10 requests per minute per token".
rate_hits: dict[str, list[float]] = {}
_RATE_LOCK = threading.Lock()

state_store = StateStore()
claim_store = ClaimStore()

# External agents may claim only these types. They cannot claim a
# signal task, a risk_check task, or an order task, because those lead
# to trades. The bridge enforces this by type. The list is a design
# choice that has not been tried with a real agent yet.
CLAIMABLE_TYPES = {"research", "narration"}

# Rate limit so one agent cannot flood the bridge: 10 requests per
# minute. The number is an estimate.
RATE_LIMIT_PER_MINUTE = 10


def _check_rate_limit(authorization: Optional[str] = None) -> None:
    """10 requests per minute per token. Unauthenticated callers
    share one "anon" bucket. Locking makes the check-and-append
    atomic across the thread pool."""
    key = hashlib.sha256((authorization or "anon").encode()).hexdigest()
    now = time.time()
    with _RATE_LOCK:
        hits = rate_hits.setdefault(key, [])
        while hits and hits[0] < now - 60:
            hits.pop(0)
        if len(hits) >= RATE_LIMIT_PER_MINUTE:
            raise HTTPException(status_code=429, detail="RATE_LIMIT")
        hits.append(now)


def _check_token(authorization: Optional[str]) -> None:
    """Check the Bearer token. No token, no access. Wrong token, 401.
    The token is never logged. The token is never returned."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token.")
    token = authorization[len("Bearer ") :]
    expected = config.BRIDGE_API_TOKEN
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Bad token.")


def _check_not_killed() -> None:
    if kill_active or resume_required:
        raise HTTPException(status_code=423, detail="KILL_ACTIVE_WRITE_DENY")


def _check_home_mode() -> None:
    if config.MODE == "booth":
        raise HTTPException(status_code=403, detail="API is off in booth mode.")


# --- Vault watcher -------------------------------------------------------
# The watcher keeps a hash map. If the hash did not change, skip the
# file. If the file is a .tmp file, skip it. If the file changed less
# than 200 ms ago, wait. This debounce and settle step stops a half
# written note from being parsed. The real build runs this with watchdog
# inotify. This skeleton shows the poll fallback, which is the same
# logic, one second at a time, so the team can test it without
# installing watchdog first.
class VaultWatcher:
    """Poll fallback watcher. 1 second poll, one-poll settle, hash map."""

    def __init__(self, vault_root: Path):
        self.root = vault_root
        self.hashes: dict[str, str] = {}
        self._pending: dict[str, str] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Start the poll thread. One thread, daemon, so a bridge
        shutdown never waits on it. Idempotent: a second start is a
        no-op, so the lifespan can call it once per process."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._watch_loop, name="vault-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the poll thread. Waits up to 2 s; the thread is a
        daemon, so a stuck stop never blocks shutdown. Only clears
        _thread when the join succeeded: if a scan is stuck past 2 s
        the old thread is still alive, and clearing the reference
        would let a later start() spawn a second watcher alongside
        it."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            if not self._thread.is_alive():
                self._thread = None

    def _watch_loop(self) -> None:
        """Poll every second. When a task note changes, copy the live
        task into state.json so the LEDs and screens follow the vault
        without anyone asking. A vault read failure is logged and the
        loop continues: a transient unreadable vault must not kill
        the watcher."""
        while not self._stop.is_set():
            try:
                changed = self.scan_once()
            except Exception as exc:  # noqa: BLE001 - the watcher must not die
                log.warning("vault watch scan failed: %s", exc)
                changed = []
            if changed:
                try:
                    sync_task_state()
                except Exception as exc:  # noqa: BLE001 - the watcher must not die
                    log.warning("vault watch sync failed: %s", exc)
            self._stop.wait(1.0)

    def scan_once(self) -> list[str]:
        """Scan the vault once. Returns the ids of changed task notes."""
        changed: list[str] = []
        tasks_dir = self.root / "tasks"
        if not tasks_dir.is_dir():
            return changed
        for path in sorted(tasks_dir.glob("*.md")):
            if path.suffix == ".tmp":
                continue
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            key = str(path)
            if self.hashes.get(key) == digest:
                continue
            # Settle: a digest seen for the first time is deferred to
            # the next poll, so a file mid-write (or a burst of writes)
            # is only parsed once it is stable for a full poll
            # interval. Vault writes are atomic (tmp + os.replace), so
            # a settled digest is a complete file.
            if self._pending.get(key) != digest:
                self._pending[key] = digest
                continue
            self._pending.pop(key, None)
            self.hashes[key] = digest
            changed.append(path.stem)
        return changed

    def rebuild_state(self) -> dict:
        """Rebuild state.json by scanning the vault. Called on start
        and after a crash. If the vault is unreadable, show VAULT
        ERROR and set all LEDs off, except the kill pattern.

        A bridge restart mid-wait must not drop a live proposal. If the
        coordinator left a request file for the current task, restore
        the pending approval so the green button still works.
        """
        global approval_pending, approval_task_id
        try:
            tasks = list_tasks()
        except VaultError:
            return state_store.update(last_error="VAULT ERROR")
        current = tasks[0] if tasks else None
        request = approval.read_request()
        if request and current and request.get("task_id") == current.id:
            if current.status == "working" and not current.approved_by:
                approval_pending = True
                approval_task_id = current.id
            else:
                approval.clear_request(current.id)
        return state_store.update(
            current_task_id=current.id if current else "",
            current_agent=current.agent if current else "",
            current_status=current.status if current else "",
            kill_active=kill_active,
            resume_required=resume_required,
            mode=config.MODE,
            approval_pending=approval_pending,
            lang=config.LANG,
        )


# --- Approval state ------------------------------------------------------
def _approval_is_for_request(task, request: dict) -> bool:
    """True when the note's approval was granted after this request
    was written. approved_at is microsecond ISO (the press time);
    requested_at is an epoch float (the request time). A press for
    an earlier tool predates the request. Unparseable, missing or
    naive times count as not for this request: fail closed, wait for
    a press on this request. A datetime object (a note hand edited in
    Obsidian can parse an unquoted timestamp as one) is handled by
    the same helper, not by fromisoformat, which would raise
    TypeError on it."""
    approved = approval.approved_timestamp(task.approved_at)
    if approved is None:
        return False
    try:
        requested = float(request.get("requested_at", 0))
    except (TypeError, ValueError):
        return False
    return approved > requested


def _clear_approval_state() -> None:
    """Drop the pending approval in memory and in state.json, and
    delete the coordinator's request file. Used when a press, a kill,
    an expiry or a stale request resolves the proposal."""
    global approval_pending, approval_task_id
    approval_pending = False
    approval_task_id = ""
    approval.clear_request()
    state_store.update(approval_pending=False)


def poll_approval(now: float | None = None) -> dict:
    """Locked wrapper. The poll can clear a request while a button is
    being pressed; both paths must serialize on the same lock."""
    with button_lock:
        return _poll_approval_locked(now)


def _poll_approval_locked(now: float | None = None) -> dict:
    """Check the coordinator's request file once. Called every 100 ms
    by the bridge loop, and directly by tests.

    The bridge owns the 120 s clock, the green LED and the screen, so
    one place decides expiry. The coordinator keeps a later safety
    deadline in case this process is dead. Outcomes:
      none      no request
      pending   request is live; the green button is armed
      approved  green already wrote approved_by human; request cleared
      expired   older than the timeout; task blocked HUMAN_TIMEOUT
      ignored   killed, or the task is gone/blocked/done
    """
    global approval_pending, approval_task_id
    request = approval.read_request()
    if not request:
        if approval_pending:
            _clear_approval_state()
        return {"status": "none"}
    task_id = str(request.get("task_id", ""))
    if kill_active or resume_required:
        approval.clear_request(task_id)
        _clear_approval_state()
        return {"status": "ignored", "note": "KILL ACTIVE"}
    try:
        task = read_note(task_id)
    except VaultError:
        approval.clear_request(task_id)
        _clear_approval_state()
        return {"status": "ignored", "note": "Task is gone."}
    if task.status in ("blocked", "done"):
        # A task blocked by kill, timeout or watchdog, or already done,
        # is no longer a live proposal. Never revive it with green.
        approval.clear_request(task_id)
        _clear_approval_state()
        return {"status": "ignored", "note": f"TASK {task.status.upper()}"}
    if task.approved_by == "human":
        # The approval counts only when it was granted after this
        # request was written. A stale approval from an earlier tool
        # must not clear the new request: the coordinator would see
        # an empty request file and accept without a new press. When
        # the approval predates the request, fall through to pending
        # and wait for a press on this request.
        if _approval_is_for_request(task, request):
            approval.clear_request(task_id)
            _clear_approval_state()
            return {"status": "approved", "task_id": task_id}
    if approval.is_expired(request, now=now):
        approval.clear_request(task_id)
        _clear_approval_state()
        try:
            update_status(task_id, "blocked", "HUMAN_TIMEOUT")
        except VaultError:
            pass
        return {"status": "expired", "task_id": task_id}
    if not approval_pending or approval_task_id != task_id:
        approval_pending = True
        approval_task_id = task_id
        state_store.update(
            approval_pending=True,
            current_task_id=task_id,
            current_agent=task.agent,
            current_status=task.status,
        )
    return {
        "status": "pending",
        "task_id": task_id,
        "command": request.get("command", ""),
    }


# --- Button handling -----------------------------------------------------
# Public handlers take one lock, so a press has exactly one outcome even
# when GPIO, the poll loop and the API arrive together. The private
# bodies below hold the original logic unchanged.
def on_green_press() -> dict:
    with button_lock:
        return _on_green_press_locked()


def on_red_press() -> dict:
    with button_lock:
        return _on_red_press_locked()


def on_kill(active: bool) -> dict:
    with button_lock:
        return _on_kill_locked(active)


# These functions are called by the GPIO layer, not by the API.
# One press approves one task only. It never approves all queued tasks.
# If no proposal is pending, a green press does nothing, and the
# screen shows NO PROPOSAL READY. If kill is active, a green press
# does nothing. If risk_check is fail, a green press does nothing.
def _on_green_press_locked() -> dict:
    """Green button. Approve one pending proposal, or pick the 2020
    scenario on the start screen, or resume after a kill.

    The start screen rule: green picks 2020 only before any task
    exists, and only when the screen says CHOOSE SCENARIO. Once a
    task exists, green means approve. The screen must label the
    buttons in both states, so a visitor knows what a press will do.
    """
    global approval_pending, approval_task_id, resume_required
    if kill_active:
        # The kill switch is still latched on. Green does nothing.
        # Turn the switch off first, then press green once.
        return {"status": "ignored", "note": "KILL ACTIVE"}
    if resume_required:
        # Resume path: the switch is already off (on_kill(False) ran).
        # Never auto resume. Old blocked tasks stay blocked, and no
        # proposal from before the kill can be approved by this press.
        resume_required = False
        approval_pending = False
        approval_task_id = ""
        state_store.update(
            kill_active=False, resume_required=False, approval_pending=False, last_error=""
        )
        return {"status": "resumed", "note": "New signal task will be created."}
    if not approval_pending or not approval_task_id:
        return {"status": "ignored", "note": "NO PROPOSAL READY"}
    try:
        task = read_note(approval_task_id)
    except VaultError:
        approval_pending = False
        approval.clear_request()
        return {"status": "ignored", "note": "Task is gone."}
    if task.risk_check == "fail":
        return {"status": "ignored", "note": f"RISK BLOCKED {task.risk_reason}"}
    if task.status in ("blocked", "done"):
        # A task blocked by kill, timeout or watchdog, or already done,
        # is no longer a live proposal. Never revive it with green.
        approval_pending = False
        approval_task_id = ""
        approval.clear_request(task.id)
        state_store.update(approval_pending=False)
        return {"status": "ignored", "note": f"TASK {task.status.upper()}"}
    try:
        update_status(task.id, "working", approved_by="human")
    except VaultError:
        # The task changed under us (red/kill/timeout blocked it
        # between the read and the update). The press did nothing:
        # clear the pending proposal and say so, instead of leaving
        # approval_pending True with no way for the human to know.
        # The red handler already wraps its update_status this way.
        approval_pending = False
        approval_task_id = ""
        approval.clear_request(task.id)
        state_store.update(approval_pending=False)
        return {"status": "ignored", "note": "Task is gone."}
    approval_pending = False
    approval_task_id = ""
    # Delete the request last: the coordinator must see approved_by
    # human in the note before it stops waiting.
    approval.clear_request(task.id)
    state_store.update(approval_pending=False)
    return {"status": "approved", "task_id": task.id}


def _on_red_press_locked() -> dict:
    """Red button. Reject one pending proposal, or pick the 2022
    scenario on the start screen. It does not execute anything. It
    does not change the portfolio. The coordinator routes work back
    to signal for a new proposal."""
    global approval_pending, approval_task_id
    if not approval_pending or not approval_task_id:
        return {"status": "ignored", "note": "NO PROPOSAL READY"}
    task_id = approval_task_id
    approval_pending = False
    approval_task_id = ""
    state_store.update(approval_pending=False)
    try:
        update_status(task_id, "blocked", "HUMAN_REJECT")
    except VaultError:
        approval.clear_request(task_id)
        return {"status": "ignored", "note": "Task is gone."}
    approval.clear_request(task_id)
    return {"status": "rejected", "task_id": task_id}


def _on_kill_locked(active: bool) -> dict:
    """Kill switch changed. Active means frozen. Within 200 ms the
    bridge must: set kill active, block all working tasks with
    KILL_SWITCH, stop execution, stop voice, set the kill LED
    pattern, show KILL ACTIVE, and log it. Claims are cancelled."""
    global kill_active, resume_required, approval_pending, approval_task_id
    kill_active = active
    if active:
        # Drop the pending proposal in memory too, not only in
        # state.json, or green could approve it after a resume. Also
        # delete the coordinator's request file, so a restart cannot
        # resurrect a pre-kill proposal.
        approval_pending = False
        approval_task_id = ""
        approval.clear_request()
        resume_required = True
        claim_store.release_all()
        for task in list_tasks(status="working"):
            try:
                update_status(task.id, "blocked", "KILL_SWITCH")
            except VaultError:
                continue
        state_store.update(kill_active=True, resume_required=True, approval_pending=False)
        return {"status": "killed"}
    # Switch released. Still frozen until one green press resumes.
    state_store.update(kill_active=False, resume_required=resume_required)
    return {"status": "kill released, press green to resume"}


def request_approval(task_id: str) -> dict:
    """Mark a task as waiting for the green button. The bridge lights
    the green button LED solid and shows the proposal on screen."""
    global approval_pending, approval_task_id
    if kill_active or resume_required:
        # Fail closed: no proposal is offered while frozen.
        return {"status": "ignored", "note": "KILL ACTIVE"}
    task = read_note(task_id)
    if task.status in ("blocked", "done"):
        return {"status": "ignored", "note": f"TASK {task.status.upper()}"}
    approval_pending = True
    approval_task_id = task.id
    state_store.update(approval_pending=True, current_task_id=task.id)
    return {"status": "approval_pending", "task_id": task.id}


# --- Live task state -----------------------------------------------------
def sync_task_state() -> dict:
    """Copy the live task from the vault into state.json, so the LEDs and
    screens follow the coordinator. The vault is the truth. Writes only
    when something changed. Kill and a pending approval own the state, so
    nothing is synced then. Replay tasks are written by replay.py."""
    if kill_active or resume_required or approval_pending:
        return {}
    state = state_store.read()
    tasks = [t for t in list_tasks() if not t.id.startswith("replay-")]
    working = [t for t in tasks if t.status == "working"]
    queued = [t for t in tasks if t.status == "queued"]
    current = next((t for t in tasks if t.id == state.get("current_task_id")), None)
    if working:
        target = max(working, key=lambda t: t.updated or "")
    elif queued:
        target = min(queued, key=lambda t: t.created or "")
    else:
        target = current
    fields: dict = {}
    if state.get("approval_pending"):
        fields["approval_pending"] = False  # left over from before a restart
    if target is not None:
        fields.update(
            current_task_id=target.id,
            current_agent=target.agent,
            current_status=target.status,
        )
        if state.get("replay_word"):
            # A live task takes the screens back from a finished replay.
            fields.update(replay_word="", mode=config.MODE)
    changed = {k: v for k, v in fields.items() if state.get(k) != v}
    if changed:
        state_store.update(**changed)
    return changed


# --- Approval poll loop --------------------------------------------------
_approval_thread_started = False


def _approval_loop() -> None:
    """Poll the coordinator's request file every 150 ms. One bad read
    must never stop the loop, or the green button goes dead."""
    while True:
        try:
            poll_approval()
            drain_outbox()
            sync_task_state()
        except Exception as exc:  # noqa: BLE001 - the loop must survive a bad file
            log.warning("approval poll failed: %s", exc)
        time.sleep(approval.POLL_SECONDS)


def drain_outbox() -> list[dict]:
    """Fold coordinator screen and speech events into state.json.

    Only the bridge writes state.json, so there is no race. Speech
    rendering waits for the voice model: for now the text is stored
    and the screens can show it. No free text is invented here; the
    coordinator only publishes ids resolved from strings.json.
    """
    events = outbox.drain()
    if not events:
        return events
    # The trimmed build has no speaker. Drain any speech events from an
    # earlier configuration so they cannot pile up, but do not write
    # them to state.json as if something would render them.
    if not config.VOICE_ENABLED:
        events = [e for e in events if e.get("kind") != "speech"]
        if not events:
            return events
    latest = events[-1]
    fields = {}
    if latest["kind"] == "message":
        fields["last_message_id"] = latest["id"]
        fields["last_message_lang"] = latest["lang"]
    else:
        fields["last_speech_id"] = latest["id"]
        fields["last_speech_lang"] = latest["lang"]
    state_store.update(**fields)
    return events


def _start_approval_loop() -> None:
    """Start the poll once per process. Step 2 (GPIO) will light the
    green LED from the same pending state."""
    global _approval_thread_started
    if _approval_thread_started:
        return
    _approval_thread_started = True
    threading.Thread(
        target=_approval_loop, name="approval-poll", daemon=True
    ).start()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _start_approval_loop()
    # The daily summary job. It used to have no caller at all, so the
    # summary never ran; start_scheduler is idempotent, so a second
    # lifespan start cannot raise ConflictingIdError. A scheduler
    # failure must never kill the bridge, so it only logs.
    _sched_started = False
    try:
        from si_console import scheduler as scheduler_module

        if not scheduler_module.scheduler.running:
            scheduler_module.start_scheduler()
            _sched_started = True
    except Exception as exc:  # noqa: BLE001 - scheduler is not on the boot path
        log.warning("scheduler did not start: %s", exc)
        scheduler_module = None  # type: ignore[assignment]
    # The vault watcher keeps the screens and LEDs following the vault
    # without anyone asking: an external agent or the coordinator writes
    # a note, the watcher copies the live task into state.json within
    # a second. It runs in a daemon thread and stops on shutdown.
    watcher = VaultWatcher(Path(config.VAULT_PATH))
    watcher.start()
    gpio_layer = None
    if config.GPIO_ENABLED:
        from si_console import gpio_layer as gpio_module

        gpio_layer = gpio_module.start()
    yield
    watcher.stop()
    if scheduler_module is not None and _sched_started:
        try:
            scheduler_module.stop_scheduler()
        except Exception as exc:  # noqa: BLE001 - shutdown must not fail
            log.warning("scheduler did not stop: %s", exc)
    if gpio_layer is not None:
        gpio_layer.stop()


# --- FastAPI app ---------------------------------------------------------
app = FastAPI(title="SI Console Bridge", version="0.1.0", lifespan=lifespan)


@app.get("/api/health")
def health() -> dict:
    """No auth. Check the bridge is up before claiming. If kill is
    active, do not claim. If mode is booth, do not claim."""
    state = state_store.read()
    return {
        "status": "ok",
        "mode": config.MODE,
        "kill_active": kill_active,
        "updated": state.get("updated", ""),
    }


@app.get("/health/parts")
def parts_health() -> dict:
    """Parts self-test table. No auth, like /api/health. Parts that
    cannot be tested here come back SKIPPED, never a fake PASS."""
    return {"parts": parts_api.parts_table()}


@app.get("/api/tasks")
def list_api_tasks(
    status: str = "queued",
    agent: str = "",
    authorization: Optional[str] = Header(None),
) -> dict:
    """List task notes by status. Returns ids and titles only, not
    full bodies. External agents use this to find work. They must
    not scan the vault folder directly."""
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    if status not in ("queued", "working", "blocked", "done"):
        raise HTTPException(status_code=400, detail="Bad status.")
    tasks = list_tasks(status=status, agent=agent)
    return {
        "tasks": [
            {"id": t.id, "agent": t.agent, "status": t.status, "type": t.type}
            for t in tasks
        ]
    }


@app.get("/api/tasks/{task_id}")
def get_api_task(task_id: str, authorization: Optional[str] = Header(None)) -> dict:
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    try:
        task = read_note(task_id)
    except VaultError:
        raise HTTPException(status_code=404, detail="TASK_NOT_FOUND") from None
    return {"task": task.to_frontmatter(), "body": task.body}


@app.post("/api/tasks/{task_id}/claim")
def claim_api_task(
    task_id: str,
    body: dict,
    authorization: Optional[str] = Header(None),
) -> dict:
    """Claim one queued task for one external agent. One task, one
    claim, one agent. A task already claimed returns 409. A task
    that is not research or narration returns 403."""
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    _check_not_killed()
    try:
        task = read_note(task_id)
    except VaultError:
        raise HTTPException(status_code=404, detail="TASK_NOT_FOUND") from None
    if task.type not in CLAIMABLE_TYPES:
        raise HTTPException(status_code=403, detail="CLAIM_TYPE_DENY")
    if task.status != "queued":
        raise HTTPException(status_code=409, detail="CLAIM_CONFLICT")
    agent_id = body.get("agent_id", "")
    if not agent_id:
        raise HTTPException(status_code=400, detail="agent_id is required.")
    try:
        claim = claim_store.claim(task_id, agent_id)
    except ConsoleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from None
    # The claim is created, but the vault writes below can still fail
    # (red/kill blocked the task between the read above and now, or a
    # write failure). Without a rollback the client gets a 500 with no
    # token while the task sits claimed for the 300 s TTL and nobody
    # can re-claim it. Release the claim and report the real status.
    try:
        update_status(task_id, "working")
        note = read_note(task_id)
        append_log(note, f"CLAIMED BY {agent_id}")
        write_note(note)
    except VaultError as exc:
        try:
            claim_store.release(task_id, agent_id, claim["claim_token"])
        except ConsoleError:
            pass
        status = 409 if exc.code == "bad_status" else 503
        raise HTTPException(status_code=status, detail=exc.code) from None
    return {"task_id": task_id, "claim_token": claim["claim_token"], "expires_at": claim["expires_at"]}


@app.post("/api/tasks/{task_id}/release")
def release_api_task(
    task_id: str,
    body: dict,
    authorization: Optional[str] = Header(None),
) -> dict:
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    # Hold button_lock across the whole release, from the claim release
    # through the final write_note. on_kill takes the same lock, so a
    # kill cannot land between the re-queue and the log write and be
    # clobbered back to queued by the stale copy. Without the lock the
    # re-read before the log write is still a window: a kill that lands
    # between that re-read and write_note undoes the kill.
    with button_lock:
        return _release_api_task_locked(task_id, body)


def _release_api_task_locked(task_id: str, body: dict) -> dict:
    try:
        result = claim_store.release(
            task_id, body.get("agent_id", ""), body.get("claim_token", "")
        )
    except ConsoleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from None
    if result.get("released"):
        # Re-queue first, through update_status, which re-reads the
        # note and enforces the terminal check on a fresh copy. Never
        # write back a copy read before the release: a kill that
        # blocked the task while the claim was being released would
        # be clobbered back to working, and the re-queue would then
        # undo the kill. Only a working task is re-queued, and only
        # a bad_status (it changed under us) is swallowed: a missing
        # file or a write failure is a real error and must surface.
        note = read_note(task_id)
        if note.status == "working":
            try:
                update_status(task_id, "queued")
            except VaultError as exc:
                if exc.code != "bad_status":
                    raise
        note = read_note(task_id)
        append_log(note, "CLAIM_RELEASED")
        write_note(note)
    return result


@app.post("/api/tasks/{task_id}/heartbeat")
def heartbeat_api_task(
    task_id: str,
    body: dict,
    authorization: Optional[str] = Header(None),
) -> dict:
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    _check_not_killed()
    try:
        claim = claim_store.heartbeat(
            task_id, body.get("agent_id", ""), body.get("claim_token", "")
        )
    except ConsoleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from None
    return {"task_id": task_id, "expires_at": claim["expires_at"]}


@app.post("/api/research")
def research_api_task(
    body: dict,
    authorization: Optional[str] = Header(None),
) -> dict:
    """Write a research note. The bridge sets the file name, never
    the caller. Max 20000 characters. The note is data, never
    executed: no content filter is applied to it, because a
    substring blocklist is trivially bypassed and only
    false-positives on legitimate research text. The real
    protections are the token, the rate limit, home mode, the
    kill switch, the length cap, and the bridge-set file name."""
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    _check_not_killed()
    content = body.get("content", "")
    title = body.get("title", "research")
    task_id = body.get("task_id", "")
    # The body is an untyped dict: a non-string content raised
    # TypeError at len()/`in` and answered 500. Validate first.
    if not isinstance(content, str) or not isinstance(title, str) or not isinstance(task_id, str):
        raise HTTPException(status_code=400, detail="RESEARCH_REJECT")
    if len(content) > 20000:
        raise HTTPException(status_code=400, detail="RESEARCH_REJECT")
    name = write_research_note(title, content, task_id)
    return {"file": name, "task_id": task_id}


@app.post("/api/tasks/{task_id}/report")
def report_api_task(
    task_id: str,
    body: dict,
    authorization: Optional[str] = Header(None),
) -> dict:
    """Append a report to the Log section of a claimed task only.
    It does not change status. It does not change the proposal,
    amount, ticker, or price. It does not set risk_check. It does
    not set approved_by. Max 5000 characters. No HTML, no scripts."""
    _check_token(authorization)
    _check_rate_limit(authorization)
    _check_home_mode()
    _check_not_killed()
    content = body.get("content", "")
    # The body is an untyped dict: a non-string content raised
    # TypeError at len()/lower() and answered 500. Validate first.
    if not isinstance(content, str):
        raise HTTPException(status_code=400, detail="Bad report.")
    if len(content) > 5000 or "<script" in content.lower():
        raise HTTPException(status_code=400, detail="Bad report.")
    try:
        claim_store.heartbeat(
            task_id, body.get("agent_id", ""), body.get("claim_token", "")
        )
    except ConsoleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from None
    try:
        note = read_note(task_id)
    except VaultError:
        raise HTTPException(status_code=404, detail="TASK_NOT_FOUND") from None
    if note.status in ("blocked", "done"):
        # A claim survives a red press until its TTL, so without
        # this an agent could keep appending reports to a terminally
        # blocked task. write_note has no terminal check of its own.
        raise HTTPException(status_code=409, detail="TASK_BLOCKED")
    try:
        append_log(note, f"REPORT by {body.get('agent_id', '')}: {content}")
        write_note(note)
    except VaultError as exc:
        raise HTTPException(status_code=503, detail=exc.code) from None
    return {"task_id": task_id, "reported": True}


@app.get("/api/state")
def state_api(authorization: Optional[str] = Header(None)) -> dict:
    """state.json, read only. Do not poll faster than once per second."""
    _check_token(authorization)
    _check_rate_limit(authorization)
    return state_store.read()


@app.get("/api/ui/state")
def ui_state_api(request: Request) -> dict:
    """The kiosk snapshot. Loopback only, no token, no rate limit: the
    screens poll once a second and must not be blocked by an external
    agent's requests. Read only. No approve, reject or kill route."""
    client = request.client.host if request.client else ""
    if client not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="LOOPBACK_ONLY")
    return ui_snapshot.build(state_store)


@app.get("/api/ui/telemetry")
def ui_telemetry_api(request: Request) -> dict:
    """Read-only telemetry view for the kiosk: today's spend, call
    count and the newest judge metrics. Loopback only, no token."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="LOOPBACK_ONLY")
    rows = telemetry.rows(limit=200)
    return {
        "cost": ui_snapshot._cost(rows),
        "judge": ui_snapshot._judge(rows),
        "calls": len(rows),
    }


@app.get("/api/ui/worker")
def ui_worker_api(request: Request) -> dict:
    """Last worker notes and judge metrics for the worker screen."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="LOOPBACK_ONLY")
    from si_console import vault

    notes = []
    try:
        for note in vault.list_tasks(agent="execution")[:5]:
            notes.append({"id": note.id, "status": note.status, "summary": note.proposal})
    except Exception as exc:  # noqa: BLE001 - the screen degrades, the gate does not
        log.warning("health task list failed: %s", exc)
    return {"notes": notes, "judge": ui_snapshot._judge(telemetry.rows(limit=50))}


@app.post("/api/ui/intake")
def ui_intake_api(payload: dict, request: Request) -> dict:
    """Typed intake for the on-screen Ctrl+K box. This queues a task;
    it never approves, rejects or kills anything."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="LOOPBACK_ONLY")
    text = str(payload.get("text", ""))[:200]
    return intake.submit(text)


@app.get("/api/ui/health")
def ui_health_api(request: Request) -> dict:
    """Health for the kiosk wait loop. Loopback only, like the other
    /api/ui/* routes: in home mode the bridge binds the LAN address,
    so an unauthenticated health route must not be reachable from it."""
    if (request.client.host if request.client else "") not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(status_code=403, detail="LOOPBACK_ONLY")
    return {"status": "ok", "mode": config.MODE}


# Static kiosk pages. One server, port 8001, loopback only. The pages
# are the existing mockups; js/live.js swaps the fixtures for the
# live snapshot when /api/ui/state answers. No build step.
_DASHBOARD = Path(config.PROJECT_ROOT) / "dashboard" / "mockups"
if _DASHBOARD.is_dir():
    app.mount("/ui", StaticFiles(directory=str(_DASHBOARD), html=True), name="ui")


@app.get("/")
def ui_root() -> FileResponse:
    """The mini screen is the default kiosk page."""
    return FileResponse(str(_DASHBOARD / "mini.html"))


def main() -> None:
    """Run the bridge API on port 8001. The dashboard is on 8000,
    so a dashboard crash does not take the API down. Run with:
    uvicorn si_console.bridge:app --host 127.0.0.1 --port 8001
    In home mode, bind to the LAN address for Hermes on the laptop.
    Never expose this API to the internet. Never port forward it.
    """
    import uvicorn

    uvicorn.run(app, host=config.BRIDGE_HOST, port=config.BRIDGE_PORT)
