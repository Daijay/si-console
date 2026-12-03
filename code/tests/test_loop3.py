# Loop 3 tests: cost-cap enforcement, vault watcher start, worker
# escalation. No real model, no Pi, no network. The vault and the
# telemetry database are temp folders. The model is faked.
"""Loop 3: cost cap, vault watcher, worker escalation."""

import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import bridge, config, coordinator, models, router, telemetry
from si_console.coordinator import run_task
from si_console.errors import ModelError
from si_console.guard import GuardState
from si_console.vault import (
    TaskNote,
    create_task,
    list_tasks,
    new_task_body,
    read_note,
    update_status,
)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Point the vault, the telemetry database and the state store at
    temp folders. The state store matters: the watcher test writes
    state.json, and it must never touch the real code/state.json."""
    from si_console.state_store import StateStore

    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "TELEMETRY_PATH", tmp_path / "telemetry.db")
    monkeypatch.setattr(config, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(config, "DEEPSEEK_DAILY_CAP_USD", 5.0)
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(bridge, "state_store", store)
    monkeypatch.setattr(coordinator, "state_store", store)
    return root


def _make_task(task_id="2026-12-02-loop3-001", agent="coordinator", task_type="signal"):
    note = TaskNote(
        id=task_id,
        agent=agent,
        status="queued",
        type=task_type,
        body=new_task_body(
            summary="Loop 3 test task.",
            numbers="No prices in this test.",
            next_step="Do the work.",
            deps=[],
        ),
    )
    create_task(note)
    update_status(task_id, "working")
    return note


def _reply(tool_calls=None, data=None):
    return models.ModelReply(
        text="",
        tier="coordinator",
        provider="deepseek",
        model="deepseek-flash",
        input_tokens=10,
        output_tokens=5,
        data=data,
        tool_calls=tool_calls,
    )


def _tool_call(name, args):
    return {"function": {"name": name, "arguments": json.dumps(args)}}


def _record_cost(cost: float, ts: str | None = None):
    """Record one telemetry row with the given cost and timestamp.
    The default ts is UTC with a Z suffix, exactly like production
    record(): the cap is a local-day budget but the stamp is UTC, so
    a test that writes local timestamps would mask the day-boundary
    bug (B1)."""
    from si_console.telemetry import _connect

    if ts is None:
        import time as _time

        ts = _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime())
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO model_calls (ts, kind, pane, tier, slot, provider, model,"
            " route_reason, input_tokens, output_tokens, latency_ms, cost_usd, ok, error_code)"
            " VALUES (?, 'chat', '', 'coordinator', 'deepseek-flash', 'deepseek',"
            " 'deepseek-flash', '', 10, 5, 100, ?, 1, '')",
            (ts, cost),
        )
        conn.commit()
    finally:
        conn.close()


# --- Cost cap ------------------------------------------------------------


def test_daily_cost_usd_sums_today_only(vault, tmp_path):
    """Only today's rows count toward the cap. Yesterday's spend does
    not block today's calls. All stamps are UTC with a Z suffix, like
    production record()."""
    import datetime as dt

    now_local = dt.datetime.now().astimezone()
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = start_local.astimezone(dt.timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    _record_cost(1.50, ts=(start_utc + dt.timedelta(hours=2)).strftime(fmt))
    _record_cost(2.00, ts=(start_utc + dt.timedelta(hours=3)).strftime(fmt))
    _record_cost(9.00, ts=(start_utc - dt.timedelta(hours=2)).strftime(fmt))
    assert telemetry.daily_cost_usd() == 3.50


def test_daily_cost_counts_past_500_rows(vault):
    """The cap total is a SQL aggregate with no row limit. A busy day
    with 550 calls must count all of them: the old rows(limit=500)
    sum dropped the oldest rows, so a busy day could spend past the
    cap while the check still passed. This is the B2 regression test."""
    import datetime as dt

    now_local = dt.datetime.now().astimezone()
    start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = start_local.astimezone(dt.timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    ts = (start_utc + dt.timedelta(hours=2)).strftime(fmt)
    from si_console.telemetry import _connect

    conn = _connect()
    try:
        conn.executemany(
            "INSERT INTO model_calls (ts, kind, pane, tier, slot, provider, model,"
            " route_reason, input_tokens, output_tokens, latency_ms, cost_usd, ok, error_code)"
            " VALUES (?, 'chat', 'A', 'coordinator', 'deepseek-flash', 'deepseek',"
            " 'deepseek-flash', '', 10, 5, 100, 0.01, 1, '')",
            [(ts,) for _ in range(550)],
        )
        conn.commit()
    finally:
        conn.close()
    assert telemetry.daily_cost_usd() == 5.50
    assert telemetry.daily_spend()["calls"] == 550


def test_daily_cost_counts_evening_call_stamped_next_utc_day(vault, monkeypatch):
    """The cap is a local-day budget but record() stamps ts in UTC.
    An 18:00 local call is stamped 02:00 UTC the next day; it must
    still count toward today's cap. This is the B1 regression test:
    the old local-date prefix match missed every call after 16:00
    local (UTC-8), the busiest booth hours. The test forces the
    America/Vancouver timezone, where the bug actually bites: on a
    UTC machine the evening stamp is the same UTC day, so the bug
    would not show."""
    import datetime as dt
    import os
    import time as _time

    # time.tzset does not exist on Windows. This test checks the
    # Vancouver booth timezone specifically; run it on the Pi.
    if not hasattr(_time, "tzset"):
        pytest.skip("time.tzset is Linux only")

    monkeypatch.setenv("TZ", "America/Vancouver")
    _time.tzset()
    try:
        now_local = dt.datetime.now().astimezone()
        evening_local = now_local.replace(hour=18, minute=0, second=0, microsecond=0)
        evening_utc = evening_local.astimezone(dt.timezone.utc)
        # Sanity: the evening stamp really is the next UTC day.
        assert evening_utc.date() > now_local.date()
        _record_cost(4.00, ts=evening_utc.strftime("%Y-%m-%dT%H:%M:%SZ"))
        assert telemetry.daily_cost_usd() == 4.00
    finally:
        _time.tzset()


def test_complete_raises_cost_cap_when_over_cap(vault, monkeypatch):
    """Today's spend already reaches the cap: no model call runs, and
    the error is COST_CAP_HIT, not a generic model error."""
    monkeypatch.setattr(config, "DEEPSEEK_DAILY_CAP_USD", 0.01)
    _record_cost(0.05)
    with pytest.raises(ModelError) as exc_info:
        models.complete(config.T2, "summarise this", pane="A")
    assert exc_info.value.code == "COST_CAP_HIT"
    assert "cap" in exc_info.value.message.lower()


def test_complete_below_cap_calls_the_slot(vault, monkeypatch):
    """Spend below the cap: the call proceeds to the slot, runs the
    configured slot, and records the spend. The recorded row is what
    the next cap check reads, so asserting it closes the loop."""
    monkeypatch.setattr(config, "DEEPSEEK_DAILY_CAP_USD", 5.0)
    _record_cost(0.05)

    def fake_slot(info, message, system, max_tokens, tools, schema, thinking):
        return {
            "text": "done",
            "model": "deepseek-flash",
            "input_tokens": 10,
            "output_tokens": 5,
        }

    from si_console import chat_client

    monkeypatch.setattr(
        models, "slot_info", lambda slot: {"model": "deepseek-flash", "provider": "deepseek"}
    )
    monkeypatch.setattr(chat_client, "provider_key", lambda provider: "fake-key")
    monkeypatch.setattr(models, "_call_slot", fake_slot)
    reply = models.complete(config.T2, "summarise this", pane="A")
    assert reply.text == "done"
    # The call recorded its spend (10 in, 5 out on deepseek-flash),
    # so the cap total moved past the 0.05 already recorded.
    assert telemetry.daily_cost_usd() > 0.05
    rows = telemetry.rows(limit=5)
    assert rows[0]["model"] == "deepseek-flash"
    assert rows[0]["ok"] == 1


def test_complete_narration_ignores_the_cap(vault, monkeypatch):
    """The narration tier costs nothing: it returns the message even
    when the cap is hit. A prewritten sentence must never be blocked
    by a spend limit."""
    monkeypatch.setattr(config, "DEEPSEEK_DAILY_CAP_USD", 0.01)
    _record_cost(0.05)
    reply = models.complete(config.NARRATION, "ui_w_ready", pane="A")
    assert reply.text == "ui_w_ready"


def test_coordinator_escalates_on_cost_cap_without_retry(vault, monkeypatch):
    """A model call that hits the cap escalates at once with
    COST_CAP_HIT. No retry, no 5 s sleep, no second model call: the
    cap would hit again, and the human must see the cap reason, not
    a generic API timeout after three wasted rounds."""
    _make_task()
    calls = []

    def fake_complete(*args, **kwargs):
        calls.append(1)
        raise ModelError("cap hit", code="COST_CAP_HIT", status=429)

    monkeypatch.setattr(models, "complete", fake_complete)
    result = run_task("2026-12-02-loop3-001", GuardState())
    assert len(calls) == 1
    assert result.done is False
    assert result.reason_code == "COST_CAP_HIT"
    task = read_note("2026-12-02-loop3-001")
    assert task.status == "blocked"
    assert task.risk_reason == "COST_CAP_HIT"


def test_coordinator_still_retries_other_model_errors(vault, monkeypatch):
    """Only the cap fails fast. A transient model error still gets
    its one retry, then escalates with API_TIMEOUT as before."""
    _make_task()
    calls = []

    def fake_complete(*args, **kwargs):
        calls.append(1)
        raise ModelError("boom", status=502)

    monkeypatch.setattr(models, "complete", fake_complete)
    # Skip the 5 s sleep between rounds: the retry count is what matters.
    monkeypatch.setattr(coordinator.time, "sleep", lambda seconds: None)
    result = run_task("2026-12-02-loop3-001", GuardState())
    assert len(calls) == 3
    assert result.reason_code == "API_TIMEOUT"


# --- Vault watcher --------------------------------------------------------


def test_watcher_start_and_stop(vault):
    """The watcher starts a poll thread and stops it. A second start
    is a no-op. The stop assertion reads the captured thread object,
    not _thread: stop() only clears _thread when the join succeeded,
    so asserting on _thread alone cannot fail on a stuck thread."""
    watcher = bridge.VaultWatcher(vault)
    watcher.start()
    thread = watcher._thread
    assert thread is not None and thread.is_alive()
    watcher.start()
    assert watcher._thread is thread
    watcher.stop()
    assert not thread.is_alive()
    assert watcher._thread is None


def test_watcher_scan_syncs_task_state(vault, tmp_path, monkeypatch):
    """A task note written after the watcher starts reaches state.json
    within one poll: the watcher copies the live task, so the LEDs
    and screens follow the vault without anyone asking. The fixture
    points state.json at a temp file, so this never touches the real
    code/state.json."""
    store = bridge.state_store
    watcher = bridge.VaultWatcher(vault)
    watcher.start()
    try:
        _make_task("2026-12-02-loop3-watch")
        deadline = time.time() + 5
        while time.time() < deadline:
            if store.read().get("current_task_id") == "2026-12-02-loop3-watch":
                break
            time.sleep(0.2)
        assert store.read().get("current_task_id") == "2026-12-02-loop3-watch"
        assert store.read().get("current_status") == "working"
    finally:
        watcher.stop()


# --- Worker escalation ----------------------------------------------------


def test_dispatch_worker_escalate_blocks_task(vault, monkeypatch):
    """A worker that escalates is not a result the model can fix in
    the next round. The task is blocked with WORKER_ESCALATE, and an
    escalation note exists for the human. The model is called once:
    no second round is burned on a worker that already refused."""
    from si_console import approval
    from si_console.errors import EscalationNeeded

    task_id = "2026-12-02-loop3-002"
    _make_task(task_id, agent="coordinator", task_type="signal")
    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        return _reply(
            tool_calls=[
                _tool_call(
                    "dispatch_worker",
                    {"agent": "t2", "prompt": "research XLK", "skill": "research", "task_id": task_id},
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    monkeypatch.setattr(
        router,
        "dispatch",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            EscalationNeeded("worker cannot do this")
        ),
    )
    # Approve the dispatch_worker call once, the way a green press would.
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        req = approval.read_request()
        if req and req.get("tool") == "dispatch_worker" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert pressed[0] is True
    assert calls[0] == 1
    assert result.done is False
    assert result.reason_code == "WORKER_ESCALATE"
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.risk_reason == "WORKER_ESCALATE"
    assert any(t.id == f"{task_id}-escalate" for t in list_tasks())


def test_dispatch_worker_cap_hit_escalates_cost_cap(vault, monkeypatch):
    """A worker that hits the cost cap escalates with COST_CAP_HIT,
    not WORKER_ESCALATE. The human must see the cap (wait until
    tomorrow, or raise it), not a worker refusal. The cap survives
    as the task's reason code, not just a log line inside the note."""
    from si_console import approval

    task_id = "2026-12-02-loop3-004"
    _make_task(task_id, agent="coordinator", task_type="signal")
    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        return _reply(
            tool_calls=[
                _tool_call(
                    "dispatch_worker",
                    {"agent": "t2", "prompt": "research XLK", "skill": "research", "task_id": task_id},
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    monkeypatch.setattr(
        router,
        "dispatch",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            ModelError("cap hit", code="COST_CAP_HIT", status=429)
        ),
    )
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        req = approval.read_request()
        if req and req.get("tool") == "dispatch_worker" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert pressed[0] is True
    assert calls[0] == 1
    assert result.done is False
    assert result.reason_code == "COST_CAP_HIT"
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.risk_reason == "COST_CAP_HIT"


def test_other_tool_escalate_status_does_not_block(vault, monkeypatch):
    """The worker-escalation check is gated on dispatch_worker. A
    different tool returning a dict with status "escalate" as data
    must not block the task: it is data, not a worker verdict."""
    task_id = "2026-12-02-loop3-005"
    _make_task(task_id, agent="coordinator", task_type="signal")
    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            return _reply(
                tool_calls=[
                    _tool_call(
                        "web_search",
                        {"query": "XLK sector rotation", "count": 5, "freshness": "noLimit", "lang": "en"},
                    )
                ]
            )
        return _reply(
            tool_calls=[
                _tool_call(
                    "update_task_status", {"task_id": task_id, "status": "done"}
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    # web_search returns a dict with status "escalate" as data.
    monkeypatch.setattr(
        "si_console.websearch.web_search",
        lambda *args, **kwargs: {"status": "escalate", "results": []},
    )
    result = run_task(task_id, GuardState())
    assert result.done is True
    assert read_note(task_id).status == "done"


def test_dispatch_worker_zero_path_blocks_task(vault, monkeypatch):
    """A worker with no $0 path blocks the task with WORKER_ZERO_PATH,
    the same way as an escalation."""
    from si_console import approval
    from si_console.errors import ZeroPathNeeded

    task_id = "2026-12-02-loop3-003"
    _make_task(task_id, agent="coordinator", task_type="signal")
    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        return _reply(
            tool_calls=[
                _tool_call(
                    "dispatch_worker",
                    {"agent": "t2", "prompt": "research XLK", "skill": "research", "task_id": task_id},
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    monkeypatch.setattr(
        router,
        "dispatch",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            ZeroPathNeeded("no $0 path for this")
        ),
    )
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        req = approval.read_request()
        if req and req.get("tool") == "dispatch_worker" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert calls[0] == 1
    assert result.reason_code == "WORKER_ZERO_PATH"
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.risk_reason == "WORKER_ZERO_PATH"
