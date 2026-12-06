# Dec 9 demo readiness: sector checkpoint on the monitor, the sim
# approval line as a weight (not dollars), live kill/fault takeovers,
# and the 7 inch 1024x600 mini panel. No Pi, no keys, no browser:
# the Python tests build snapshots from real files, the Node test
# (dashboard/mockups/js/test-live.js) drives the live adapter.
"""UI tests for the Dec 9 demo: sector sim display and mini panel."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import approval, bridge, config, ui_snapshot
from si_console.state_store import StateStore
from si_console.vault import TaskNote, create_task, new_task_body, update_status

ROOT = Path(__file__).resolve().parent.parent
STRINGS = json.loads((ROOT / "dashboard" / "strings.json").read_text(encoding="utf-8"))
MARKUP = ROOT / "dashboard" / "mockups"

SIM_PROPOSAL = (
    "Paper simulation 2023-06-30 (sector_rules rules). "
    "Paper simulation only, not trading advice. "
    "Target: XLK 34%, XLV 33%, XLY 33%. Cash weight 0%."
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    monkeypatch.setattr(config, "APPROVAL_TIMEOUT_SECONDS", 120)
    monkeypatch.setattr(ui_snapshot.telemetry, "rows", lambda limit=200: [])
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(bridge, "state_store", store)
    create_task(
        TaskNote(
            id="sim-2023-06-30",
            agent="execution",
            status="working",
            type="order",
            ticker="XLK",
            amount=0.67,
            risk_check="pass",
            replay_date="2023-06-30",
            proposal=SIM_PROPOSAL,
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    update_status("sim-2023-06-30", "working")
    create_task(
        TaskNote(
            id="t-001",
            agent="execution",
            status="working",
            type="order",
            ticker="XLK",
            amount=2000,
            risk_check="pass",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    update_status("t-001", "working")
    return store


def _sim_pending(env):
    env.update(
        current_task_id="sim-2023-06-30",
        current_status="working",
        mode="sim",
        replay="2023-06-30",
        approval_pending=True,
    )
    request = approval.write_request(
        "sim-2023-06-30", "run_python", {"command": "run_python sector_rules"}
    )
    return ui_snapshot.build(env, request)


def test_sim_snapshot_carries_checkpoint(env):
    env.update(current_task_id="sim-2023-06-30", mode="sim", replay="2023-06-30")
    sector = ui_snapshot.build(env)["sector"]
    assert sector is not None
    assert sector["checkpoint"] == "2023-06-30"
    assert sector["source"] == "sector_rules"
    assert "XLK 34%" in sector["proposal"]
    assert sector["ticker"] == "XLK"
    assert sector["invested"] == 0.67
    assert sector["approval"] is None
    assert sector["confidence"] is None


def test_sim_confidence_comes_from_newest_judge(env, monkeypatch):
    monkeypatch.setattr(
        ui_snapshot.telemetry,
        "rows",
        lambda limit=200: [
            {"kind": "judge", "ok": 1, "confidence": 0.86, "slot": "stand-in"}
        ],
    )
    env.update(current_task_id="sim-2023-06-30", mode="sim", replay="2023-06-30")
    sector = ui_snapshot.build(env)["sector"]
    assert sector["confidence"] == 0.86


def test_sim_approval_action_is_a_weight_not_dollars(env):
    snap = _sim_pending(env)
    action = snap["approval"]["action"]
    assert action["id"] == "ui_act_sim_buy"
    assert action["params"] == {"ticker": "XLK", "pct": "67%"}
    assert snap["approval"]["why"] == {
        "id": "ui_why_rank",
        "params": {"ticker": "XLK", "months": 12},
    }
    assert snap["sector"]["approval"] == "pending"
    rendered = STRINGS["en"]["ui_act_sim_buy"].format(**action["params"])
    assert rendered == "Move 67% of the paper portfolio into XLK"


def test_sim_cash_target_action(env):
    create_task(
        TaskNote(
            id="sim-2023-07-07",
            agent="execution",
            status="working",
            type="order",
            ticker="",
            amount=0.0,
            risk_check="pass",
            replay_date="2023-07-07",
            proposal="Paper simulation 2023-07-07 (sector_rules rules). Target: hold cash.",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    update_status("sim-2023-07-07", "working")
    env.update(current_task_id="sim-2023-07-07", approval_pending=True)
    request = approval.write_request("sim-2023-07-07", "run_python", {})
    snap = ui_snapshot.build(env, request)
    assert snap["approval"]["action"]["id"] == "ui_act_sim_cash"
    assert snap["sector"]["checkpoint"] == "2023-07-07"


def test_sim_approval_state_follows_task_status(env):
    snap = _sim_pending(env)
    assert snap["sector"]["approval"] == "pending"
    env.update(approval_pending=False)
    update_status("sim-2023-06-30", "done")
    assert ui_snapshot.build(env)["sector"]["approval"] == "approved"
    # Done and blocked are terminal in the vault, so the rejected case
    # needs its own task: a red press blocks a fresh checkpoint.
    create_task(
        TaskNote(
            id="sim-2023-07-07",
            agent="execution",
            status="working",
            type="order",
            ticker="XLK",
            amount=0.67,
            risk_check="pass",
            replay_date="2023-07-07",
            proposal="Paper simulation 2023-07-07 (sector_rules rules).",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    update_status("sim-2023-07-07", "working")
    env.update(current_task_id="sim-2023-07-07")
    update_status("sim-2023-07-07", "blocked", "HUMAN_REJECT")
    assert ui_snapshot.build(env)["sector"]["approval"] == "rejected"


def test_non_sim_task_has_no_sector(env):
    env.update(current_task_id="t-001", mode="booth")
    snap = ui_snapshot.build(env)
    assert snap["sector"] is None
    assert snap["approval"] is None


def test_sector_and_sim_action_strings_resolve_both_languages():
    for key in (
        "ui_act_sim_buy",
        "ui_act_sim_cash",
        "ui_sector_title",
        "ui_sector_checkpoint",
        "ui_sector_source",
        "ui_sector_move",
        "ui_sector_confidence",
        "ui_sector_approval_pending",
        "ui_sector_approval_approved",
        "ui_sector_approval_rejected",
        "ui_sector_approval_none",
    ):
        assert STRINGS["en"].get(key), f"{key} missing in EN"
        assert STRINGS["zh"].get(key), f"{key} missing in ZH"
    for state in ("pending", "approved", "rejected", "none"):
        assert STRINGS["en"][f"ui_sector_approval_{state}"]


def test_ui_state_endpoint_returns_sector(env):
    from fastapi.testclient import TestClient

    env.update(current_task_id="sim-2023-06-30", mode="sim", replay="2023-06-30")
    res = TestClient(bridge.app).get("/api/ui/state")
    assert res.status_code == 200
    sector = res.json()["sector"]
    assert sector["checkpoint"] == "2023-06-30"
    assert sector["source"] == "sector_rules"


def test_mini_panel_is_1024x600_and_sim_pages_exist():
    mini = (MARKUP / "mini.html").read_text(encoding="utf-8")
    assert "width=1024" in mini
    css = (MARKUP / "theme" / "mini.css").read_text(encoding="utf-8")
    assert "width: 1024px; height: 600px" in css
    assert "scale(1.25)" in css
    states = json.loads((MARKUP / "states.json").read_text(encoding="utf-8"))
    assert "sim-checkpoint" in states
    assert "sim-approved" in states
    for page in (
        "mini-sim-checkpoint.html",
        "monitor-sim-checkpoint.html",
        "mini-sim-approved.html",
        "monitor-sim-approved.html",
    ):
        assert (MARKUP / "states" / page).exists(), page


def test_kiosk_monitor_starts_at_x1024():
    service = (ROOT / "systemd" / "kiosk-monitor.service").read_text(encoding="utf-8")
    assert "SI_KIOSK_POSITION=1024,0" in service
