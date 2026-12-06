"""Boot to demo, end to end, simulated. No Pi, no live model, no network.

The path a Dec 9 boot must take, in order: the bridge answers on
loopback, typed intake queues a task, the coordinator runs it with a
mocked model, the sector sim runs through the approval gate on a
green press, kill freezes before any model call, and a restart reads
the same state back from disk. The systemd units and kiosk script
are also checked as files, since no Pi exists to run them on.

The bare TestClient (no `with`) is deliberate: entering the context
runs the bridge lifespan, which starts the approval poll thread once
per process, and that daemon thread races the sim tests' mocked
approval presses. See test_dec9_software.py.
"""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from starlette.testclient import TestClient

from si_console import (
    approval,
    bridge,
    config,
    coordinator,
    intake,
    models,
    sim,
)
from si_console.coordinator import run_task
from si_console.guard import GuardState
from si_console.state_store import StateStore
from si_console.vault import (
    TaskNote,
    create_task,
    new_task_body,
    read_note,
    update_status,
)


@pytest.fixture
def boot(tmp_path, monkeypatch):
    """Fresh boot: empty temp vault, fresh state store, clean approval."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval_request.json")
    monkeypatch.setattr(config, "STATE_PATH", tmp_path / "state.json")
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(coordinator, "state_store", store)
    monkeypatch.setattr(bridge, "state_store", store)
    yield {"vault": root, "store": store, "tmp": tmp_path}
    try:
        approval.clear_request()
    except Exception:
        pass


def _clock(monkeypatch, step=0.15, on_sleep=None):
    now = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: now[0])
    monkeypatch.setattr(
        coordinator, "_sleep",
        lambda seconds: (now.__setitem__(0, now[0] + step),
                         on_sleep() if on_sleep else None))
    return now


def _press_green():
    request = approval.read_request()
    if not request:
        return
    task_id = request.get("task_id", "")
    try:
        note = read_note(task_id)
    except Exception:
        return
    if note.status == "working" and not note.approved_by:
        update_status(task_id, "working", approved_by="human")
        approval.clear_request(task_id)


def _reply(tool_calls=None):
    return models.ModelReply(
        text="", tier="coordinator", provider="deepseek",
        model="deepseek-flash", input_tokens=10, output_tokens=5,
        tool_calls=tool_calls,
    )


def test_bridge_answers_on_loopback(boot):
    client = TestClient(bridge.app)
    health = client.get("/api/ui/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    state = client.get("/api/ui/state")
    assert state.status_code == 200
    assert "console_state" in state.json()


def test_typed_intake_queues_one_task(boot):
    result = intake.submit("buy XLK", store=boot["store"])
    assert result["status"] == "queued"
    note = read_note(result["task_id"])
    assert note.status == "queued"
    assert note.ticker == "XLK"
    assert note.type == "signal"


def test_coordinator_runs_with_mocked_model(boot, monkeypatch):
    task = TaskNote(
        id="2026-12-09-boot-001", agent="signal", status="queued",
        type="signal",
        body=new_task_body(summary="Boot demo task.", numbers="None.",
                           next_step="Rank the sectors.", deps=[]),
    )
    create_task(task)
    update_status(task.id, "working")
    calls = []

    def fake_complete(*args, **kwargs):
        calls.append(1)
        return _reply(tool_calls=[{
            "function": {"name": "vault_list", "arguments": "{}"},
        }]) if len(calls) == 1 else _reply()

    monkeypatch.setattr(models, "complete", fake_complete)
    result = run_task(task.id, GuardState())
    assert calls
    assert result.rounds_used >= 1
    assert read_note(task.id).status in ("blocked", "done")


def test_sector_sim_runs_through_approval_gate(boot, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    history = sim._load_history()
    checkpoints = sim.weekly_checkpoints(history, date(2023, 1, 1), date(2023, 1, 31))[:1]
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["checkpoints"] == 1
    assert summary["moves"] == 1
    assert summary["rejected"] == 0
    note = read_note(f"sim-{checkpoints[0].isoformat()}")
    assert note.status == "done"
    assert approval.read_request() == {}


def test_kill_freezes_before_any_model_call(boot, monkeypatch):
    task = TaskNote(
        id="2026-12-09-boot-002", agent="signal", status="queued",
        type="signal",
        body=new_task_body(summary="Kill demo task.", numbers="None.",
                           next_step="Rank the sectors.", deps=[]),
    )
    create_task(task)
    update_status(task.id, "working")
    calls = []
    monkeypatch.setattr(models, "complete",
                        lambda *a, **k: calls.append(1) or _reply())
    result = run_task(task.id, GuardState(kill_active=True))
    assert result.done is False
    assert result.reason_code == "KILL_SWITCH"
    assert calls == []


def test_restart_reads_state_back_from_disk(boot):
    store = boot["store"]
    store.update(current_task_id="sim-2023-01-06", current_status="done",
                 kill_active=False)
    reopened = StateStore(boot["tmp"] / "state.json")
    state = reopened.read()
    assert state["current_task_id"] == "sim-2023-01-06"
    assert state["current_status"] == "done"


def test_boot_units_exist_and_point_at_the_bridge():
    root = Path(__file__).resolve().parent.parent
    bridge_unit = (root / "systemd" / "bridge.service").read_text()
    assert "uvicorn si_console.bridge:app" in bridge_unit
    assert "--host 127.0.0.1 --port 8001" in bridge_unit
    assert "ExecStopPost" in bridge_unit
    mini = (root / "systemd" / "kiosk-mini.service").read_text()
    assert "SI_KIOSK_POSITION=0,0" in mini
    assert "SI_KIOSK_SIZE=1024,600" in mini
    monitor = (root / "systemd" / "kiosk-monitor.service").read_text()
    assert "SI_KIOSK_POSITION=1024,0" in monitor
    assert "After=bridge.service" in monitor
    assert "After=bridge.service" in mini
    coordinator_unit = (root / "systemd" / "coordinator.service").read_text()
    assert "si_console.coordinator" in coordinator_unit
    kiosk = (root / "deploy" / "kiosk.sh").read_text()
    assert "127.0.0.1:8001" in kiosk
    assert "--window-size" in kiosk
