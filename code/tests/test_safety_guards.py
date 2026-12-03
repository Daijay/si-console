# Hostile-review fixes for loop 1. A task may only act on its own
# task; blocked and done are terminal; one green press authorises one
# action; the watchdog never writes while killed. Mocked DeepSeek,
# temp vault, fake clocks.
"""Safety guard tests. Mocked DeepSeek, temp vault."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, coordinator, models
from si_console.coordinator import _run_one_tool_call, run_task, serve_forever
from si_console.errors import GuardError, VaultError
from si_console.guard import GuardState
from si_console.vault import (
    TaskNote,
    create_task,
    new_task_body,
    read_note,
    update_status,
)


class _StopLoop(Exception):
    """Raised by the fake sleep to stop serve_forever after a few loops."""


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Point the vault and the approval file at a temp folder."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", root / "approval_request.json")
    return root


def _make_task(task_id, task_type="signal", agent="signal"):
    note = TaskNote(
        id=task_id,
        agent=agent,
        status="queued",
        type=task_type,
        body=new_task_body(
            summary="Test task.",
            numbers="No prices in this test.",
            next_step="Rank the sectors.",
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


def test_foreign_task_status_rejected(vault):
    """A task may not finish, block or re-queue another task. The
    call is rejected before any approval is requested, so a green
    press for this task can never authorise an action on that one."""
    own = _make_task("2026-12-02-own-001")
    victim = _make_task("2026-12-02-victim-001")
    with pytest.raises(GuardError) as exc:
        _run_one_tool_call(
            _tool_call(
                "update_task_status",
                {"task_id": "2026-12-02-victim-001", "status": "done"},
            ),
            own,
            GuardState(),
            [],
        )
    assert exc.value.code == "GUARD_BLOCK"
    assert read_note("2026-12-02-victim-001").status == "working"
    assert not (vault / "approval_request.json").exists()


def test_foreign_dispatch_rejected(vault):
    """dispatch_worker has the same task_id arg, so it gets the same
    ownership check."""
    own = _make_task("2026-12-02-own-002", agent="coordinator", task_type="order")
    _make_task("2026-12-02-victim-002")
    with pytest.raises(GuardError) as exc:
        _run_one_tool_call(
            _tool_call(
                "dispatch_worker",
                {
                    "task_id": "2026-12-02-victim-002",
                    "agent": "t2",
                    "prompt": "Summarize the notes.",
                    "skill": "summary",
                },
            ),
            own,
            GuardState(),
            [],
        )
    assert exc.value.code == "GUARD_BLOCK"


def test_foreign_task_note_write_rejected(vault):
    """vault_write to a task note is refused outright, own or foreign.
    A note written this way would bypass update_status, its terminal
    check, and the approval tag, so a write the human approved as a
    file edit could set the status to done, or change the ticker,
    amount and proposal, without a press for that action."""
    own = _make_task("2026-12-02-own-003")
    _make_task("2026-12-02-victim-003")
    for path in (
        "vault/si-console/tasks/2026-12-02-victim-003.md",
        "vault/si-console/tasks/2026-12-02-own-003.md",
        "tasks/2026-12-02-own-003.md",
    ):
        with pytest.raises(GuardError) as exc:
            _run_one_tool_call(
                _tool_call("vault_write", {"path": path, "content": "# Hijacked\n\nNot my task."}),
                own,
                GuardState(),
                [],
            )
        assert exc.value.code == "GUARD_BLOCK"
    assert "Hijacked" not in read_note("2026-12-02-victim-003").body
    assert "Hijacked" not in read_note("2026-12-02-own-003").body


def test_task_note_write_spellings_rejected(vault):
    """./, .., backslashes and a symlinked dir must not smuggle a
    task-note write past the guard. The guard resolves the path, it
    does not string-match it."""
    own = _make_task("2026-12-02-own-004")
    _make_task("2026-12-02-victim-004")
    if sys.platform == "win32":
        pytest.skip("directory symlinks need developer privilege on Windows")
    (vault / "log").symlink_to(vault / "tasks", target_is_directory=True)
    for path in (
        "vault/si-console/tasks/./2026-12-02-victim-004.md",
        "vault/si-console/log/../tasks/2026-12-02-victim-004.md",
        "vault\\si-console\\tasks\\2026-12-02-victim-004.md",
        "vault/si-console/log/2026-12-02-victim-004.md",
    ):
        with pytest.raises(GuardError) as exc:
            _run_one_tool_call(
                _tool_call("vault_write", {"path": path, "content": "# Hijacked\n"}),
                own,
                GuardState(),
                [],
            )
        assert exc.value.code == "GUARD_BLOCK"
    assert "Hijacked" not in read_note("2026-12-02-victim-004").body


def test_blocked_and_done_are_terminal(vault):
    """A task blocked by expiry, red or kill, and a task already
    done, cannot be revived by software alone. Re-queueing a done
    task would run its tool a second time with no new press."""
    _make_task("2026-12-02-blocked-001")
    update_status("2026-12-02-blocked-001", "blocked", "HUMAN_TIMEOUT")
    for target in ("queued", "working", "done"):
        with pytest.raises(VaultError) as exc:
            update_status("2026-12-02-blocked-001", target)
        assert exc.value.code == "bad_status"
    assert read_note("2026-12-02-blocked-001").status == "blocked"
    _make_task("2026-12-02-done-001")
    update_status("2026-12-02-done-001", "done")
    for target in ("queued", "working", "blocked"):
        with pytest.raises(VaultError) as exc:
            update_status("2026-12-02-done-001", target)
        assert exc.value.code == "bad_status"
    assert read_note("2026-12-02-done-001").status == "done"
    # Same-status writes are still allowed: the green handler
    # re-states working on a working task.
    update_status("2026-12-02-blocked-001", "blocked", "HUMAN_TIMEOUT")
    update_status("2026-12-02-done-001", "done")
    # First reason wins. A same-status write must not rewrite the
    # reason code: a task blocked by a kill must still say
    # KILL_SWITCH after a later caller re-states blocked.
    _make_task("2026-12-02-killed-001")
    update_status("2026-12-02-killed-001", "blocked", "KILL_SWITCH")
    update_status("2026-12-02-killed-001", "blocked", "HUMAN_TIMEOUT")
    update_status("2026-12-02-killed-001", "blocked", "ESCALATE")
    assert read_note("2026-12-02-killed-001").risk_reason == "KILL_SWITCH"


def test_second_risky_call_needs_second_press(vault, monkeypatch):
    """One green press authorises one action. A press for vault_write
    in round 1 does not carry over to done on the order task in
    round 2: that call waits for a new press and times out. The
    press is simulated the way the bridge does it: approved_by on
    the note AND the request file cleared, and only for the first
    proposal. The second proposal gets no press."""
    from si_console import approval

    task_id = "2026-12-02-order-001"
    _make_task(task_id, task_type="order")

    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            return _reply(
                tool_calls=[
                    _tool_call(
                        "vault_write",
                        {
                            "path": "vault/si-console/log/order-note.md",
                            "content": "# Note\n\nWritten in round 1.",
                        },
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
    # Fake clock: each poll advances a minute, so 120 s expires fast.
    # The sleep hook approves exactly one request, the first
    # vault_write proposal, the way a human pressing green once would.
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        req = approval.read_request()
        if req and req.get("tool") == "vault_write" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert pressed[0] is True
    assert result.done is False
    assert result.reason_code == "HUMAN_TIMEOUT"
    assert any("ran vault_write" in line for line in result.log_lines)
    assert any(
        "approval timeout for update_task_status" in line
        for line in result.log_lines
    )
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.status != "done"


def test_stale_approval_does_not_authorize_another_tool(vault, monkeypatch):
    """A failed tool leaves its approval in the note. The next tool
    must not run on it: with no new press it waits and times out.
    Round 1 is run_python backtest, which passes validation, gets
    a green press, then fails in the body. Round 2 is done on the
    same task, which must still wait for a press of its own."""
    from si_console import approval

    task_id = "2026-12-02-stale-001"
    _make_task(task_id, task_type="order")

    calls = [0]

    def fake_complete(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            return _reply(
                tool_calls=[
                    _tool_call(
                        "run_python", {"script": "backtest", "args": {}}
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
    # The human presses green for the first proposal only. The
    # run_python then fails in the body, so its approval stays in
    # the note, but it must not authorise the done call in round 2.
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        req = approval.read_request()
        if req and req.get("tool") == "run_python" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert pressed[0] is True
    assert result.done is False
    assert result.reason_code == "HUMAN_TIMEOUT"
    assert any("tool run_python failed: BAD_ACTION" in line for line in result.log_lines)
    assert any(
        "approval timeout for update_task_status" in line
        for line in result.log_lines
    )
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.status != "done"


def test_note_approval_without_binding_authorizes_nothing(vault, monkeypatch):
    """A note that says approved_by human, with no record of which
    tool the press was for, authorises nothing. The call waits for
    a press on its own request and times out."""
    from si_console import approval

    task_id = "2026-12-02-nobind-001"
    _make_task(task_id, task_type="order")
    update_status(task_id, "working", approved_by="human")

    def fake_complete(*args, **kwargs):
        return _reply(
            tool_calls=[
                _tool_call(
                    "vault_write",
                    {
                        "path": "vault/si-console/log/x.md",
                        "content": "# Note\n",
                    },
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(
        coordinator, "_sleep", lambda seconds: clock.__setitem__(0, clock[0] + 60)
    )
    result = run_task(task_id, GuardState())
    assert result.done is False
    assert result.reason_code == "HUMAN_TIMEOUT"
    assert not any("ran vault_write" in line for line in result.log_lines)
    assert read_note(task_id).status == "blocked"


def _wire_bridge(vault, monkeypatch):
    """Point the bridge and coordinator at the temp vault and state,
    like the demo does. Returns the temp state store."""
    from si_console import bridge
    from si_console.state_store import ClaimStore, StateStore

    store = StateStore(vault / "state.json")
    monkeypatch.setattr(bridge, "state_store", store)
    monkeypatch.setattr(bridge, "claim_store", ClaimStore(vault / "claims.json"))
    monkeypatch.setattr(coordinator, "state_store", store)
    for name, value in (
        ("kill_active", False),
        ("resume_required", False),
        ("approval_pending", False),
        ("approval_task_id", ""),
    ):
        monkeypatch.setattr(bridge, name, value)
    monkeypatch.setattr(config, "STATE_PATH", vault / "state.json")
    return store


def test_stale_approval_with_live_bridge_poll(vault, monkeypatch):
    """Blocker 1 repro, end to end with the live bridge poll. A stale
    approval in the note must not satisfy a new request: the poll
    must not clear it, and the coordinator must wait for a new press
    and time out. The earlier tests simulated the press by setting
    approved_by directly and never ran the poll, so they missed this."""
    from si_console import approval, bridge

    _wire_bridge(vault, monkeypatch)
    task_id = "2026-12-02-stale-002"
    _make_task(task_id, task_type="order")
    # Stale approval from a failed round 1 tool.
    update_status(task_id, "working", approved_by="human")

    def fake_complete(*args, **kwargs):
        return _reply(
            tool_calls=[
                _tool_call(
                    "update_task_status", {"task_id": task_id, "status": "done"}
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])

    def fake_sleep(seconds):
        # Drive the live bridge poll, the way the bridge loop does.
        bridge.poll_approval()
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert result.done is False
    assert result.reason_code == "HUMAN_TIMEOUT"
    assert any(
        "approval timeout for update_task_status" in line
        for line in result.log_lines
    )
    task = read_note(task_id)
    assert task.status == "blocked"
    assert task.status != "done"


def test_await_approval_clears_stale_approval(vault, monkeypatch):
    """A stale approval (a press for an earlier tool) is cleared when
    _await_approval publishes a new request, so it cannot satisfy
    the new request. With no press on the new request, the wait
    times out and the task is blocked HUMAN_TIMEOUT."""
    from si_console import approval
    from si_console.coordinator import _await_approval

    _wire_bridge(vault, monkeypatch)
    task_id = "2026-12-02-clear-001"
    _make_task(task_id, task_type="order")
    # Stale approval from an earlier tool.
    update_status(task_id, "working", approved_by="human")
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])

    def fake_sleep(seconds):
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    state = GuardState()
    result = _await_approval(
        read_note(task_id),
        "vault_write",
        {"path": "vault/si-console/log/x.md", "content": "# x\n"},
        state,
        [],
    )
    assert result == "timeout"
    note = read_note(task_id)
    assert note.approved_by == ""
    assert note.status == "blocked"
    assert note.risk_reason == "HUMAN_TIMEOUT"


def test_await_approval_keeps_press_after_request(vault, monkeypatch):
    """A press that lands after the request is written is for this
    request and must not be cleared by the publish step. The wait
    then accepts it and binds the approval to this tool."""
    from si_console import approval
    from si_console.coordinator import _await_approval

    _wire_bridge(vault, monkeypatch)
    task_id = "2026-12-02-clear-002"
    _make_task(task_id, task_type="order")
    update_status(task_id, "working")

    # Simulate a press landing between write_request and the re-read:
    # after the request is written, set approved_by with a fresh
    # approved_at, and clear the request the way the bridge poll
    # does when it sees a press.
    real_write_request = approval.write_request

    def write_request_then_press(*args, **kwargs):
        req = real_write_request(*args, **kwargs)
        update_status(task_id, "working", approved_by="human")
        approval.clear_request(task_id)
        return req

    monkeypatch.setattr(approval, "write_request", write_request_then_press)
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", lambda seconds: clock.__setitem__(0, clock[0] + 60))
    state = GuardState()
    result = _await_approval(
        read_note(task_id),
        "vault_write",
        {"path": "vault/si-console/log/x.md", "content": "# x\n"},
        state,
        [],
    )
    assert result == "approved"
    assert state.approved_tool == "vault_write"
    assert read_note(task_id).approved_by == "human"


def test_approved_timestamp_rejects_untrusted_values():
    """approved_timestamp returns an epoch float for a tz-aware ISO
    string or datetime, and None for anything it cannot trust: a
    naive value (no timezone), an unparseable string, an empty
    string, or a non-string non-datetime. None means stale, which
    fails closed."""
    from datetime import datetime, timezone

    from si_console.approval import approved_timestamp

    aware = datetime(2026, 12, 2, 12, 0, 0, tzinfo=timezone.utc)
    assert approved_timestamp(aware.isoformat()) == aware.timestamp()
    assert approved_timestamp(aware) == aware.timestamp()
    assert approved_timestamp("2026-12-02T12:00:00") is None
    assert approved_timestamp(datetime(2026, 12, 2, 12, 0, 0)) is None
    assert approved_timestamp("not a date") is None
    assert approved_timestamp("") is None
    assert approved_timestamp(None) is None
    assert approved_timestamp(12345) is None


def test_bridge_poll_ignores_stale_approval(vault, monkeypatch):
    """The bridge poll only reports approved when the press came after
    this request was written. A stale approval predating the request
    leaves it pending and does not clear it. A press after the
    request is reported approved and clears it."""
    from si_console import approval, bridge

    _wire_bridge(vault, monkeypatch)
    task_id = "2026-12-02-poll-001"
    _make_task(task_id, task_type="order")
    # Stale: press first, then a new request.
    update_status(task_id, "working", approved_by="human")
    approval.write_request(
        task_id,
        "vault_write",
        {"path": "vault/si-console/log/x.md", "content": "# x\n"},
    )
    result = bridge.poll_approval()
    assert result["status"] == "pending"
    assert approval.read_request() != {}
    # Fresh: a press after the request.
    update_status(task_id, "working", approved_by="human")
    result = bridge.poll_approval()
    assert result["status"] == "approved"
    assert approval.read_request() == {}


def test_fast_path_earned_through_await_approval(vault, monkeypatch):
    """The binding is earned through _await_approval, then reused by
    the fast path. Round 1 is run_python backtest: it gets one green
    press, then fails in the body, so its approval stays. Rounds 2
    and 3 retry the same call and must run without a new press: the
    body runs three times on one press, and no new request is ever
    written for the retries."""
    from si_console import approval

    task_id = "2026-12-02-retry-001"
    _make_task(task_id, task_type="order")

    def fake_complete(*args, **kwargs):
        return _reply(
            tool_calls=[_tool_call("run_python", {"script": "backtest", "args": {}})]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    clock = [0.0]
    pressed = [False]

    def fake_sleep(seconds):
        # Approve exactly one request: the first run_python proposal.
        req = approval.read_request()
        if req and req.get("tool") == "run_python" and not pressed[0]:
            pressed[0] = True
            update_status(task_id, "working", approved_by="human")
            approval.clear_request(task_id)
        clock[0] += 60

    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    result = run_task(task_id, GuardState())
    assert pressed[0] is True
    # The body ran three times (once per round) on one press.
    assert result.log_lines.count("tool run_python failed: BAD_ACTION") == 3
    assert result.reason_code == "BAD_ACTION"
    assert read_note(task_id).status == "blocked"
    # No new request was written for the retries: the fast path
    # reused the binding earned in round 1, it did not ask again.
    assert approval.read_request() == {}


def test_release_of_blocked_task_stays_blocked(vault, monkeypatch):
    """Blocker 2: a task blocked by a kill while claimed must stay
    blocked when its claim is released. It must not be re-queued."""
    from fastapi.testclient import TestClient

    from si_console import bridge

    _wire_bridge(vault, monkeypatch)
    monkeypatch.setattr(config, "MODE", "home")
    monkeypatch.setattr(config, "BRIDGE_API_TOKEN", "test-token")
    task_id = "2026-12-02-rel-001"
    note = TaskNote(
        id=task_id,
        agent="coordinator",
        status="queued",
        type="narration",
        body=new_task_body(
            summary="Test narration task.",
            numbers="No prices in this test.",
            next_step="Write the note.",
            deps=[],
        ),
    )
    create_task(note)
    client = TestClient(bridge.app)
    headers = {"Authorization": "Bearer test-token"}
    claimed = client.post(
        f"/api/tasks/{task_id}/claim", json={"agent_id": "hermes"}, headers=headers
    )
    assert claimed.status_code == 200
    token = claimed.json()["claim_token"]
    assert read_note(task_id).status == "working"
    # The kill lands while the task is claimed.
    update_status(task_id, "blocked", "KILL_SWITCH")
    released = client.post(
        f"/api/tasks/{task_id}/release",
        json={"agent_id": "hermes", "claim_token": token},
        headers=headers,
    )
    assert released.status_code == 200
    assert released.json().get("released") is True
    assert read_note(task_id).status == "blocked"
    assert read_note(task_id).risk_reason == "KILL_SWITCH"
    assert "CLAIM_RELEASED" in read_note(task_id).body


def test_release_after_real_kill_returns_not_released(vault, monkeypatch):
    """A real kill goes through bridge on_kill, which releases all
    claims first. A later release then returns released False, the
    re-queue code never runs, and the task stays blocked. This is
    the kill path the sequential test above simulates by writing
    KILL_SWITCH to the note directly."""
    from fastapi.testclient import TestClient

    from si_console import bridge

    _wire_bridge(vault, monkeypatch)
    monkeypatch.setattr(config, "MODE", "home")
    monkeypatch.setattr(config, "BRIDGE_API_TOKEN", "test-token")
    task_id = "2026-12-02-rel-002"
    note = TaskNote(
        id=task_id,
        agent="coordinator",
        status="queued",
        type="narration",
        body=new_task_body(
            summary="Test narration task.",
            numbers="No prices in this test.",
            next_step="Write the note.",
            deps=[],
        ),
    )
    create_task(note)
    client = TestClient(bridge.app)
    headers = {"Authorization": "Bearer test-token"}
    claimed = client.post(
        f"/api/tasks/{task_id}/claim", json={"agent_id": "hermes"}, headers=headers
    )
    assert claimed.status_code == 200
    token = claimed.json()["claim_token"]
    assert read_note(task_id).status == "working"
    # The real kill: on_kill releases all claims and blocks the task.
    killed = bridge.on_kill(True)
    assert killed["status"] == "killed"
    assert read_note(task_id).status == "blocked"
    assert read_note(task_id).risk_reason == "KILL_SWITCH"
    released = client.post(
        f"/api/tasks/{task_id}/release",
        json={"agent_id": "hermes", "claim_token": token},
        headers=headers,
    )
    assert released.status_code == 200
    assert released.json().get("released") is False
    assert read_note(task_id).status == "blocked"
    assert read_note(task_id).risk_reason == "KILL_SWITCH"


def test_watchdog_stopped_mid_sweep_when_kill_lands(vault, monkeypatch):
    """If the kill lands mid-sweep, the watchdog stops and the kill
    wins: the tasks it already blocked stay STUCK, the rest stay
    working until the bridge blocks them as KILL_SWITCH."""
    from si_console.coordinator import stuck_watchdog

    for task_id in ("2026-12-02-sweep-001", "2026-12-02-sweep-002"):
        note = TaskNote(
            id=task_id,
            agent="signal",
            status="queued",
            type="signal",
            body=new_task_body(
                summary="Test task.",
                numbers="No prices in this test.",
                next_step="Rank the sectors.",
                deps=[],
            ),
        )
        create_task(note)
        update_status(task_id, "working")
        stale = read_note(task_id)
        stale.updated = (
            datetime.now(timezone.utc) - timedelta(seconds=400)
        ).isoformat()
        (vault / "tasks" / f"{task_id}.md").write_text(
            stale.render(), encoding="utf-8"
        )
    answers = iter([False, True])
    monkeypatch.setattr(
        coordinator, "_killed_in_store", lambda: next(answers, True)
    )
    blocked = stuck_watchdog(GuardState())
    assert len(blocked) == 1
    statuses = {
        task_id: read_note(task_id).status
        for task_id in ("2026-12-02-sweep-001", "2026-12-02-sweep-002")
    }
    assert sorted(statuses.values()) == ["blocked", "working"]
    assert read_note(blocked[0]).risk_reason == "STUCK"


def test_watchdog_skipped_while_killed(vault, monkeypatch):
    """The watchdog never writes while killed. The bridge already
    blocks every working task when the kill flips, so a watchdog
    write mid-freeze would only race it for the reason code."""
    note = TaskNote(
        id="2026-12-02-stale-002",
        agent="signal",
        status="queued",
        type="signal",
        body=new_task_body(
            summary="Test task.",
            numbers="No prices in this test.",
            next_step="Rank the sectors.",
            deps=[],
        ),
    )
    create_task(note)
    update_status("2026-12-02-stale-002", "working")
    stale = read_note("2026-12-02-stale-002")
    stale.updated = (
        datetime.now(timezone.utc) - timedelta(seconds=400)
    ).isoformat()
    (vault / "tasks" / "2026-12-02-stale-002.md").write_text(
        stale.render(), encoding="utf-8"
    )
    monkeypatch.setattr(coordinator, "_killed_in_store", lambda: True)
    clock = [1000.0]

    def fake_mono():
        clock[0] += 15
        return clock[0]

    monkeypatch.setattr(coordinator, "_monotonic", fake_mono)
    calls = [0]

    def fake_sleep(seconds):
        calls[0] += 1
        if calls[0] > 5:
            raise _StopLoop

    monkeypatch.setattr("si_console.coordinator.time.sleep", fake_sleep)
    with pytest.raises(_StopLoop):
        serve_forever()
    task = read_note("2026-12-02-stale-002")
    assert task.status == "working"
    assert task.risk_reason != "STUCK"
