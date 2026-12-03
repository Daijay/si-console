# Regression tests for the review pass (Dec 3, 2026): poison notes,
# claim races, stale-write conflicts, pane filtering, malformed tool
# calls, fail-open cost cap, per-token rate limits, bridge 500s, the
# green-press race, the snapshot expiry crash, and the dead scheduler.
"""Review fixes: vault, claims, router, coordinator, cap, bridge."""

import asyncio
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import bridge, config, models, router, telemetry
from si_console.coordinator import _run_one_tool_call, validate_action
from si_console.errors import ModelError, ToolError, VaultError
from si_console.guard import GuardState
from si_console.state_store import ClaimStore, StateStore
from si_console.vault import (
    TaskNote,
    create_task,
    list_tasks,
    new_task_body,
    parse_note,
    read_note,
    update_status,
    write_note,
)


def _note(task_id="t-1", **over):
    fields = dict(
        id=task_id, agent="signal", status="queued", type="signal",
        mode="booth", body=new_task_body("s", "n", "next", []),
    )
    fields.update(over)
    return TaskNote(**fields)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    return root


# --- H1: one poisoned note must not crash task listing -------------------

@pytest.mark.parametrize("front", [
    "amount: abc",
    "amount: [1, 2]",
    "priority: high",
    "round: nope",
    "status: [queued]",
    "status: 3",
    "agent: [signal]",
    "depends_on: abc",
    "depends_on: [123]",
])
def test_poisoned_note_is_a_vault_error(front):
    text = (
        "---\nid: t1\nagent: signal\nstatus: queued\ntype: signal\n"
        f"{front}\n---\nbody\n"
    )
    with pytest.raises(VaultError):
        parse_note(text, "t1")


def test_list_tasks_skips_poison_note(vault):
    create_task(_note("good-1"))
    (vault / "tasks" / "bad-1.md").write_text(
        "---\nid: bad-1\nagent: signal\nstatus: queued\ntype: signal\n"
        "amount: abc\n---\nbody\n",
        encoding="utf-8",
    )
    listed = list_tasks()
    assert [t.id for t in listed] == ["good-1"]


# --- H2: concurrent claims -----------------------------------------------

def test_concurrent_claims_yield_one_winner(tmp_path):
    store = ClaimStore(tmp_path / "claims.json")
    results, errors = [], []

    def _claim():
        try:
            results.append(store.claim("t1", "agent-x")["claim_token"])
        except Exception as exc:  # noqa: BLE001 - collected below
            errors.append(exc)

    threads = [threading.Thread(target=_claim) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 1
    assert len(errors) == 9
    assert all(getattr(e, "code", "") == "CLAIM_CONFLICT" for e in errors)


# --- H3: stale write conflicts --------------------------------------------

def test_write_note_refuses_a_stale_copy(vault):
    create_task(_note("t-1"))
    stale = read_note("t-1")
    fresh = read_note("t-1")
    fresh.body += "\nkill block line\n"
    write_note(fresh)
    stale.body += "\nstale line\n"
    with pytest.raises(VaultError) as excinfo:
        write_note(stale)
    assert excinfo.value.code == "vault_conflict"
    assert "stale line" not in read_note("t-1").body


def test_write_note_still_allows_a_fresh_read_write(vault):
    create_task(_note("t-1"))
    note = read_note("t-1")
    note.body += "\nlog line\n"
    assert write_note(note)["status"] == "written"


# --- M3: router respects the pane allowlist --------------------------------

def test_skill_vote_cannot_use_a_denied_tier(monkeypatch):
    monkeypatch.setitem(
        config.PANE_CONFIG, "A",
        {"pin": "auto", "t2": "all", "t1": "off", "fallback": "yes"},
    )
    decision = router.route("fix the bug", skill="code", pane="A")
    assert decision.tier != "t1"
    assert decision.tier in ("t2", "t3")


def test_skill_vote_cannot_use_t2_when_allowlist_is_none(monkeypatch):
    monkeypatch.setitem(
        config.PANE_CONFIG, "B",
        {"pin": "hy4", "t2": "none", "t1": "on", "fallback": "yes"},
    )
    decision = router.route("research this", skill="research", pane="B")
    assert decision.tier != "t2"


def test_judge_is_skipped_when_the_cap_is_hit(monkeypatch):
    monkeypatch.setattr(telemetry, "daily_cost_usd_strict", lambda: 999.0)

    def _boom(*args, **kwargs):
        raise AssertionError("judge must not be called past the cap")

    monkeypatch.setattr(router.judge, "decide_choice", _boom)
    decision = router.route("summarize and refactor the code", pane="A")
    assert "default-capped" in decision.reason


# --- M5: malformed tool calls are rejected, not crashes --------------------

def test_validate_action_rejects_non_list_depends_on(vault):
    task = _note("t-1")
    with pytest.raises(ToolError) as excinfo:
        validate_action(
            {"action": "create_task", "task_id": "t-2", "depends_on": 5}, task
        )
    assert excinfo.value.code == "BAD_SCHEMA"


@pytest.mark.parametrize("arguments", [None, 123, ["x"], True])
def test_tool_call_with_non_object_arguments_is_bad_json(vault, arguments):
    task = _note("t-1")
    with pytest.raises(ToolError) as excinfo:
        _run_one_tool_call(
            {"function": {"name": "read_task", "arguments": arguments}},
            task, GuardState(), [],
        )
    assert excinfo.value.code == "BAD_JSON"


def test_tool_call_with_dict_arguments_is_accepted_as_json(vault):
    task = _note("t-1")
    # A dict is what some providers already send. It must not raise
    # TypeError; whatever the validator says about the call itself
    # is a ToolError/GuardError, not a crash.
    with pytest.raises((ToolError, VaultError)):
        _run_one_tool_call(
            {"function": {"name": "no_such_tool",
                          "arguments": {"task_id": "t-1"}}},
            task, GuardState(), [],
        )


# --- H4: cost cap fails closed ---------------------------------------------

def test_strict_spend_raises_when_telemetry_is_broken(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEMETRY_PATH", tmp_path)  # a dir, not a file
    with pytest.raises(Exception):
        telemetry.daily_cost_usd_strict()


def test_models_complete_refuses_when_spend_is_unknown(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEMETRY_PATH", tmp_path)
    with pytest.raises(ModelError) as excinfo:
        models.complete("t3", "hello")
    assert excinfo.value.code == "TELEMETRY_ERROR"


def test_estimate_cost_raises_for_an_unpriced_slot():
    with pytest.raises(ValueError):
        telemetry.estimate_cost("not-a-slot", 1000000, 1000000)


def test_record_keeps_the_row_for_an_unpriced_slot(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TELEMETRY_PATH", tmp_path / "t.sqlite")
    telemetry.record(kind="chat", slot="not-a-slot",
                     input_tokens=10, output_tokens=5)
    rows = telemetry.rows(limit=5)
    assert rows and rows[0]["slot"] == "not-a-slot"
    assert rows[0]["cost_usd"] is None


# --- M6: rate limit is per token -------------------------------------------

def test_rate_limit_is_per_token_not_global():
    bridge.rate_hits.clear()
    for _ in range(10):
        bridge._check_rate_limit("token-a")
    with pytest.raises(Exception):
        bridge._check_rate_limit("token-a")
    # A different token still has its own budget.
    bridge._check_rate_limit("token-b")
    bridge.rate_hits.clear()


# --- M7/M8: bridge research/report validation -------------------------------

@pytest.fixture
def api(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    monkeypatch.setattr(config, "MODE", "home")
    monkeypatch.setattr(config, "BRIDGE_API_TOKEN", "test-token")
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(bridge, "state_store", store)
    monkeypatch.setattr(bridge, "claim_store", ClaimStore(tmp_path / "claims.json"))
    for name, value in (("kill_active", False), ("resume_required", False),
                        ("approval_pending", False), ("approval_task_id", "")):
        monkeypatch.setattr(bridge, name, value)
    bridge.rate_hits.clear()
    from fastapi.testclient import TestClient

    return TestClient(bridge.app)


def _claimable_task(api_client, task_id="r-1"):
    create_task(_note(task_id, agent="coordinator", type="research"))
    headers = {"Authorization": f"Bearer {config.BRIDGE_API_TOKEN}"}
    claimed = api_client.post(
        f"/api/tasks/{task_id}/claim", json={"agent_id": "hermes"}, headers=headers
    )
    assert claimed.status_code == 200
    return headers, claimed.json()["claim_token"]


def test_research_rejects_non_string_content(api):
    headers = {"Authorization": f"Bearer {config.BRIDGE_API_TOKEN}"}
    resp = api.post("/api/research",
                    json={"content": 123, "title": "x"}, headers=headers)
    assert resp.status_code == 400


def test_report_rejects_non_string_content(api):
    headers, token = _claimable_task(api)
    resp = api.post("/api/tasks/r-1/report",
                    json={"content": 123, "agent_id": "hermes",
                          "claim_token": token}, headers=headers)
    assert resp.status_code == 400


def test_report_on_a_blocked_task_is_rejected(api):
    headers, token = _claimable_task(api)
    update_status("r-1", "blocked", "HUMAN_REJECT")
    resp = api.post("/api/tasks/r-1/report",
                    json={"content": "done", "agent_id": "hermes",
                          "claim_token": token}, headers=headers)
    assert resp.status_code == 409


# --- M2: green press that loses the race says so ----------------------------

def test_green_press_reports_a_lost_race(vault, monkeypatch):
    from si_console import bridge as bridge_module

    create_task(_note("g-1", agent="execution", type="order",
                      risk_check="pass"))
    update_status("g-1", "working")
    monkeypatch.setattr(bridge_module, "approval_pending", True)
    monkeypatch.setattr(bridge_module, "approval_task_id", "g-1")
    monkeypatch.setattr(bridge_module, "kill_active", False)
    monkeypatch.setattr(bridge_module, "resume_required", False)

    def _blocked(*args, **kwargs):
        raise VaultError("bad_status", "Task g-1 is blocked.")

    monkeypatch.setattr(bridge_module, "update_status", _blocked)
    result = bridge_module.on_green_press()
    assert result["status"] == "ignored"
    assert bridge_module.approval_pending is False


# --- L3: corrupt approval timestamp cannot 500 the snapshot -----------------

def test_snapshot_survives_a_corrupt_approval_timestamp(vault):
    from si_console import approval, ui_snapshot

    create_task(_note("t-1", agent="execution", type="order",
                      risk_check="pass"))
    store = StateStore(vault / "state.json")
    store.update(current_task_id="t-1", approval_pending=True, mode="booth")
    request = {"task_id": "t-1", "requested_at": 1e20, "command": "buy XLK"}
    snap = ui_snapshot.build(store, request)
    assert snap["approval"] is None


# --- L1: scheduler starts once ------------------------------------------------

def test_start_scheduler_is_idempotent():
    from si_console import scheduler

    async def _run():
        first = scheduler.start_scheduler()
        second = scheduler.start_scheduler()
        assert first is second
        assert [j.id for j in first.get_jobs()].count("daily_summary") == 1
        scheduler.stop_scheduler()
        await asyncio.sleep(0.2)
        assert not scheduler.scheduler.running

    asyncio.run(_run())
