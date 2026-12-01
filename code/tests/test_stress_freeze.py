# Stress and freeze pass. These are the booth conditions that break a
# system even when each part passes alone: kill during a wait, a press
# at the exact timeout edge, simultaneous buttons, restarts with a
# stale request, rapid repeated presses, and a 3-round escalation.
# No Pi, no key, no network: fake clocks and temp files.
"""Kill, expiry race, restart and repeated-input stress tests."""

import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import approval, bridge, config, coordinator, models
from si_console.guard import GuardState
from si_console.state_store import ClaimStore, StateStore
from si_console.vault import TaskNote, create_task, new_task_body, read_note, update_status

ARGS = {"path": "vault/si-console/log/stress.md", "content": "# stress"}
CALL = {"function": {"name": "vault_write", "arguments": json.dumps(ARGS)}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    monkeypatch.setattr(config, "APPROVAL_TIMEOUT_SECONDS", 120)
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(coordinator, "state_store", store)
    monkeypatch.setattr(bridge, "state_store", store)
    monkeypatch.setattr(bridge, "claim_store", ClaimStore(tmp_path / "claims.json"))
    for name, value in (
        ("kill_active", False), ("resume_required", False),
        ("approval_pending", False), ("approval_task_id", ""),
    ):
        monkeypatch.setattr(bridge, name, value)
    note = TaskNote(
        id="t-001", agent="signal", status="working", type="order",
        risk_check="pass", body=new_task_body("S.", "N.", "N.", []),
    )
    create_task(note)
    update_status("t-001", "working")
    return root, store


def _clock(monkeypatch, step=0.15, on_sleep=None):
    now = [0.0]

    def fake_sleep(seconds):
        now[0] += step
        if on_sleep:
            on_sleep()

    monkeypatch.setattr(coordinator, "_monotonic", lambda: now[0])
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    return now


# --- Kill under load ------------------------------------------------------

def test_kill_during_wait_never_runs_tool(env, monkeypatch):
    root, store = env
    killed = [0]

    def on_sleep():
        if not killed[0]:
            killed[0] += 1
            bridge.on_kill(True)

    _clock(monkeypatch, on_sleep=on_sleep)
    log = []
    coordinator._run_one_tool_call(CALL, read_note("t-001"), GuardState(), log)
    assert not any(line.startswith("ran ") for line in log)
    assert any("approval killed" in line for line in log)
    assert read_note("t-001").status == "blocked"
    assert read_note("t-001").risk_reason == "KILL_SWITCH"
    assert approval.read_request() == {}


def test_kill_blocks_all_working_tasks(env):
    root, store = env
    for i in range(5):
        create_task(TaskNote(
            id=f"w-{i}", agent="execution", status="queued", type="research",
            body=new_task_body("S.", "N.", "N.", []),
        ))
        update_status(f"w-{i}", "working")
    bridge.on_kill(True)
    for i in range(5):
        assert read_note(f"w-{i}").risk_reason == "KILL_SWITCH"


def test_kill_releases_claims(env):
    root, store = env
    claims = bridge.claim_store
    claims.claim("t-001", "agent-1")
    bridge.on_kill(True)
    assert claims._all() == {}


def test_only_reset_plus_green_resumes(env):
    root, store = env
    bridge.on_kill(True)
    bridge.on_kill(False)
    assert coordinator._killed_in_store() is True
    assert bridge.on_green_press()["status"] == "resumed"
    assert coordinator._killed_in_store() is False
    # A second press must not approve anything.
    assert bridge.on_green_press()["status"] == "ignored"


def test_green_does_nothing_while_switch_latched(env):
    root, store = env
    bridge.on_kill(True)
    assert bridge.on_green_press()["status"] == "ignored"
    assert read_note("t-001").status == "blocked"


# --- Expiry race ----------------------------------------------------------

def test_green_at_exact_deadline_does_not_execute(env, monkeypatch):
    """At 120.0 s the bridge has expired the task. A press at that
    instant must not approve a blocked task."""
    root, store = env
    request = approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval(now=request["requested_at"] + 120.0)
    assert read_note("t-001").risk_reason == "HUMAN_TIMEOUT"
    assert bridge.on_green_press()["status"] == "ignored"


def test_green_before_deadline_wins(env, monkeypatch):
    root, store = env
    request = approval.write_request("t-001", "vault_write", ARGS)
    assert bridge.poll_approval(now=request["requested_at"] + 119.9)["status"] == "pending"
    assert bridge.on_green_press()["status"] == "approved"
    assert read_note("t-001").approved_by == "human"


def test_red_then_green_is_one_outcome(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval()
    assert bridge.on_red_press()["status"] == "rejected"
    assert bridge.on_green_press()["status"] == "ignored"
    note = read_note("t-001")
    assert note.status == "blocked" and note.risk_reason == "HUMAN_REJECT"


def test_green_then_red_is_one_outcome(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval()
    assert bridge.on_green_press()["status"] == "approved"
    assert bridge.on_red_press()["status"] == "ignored"
    assert read_note("t-001").approved_by == "human"
    assert read_note("t-001").status == "working"


def test_two_threads_press_green_once_executes(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval()
    results = []
    barrier = threading.Barrier(8)

    def press():
        barrier.wait()
        results.append(bridge.on_green_press()["status"])

    threads = [threading.Thread(target=press) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert results.count("approved") == 1
    assert results.count("ignored") == 7
    assert read_note("t-001").approved_by == "human"


# --- Restart resilience ---------------------------------------------------

def test_bridge_restart_restores_pending_request(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.approval_pending = False
    bridge.approval_task_id = ""
    bridge.VaultWatcher(root).rebuild_state()
    assert bridge.approval_pending is True
    assert bridge.on_green_press()["status"] == "approved"


def test_stale_request_after_kill_cannot_be_revived(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.on_kill(True)
    bridge.on_kill(False)
    assert approval.read_request() == {}
    bridge.approval_pending = False
    bridge.approval_task_id = ""
    bridge.VaultWatcher(root).rebuild_state()
    assert bridge.approval_pending is False
    assert bridge.on_green_press()["status"] == "resumed"


def test_corrupt_request_fails_closed(env):
    root, store = env
    approval.request_path().write_text("{broken", encoding="utf-8")
    assert bridge.poll_approval()["status"] == "none"
    assert bridge.approval_pending is False
    assert bridge.on_green_press()["status"] == "ignored"


def test_request_for_done_task_is_discarded(env):
    root, store = env
    update_status("t-001", "done")
    approval.write_request("t-001", "vault_write", ARGS)
    assert bridge.poll_approval()["status"] == "ignored"
    assert approval.read_request() == {}


# --- Rapid repeated input -------------------------------------------------

def test_100_green_presses_after_resolution(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval()
    results = [bridge.on_green_press()["status"] for _ in range(100)]
    assert results.count("approved") == 1
    assert results.count("ignored") == 99


def test_100_red_presses_after_resolution(env):
    root, store = env
    approval.write_request("t-001", "vault_write", ARGS)
    bridge.poll_approval()
    results = [bridge.on_red_press()["status"] for _ in range(100)]
    assert results.count("rejected") == 1
    assert results.count("ignored") == 99


def test_rapid_kill_toggle_never_resumes(env):
    root, store = env
    for _ in range(20):
        bridge.on_kill(True)
        bridge.on_kill(False)
    assert coordinator._killed_in_store() is True
    assert bridge.on_green_press()["status"] == "resumed"
    assert bridge.on_green_press()["status"] == "ignored"


# --- Round limit and cost -------------------------------------------------

def test_three_rounds_escalate_and_do_not_call_again(env, monkeypatch):
    root, store = env
    calls = [0]

    def fake_complete(*a, **k):
        calls[0] += 1
        return models.ModelReply(
            text="", tier="coordinator", provider="test", model="test",
            input_tokens=1, output_tokens=1,
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    result = coordinator.run_task("t-001", GuardState())
    # A reply with neither a tool call nor a menu action is a hard
    # failure: it blocks now, not after three wasted calls.
    assert calls[0] == 1
    assert result.reason_code == "BAD_OUTPUT"
    assert read_note("t-001").status == "blocked"
    assert result.rounds_used <= config.ROUND_LIMIT


def test_cost_cap_is_reported_not_silently_exceeded(tmp_path, monkeypatch):
    from si_console import ui_snapshot

    monkeypatch.setattr(config, "TELEMETRY_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(config, "DEEPSEEK_DAILY_CAP_USD", 0.0001)
    from si_console import telemetry
    telemetry.record(kind="chat", slot="hy4", input_tokens=10, output_tokens=10, ok=True)
    cost = ui_snapshot._cost(telemetry.rows())
    assert cost["cap"] == 0.0001
    # The cap is reported as a flag; telemetry never blocks a call.
    assert cost["usd"] >= 0
    assert isinstance(cost["calls"], int)
