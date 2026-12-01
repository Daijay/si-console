"""Typed intake, the vault to state.json sync, and LED blinking."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import (
    bridge, config, coordinator, gpio_layer, intake, strings, tool_runtime,
    ui_snapshot,
)
from si_console.errors import ToolError
from si_console.gpio_map import STATUS_LEDS
from si_console.state_store import StateStore
from si_console.vault import read_note, update_status


@pytest.fixture
def store(tmp_path, monkeypatch):
    (tmp_path / "vault" / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setattr(config, "APPROVAL_PATH", str(tmp_path / "approval.json"))
    monkeypatch.setattr(config, "OUTBOX_PATH", str(tmp_path / "outbox.json"))
    store = StateStore(tmp_path / "state.json")
    store.update(lang="zh")
    monkeypatch.setattr(bridge, "state_store", store)
    for name in ("kill_active", "resume_required", "approval_pending"):
        monkeypatch.setattr(bridge, name, False)
    return store


def test_typed_command_queues_one_task(store):
    result = intake.submit("buy XLK", store)
    note = read_note(result["task_id"])
    assert (note.status, note.agent, note.ticker, note.lang) == ("queued", "signal", "XLK", "zh")
    assert note.approved_by == ""
    assert intake.submit("sell XLE", store)["note"] == "BUSY"
    assert strings.has("proposal_received", "zh")


@pytest.mark.parametrize("text", ["do not buy XLK", "should I buy XLK?", "hello", ""])
def test_intake_refuses_non_commands(store, text):
    assert intake.submit(text, store)["status"] == "refused"


def test_intake_refuses_while_frozen(store):
    store.update(resume_required=True)
    assert intake.submit("buy XLK", store)["note"] == "KILL ACTIVE"


def test_state_follows_the_task(store):
    task_id = intake.submit("buy XLK", store)["task_id"]
    for status in ("queued", "working", "done"):
        if status != "queued":
            update_status(task_id, status)
        bridge.sync_task_state()
        state = store.read()
        assert (state["current_task_id"], state["current_status"]) == (task_id, status)
        assert ui_snapshot.build(store)["current_status"] == status
    assert bridge.sync_task_state() == {}  # no rewrite when nothing changed


def test_live_task_ends_a_replay_screen(store):
    store.update(replay_word="ui_w_done", mode="replay", current_task_id="replay-2020")
    assert bridge.sync_task_state() == {}
    intake.submit("buy XLK", store)
    bridge.sync_task_state()
    assert store.read()["replay_word"] == ""


def test_sync_leaves_a_frozen_console_alone(store, monkeypatch):
    intake.submit("buy XLK", store)
    monkeypatch.setattr(bridge, "kill_active", True)
    assert bridge.sync_task_state() == {}


@pytest.mark.parametrize(
    "status, expected",
    [("working", [True, True, True]), ("queued", [True, True, False]),
     ("blocked", [True, False, True]), ("done", [False, False, False])],
)
def test_led_patterns(store, status, expected):
    backend = gpio_layer.FakeGPIO()
    layer = gpio_layer.GPIOLayer(backend, handlers={}, store=store)
    layer._build_leds()
    seen = []
    for now in (0.0, 0.3, 1.1):
        layer.render_leds(
            {"current_agent": "signal", "current_status": status}, now=now
        )
        seen.append(backend.leds[STATUS_LEDS["AGENT 1"]])
    assert seen == expected


class _Reply:
    data = None

    def __init__(self, name, args):
        self.tool_calls = [
            {"function": {"name": name, "arguments": json.dumps(args)}}
        ]


def test_default_ranking_runs_on_the_configured_scenario(monkeypatch):
    monkeypatch.setattr(config, "REPLAY_SCENARIO", "2020")
    result = tool_runtime.run("run_python", {"script": "rules_engine", "args": {}}, None)
    assert result["status"] == "ran"


@pytest.mark.parametrize("by_bridge", ["approved", "killed"])
def test_failed_tool_keeps_what_the_bridge_wrote(store, monkeypatch, by_bridge):
    """The bridge writes the note while a tool is failing. The
    coordinator must not put its older copy back."""
    task_id = intake.submit("buy XLK", store)["task_id"]
    update_status(task_id, "working")
    monkeypatch.setattr(coordinator, "state_store", store)
    monkeypatch.setattr(config, "ROUND_LIMIT", 1 if by_bridge == "approved" else 3)
    monkeypatch.setattr(
        coordinator.models, "complete",
        lambda *a, **k: _Reply("run_python", {"script": "rules_engine", "args": {}}),
    )
    seen = {}

    def failing_tool(call, task, state, log):
        if by_bridge == "approved":
            update_status(task_id, "working", approved_by="human")
        else:
            update_status(task_id, "blocked", "KILL_SWITCH")
        raise ToolError("TOOL_ERROR", "boom")

    monkeypatch.setattr(coordinator, "_run_one_tool_call", failing_tool)
    monkeypatch.setattr(
        coordinator, "_escalate",
        lambda task, *a: seen.setdefault("note", read_note(task_id))
        and coordinator.LoopResult(task_id, False, 1, "TOOL_ERROR"),
    )
    result = coordinator.run_task(task_id, coordinator.GuardState())
    note = read_note(task_id)
    if by_bridge == "approved":
        assert seen["note"].approved_by == "human"
    else:
        assert (note.status, note.risk_reason) == ("blocked", "KILL_SWITCH")
        assert result.reason_code == "KILL_SWITCH"


def test_one_agent_can_hand_a_task_to_the_next(store):
    first = intake.submit("buy XLK", store)["task_id"]
    tool_runtime.run(
        "create_task_note",
        {"task_id": "risk-1", "agent": "risk", "type": "risk_check",
         "summary": "check XLK", "depends_on": [first]},
        None,
    )
    note = read_note("risk-1")
    assert (note.agent, note.status) == ("risk", "queued")
    assert "check XLK" in note.body and f"[[{first}]]" in note.body
