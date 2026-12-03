# Simulation tests. The sector rotation sim runs through the real
# coordinator, fixed menu, GUARD and approval gate on mock pins: no
# Pi, no live model, no network. The stand-in model is deterministic.
# Green presses are simulated here only, by the fake clock hook, the
# same pattern test_approval_gate.py uses. The runner itself never
# presses a button.
"""Sector rotation simulation tests. Mocked model, temp vault, fake clock."""

import json
import math
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import approval, config, coordinator, recorder, replay, sim, telemetry
from si_console.guard import GuardState
from si_console.state_store import StateStore
from si_console.vault import TaskNote, create_task, read_note, update_status


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Temp vault and coordinator state store for every test."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(coordinator, "state_store", store)
    return root


def _clock(monkeypatch, step=0.15, on_sleep=None):
    """Fake monotonic clock and sleep. on_sleep runs after each poll."""
    now = [0.0]

    def fake_monotonic():
        return now[0]

    def fake_sleep(seconds):
        now[0] += step
        if on_sleep is not None:
            on_sleep()

    monkeypatch.setattr(coordinator, "_monotonic", fake_monotonic)
    monkeypatch.setattr(coordinator, "_sleep", fake_sleep)
    return now


def _press_green():
    """One green press, as the bridge does it: approved_by human and
    the request file cleared. Only when a request is pending."""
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


def _press_red(task_ids):
    """Red press for the given task ids, green for all others."""
    def press():
        request = approval.read_request()
        if not request:
            return
        task_id = request.get("task_id", "")
        if task_id in task_ids:
            try:
                update_status(task_id, "blocked", "HUMAN_REJECT")
            except Exception:
                pass
        else:
            _press_green()
    return press


def _three_checkpoints():
    history = sim._load_history()
    return sim.weekly_checkpoints(history, date(2023, 1, 1), date(2023, 1, 31))[:3]


def test_green_runs_each_tool_once(env, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    checkpoints = _three_checkpoints()
    assert len(checkpoints) == 3
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["checkpoints"] == 3
    assert summary["moves"] == 3
    assert summary["rejected"] == 0
    events = recorder.load()
    assert [e["tool"] for e in events] == [
        "run_python", "update_task_status",
    ] * 3
    for checkpoint in checkpoints:
        note = read_note(f"sim-{checkpoint.isoformat()}")
        assert note.status == "done"
        assert note.approved_by == ""
    assert approval.read_request() == {}


def test_red_blocks_the_move_but_not_the_run(env, monkeypatch):
    checkpoints = _three_checkpoints()
    _clock(monkeypatch, on_sleep=_press_red({f"sim-{checkpoints[1].isoformat()}"}))
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["checkpoints"] == 3
    assert summary["moves"] == 2
    assert summary["rejected"] == 1
    # The rejected checkpoint left holdings unchanged: the ledger
    # target at checkpoint 2 differs from what was executed, and the
    # nav at checkpoint 3 still reflects checkpoint 1 holdings.
    assert summary["ledger"][1]["executed"] is False
    assert summary["ledger"][1]["reason"] == "HUMAN_REJECT"
    assert summary["ledger"][2]["executed"] is True


def test_kill_freezes_the_run(env, monkeypatch):
    checkpoints = _three_checkpoints()
    pressed = [False]

    def on_sleep():
        if not pressed[0]:
            pressed[0] = True
            coordinator.state_store.update(kill_active=True)

    _clock(monkeypatch, on_sleep=on_sleep)
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["frozen"] is True
    assert summary["checkpoints"] == 1
    assert summary["moves"] == 0
    events = recorder.load()
    assert not any(e["tool"] == "run_python" for e in events)


def test_timeout_never_runs_tool(env, monkeypatch):
    _clock(monkeypatch, step=60)
    checkpoints = _three_checkpoints()[:1]
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["moves"] == 0
    assert summary["rejected"] == 1
    assert summary["ledger"][0]["reason"] == "HUMAN_TIMEOUT"
    assert recorder.load() == []
    note = read_note(f"sim-{checkpoints[0].isoformat()}")
    assert note.status == "blocked"
    assert note.risk_reason == "HUMAN_TIMEOUT"


def test_replay_from_recording_matches(env, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    checkpoints = _three_checkpoints()[:2]
    sim.run(checkpoints, sleep=lambda s: None)
    recorded = recorder.load()
    assert len(recorded) == 4
    assert [e["tool"] for e in recorded] == [
        "run_python", "update_task_status", "run_python", "update_task_status",
    ]
    before = len(recorded)
    result = replay.run_recording(sleep=lambda s: None)
    replayed = [c["tool"] for c in result["calls"]]
    assert replayed == [e["tool"] for e in recorded]
    # Nothing re-executed: the tasks are done, so replay must not run
    # a tool a second time. One press, one action, even in replay.
    assert not any("ran run_python" in line for c in result["calls"] for line in c["log"])
    assert not any("ran update_task_status" in line for c in result["calls"] for line in c["log"])
    assert len(recorder.load()) == before


def test_lookahead_never_uses_future_prices():
    history = sim._load_history()
    checkpoint = date(2023, 6, 30)
    target_now, _ = sim.target_holdings(history, checkpoint, set())
    future = {t: list(rows) for t, rows in history.items()}
    # A huge future jump after the checkpoint must not change the
    # target at all: the signal only reads closes up to the date.
    for rows in future.values():
        rows.append((date(2023, 7, 3), 10000.0))
    target_future, _ = sim.target_holdings(future, checkpoint, set())
    assert target_now == target_future


def test_no_pre_1999_data(tmp_path):
    data_dir = tmp_path / "market"
    data_dir.mkdir()
    (data_dir / "SPY.csv").write_text(
        "date,close\n1998-12-31,100.0\n2019-01-02,100.0\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="before 1999"):
        sim._load_history(data_dir)


def test_rules_seam_uses_real_module_and_falls_back(monkeypatch):
    history = sim._load_history()
    checkpoint = date(2023, 6, 30)
    # sector_rules is installed: the real module runs, not the fallback.
    target, source = sim.target_holdings(history, checkpoint, set())
    assert source == "sector_rules"
    assert target["holdings"]
    assert abs(sum(h["weight"] for h in target["holdings"]) + target["cash_weight"] - 1.0) < 0.01
    assert any("sector_rules" in note for note in target["notes"])

    class FakeRules:
        @staticmethod
        def target_holdings(history, checkpoint, current):
            return {
                "holdings": [{"ticker": "XLK", "weight": 0.9, "reason": "fake"}],
                "ranked": [],
                "cash_weight": 0.1,
                "notes": [],
            }

    monkeypatch.setitem(sys.modules, "si_console.sector_rules", FakeRules)
    target, source = sim.target_holdings(history, checkpoint, set())
    assert source == "sector_rules"
    assert target["holdings"][0]["ticker"] == "XLK"

    class BadRules:
        @staticmethod
        def target_holdings(history, checkpoint, current):
            return {"holdings": [{"ticker": "NOPE", "weight": 1.0}]}

    monkeypatch.setitem(sys.modules, "si_console.sector_rules", BadRules)
    target, source = sim.target_holdings(history, checkpoint, set())
    assert source == "fallback"

    # A module that raises falls back too.
    class RaisingRules:
        @staticmethod
        def target_holdings(history, checkpoint, current):
            raise RuntimeError("boom")

    monkeypatch.setitem(sys.modules, "si_console.sector_rules", RaisingRules)
    target, source = sim.target_holdings(history, checkpoint, set())
    assert source == "fallback"

    # No module at all falls back.
    monkeypatch.setitem(sys.modules, "si_console.sector_rules", None)
    target, source = sim.target_holdings(history, checkpoint, set())
    assert source == "fallback"
    assert any("Fallback" in note for note in target["notes"])


def test_stand_in_calls_sector_rules_with_current_holdings():
    import json

    stand_in = sim.StandInModel("task-1", date(2023, 6, 30), {"XLE", "XLF"})
    reply = stand_in.complete()
    assert len(reply.tool_calls) == 1
    call = json.loads(reply.tool_calls[0]["function"]["arguments"])
    assert call["script"] == "sector_rules"
    assert call["args"]["date"] == "2023-06-30"
    assert call["args"]["current"] == ["XLE", "XLF"]
    # Round 2 marks the order done, as before.
    reply2 = stand_in.complete()
    assert reply2.tool_calls[0]["function"]["name"] == "update_task_status"


def _vol_history(daily_return, days=200):
    from datetime import timedelta

    history = {}
    for ticker in sim.SECTOR_TICKERS:
        price = 100.0
        rows = []
        for i in range(days):
            rows.append((date(2022, 1, 3) + timedelta(days=i), price))
            price *= 1.0 + daily_return
        history[ticker] = rows
    return history


def test_fallback_vol_scale_matches_fund_method():
    import math

    flat = _vol_history(0.001)
    assert sim._vol_scale(flat, date(2022, 12, 30), ["XLK"]) == 1.0
    # Alternating +-5% log returns: annual vol about 79%, scale about 0.15.
    from datetime import timedelta

    history = {}
    for ticker in sim.SECTOR_TICKERS:
        price = 100.0
        rows = []
        for i in range(200):
            rows.append((date(2022, 1, 3) + timedelta(days=i), price))
            price *= math.exp(0.05 if i % 2 == 0 else -0.05)
        history[ticker] = rows
    scaled = sim._vol_scale(history, date(2022, 12, 30), ["XLK"])
    assert 0.1 < scaled < 0.25
    # Fewer than 21 daily returns: no estimate, fail safe to cash.
    short = _vol_history(0.001, days=10)
    assert sim._vol_scale(short, date(2022, 1, 12), ["XLK"]) == 0.0


def test_proposal_states_the_fill_deviation(env, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    checkpoints = _three_checkpoints()[:1]
    sim.run(checkpoints, sleep=lambda s: None)
    note = read_note(f"sim-{checkpoints[0].isoformat()}")
    assert "next trading day close" in note.proposal
    assert "fund fills at the next open" in note.proposal


def test_integrated_run_uses_sector_rules(env, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    checkpoints = _three_checkpoints()
    summary = sim.run(checkpoints, sleep=lambda s: None)
    assert summary["checkpoints"] == 3
    assert all(row["source"] == "sector_rules" for row in summary["ledger"])


def test_full_year_2023_reports_real_numbers(env, monkeypatch):
    _clock(monkeypatch, on_sleep=_press_green)
    history = sim._load_history()
    checkpoints = sim.weekly_checkpoints(history, date(2023, 1, 1), date(2023, 12, 31))
    summary = sim.run(checkpoints, history=history, sleep=lambda s: None)
    assert summary["checkpoints"] == len(checkpoints) == 52
    # The last checkpoint has no next trading day to fill at.
    assert summary["ledger"][-1]["executed"] is False
    assert summary["ledger"][-1]["reason"] == "NO_FILL"
    for key in ("strategy_return", "spy_return", "ew_return"):
        assert isinstance(summary[key], float)
        assert math.isfinite(summary[key])
    assert summary["final_nav"] > 0
    assert summary["spy_nav"] > 0
    assert summary["ew_nav"] > 0
    # The ledger file exists and replays the same checkpoints.
    ledger_path = Path(summary["ledger_path"])
    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 52
    assert rows[0]["date"] == checkpoints[0].isoformat()


def test_snapshot_shows_checkpoint_and_judge(env, monkeypatch):
    from si_console import ui_snapshot

    _clock(monkeypatch, on_sleep=_press_green)
    checkpoints = _three_checkpoints()[:1]
    store = StateStore()
    sim.run(checkpoints, store=store, sleep=lambda s: None)
    snapshot = ui_snapshot.build(store=store)
    assert snapshot["mode"] == "sim"
    assert snapshot["replay"] == checkpoints[0].isoformat()
    assert snapshot["judge"] is not None
    assert 0.0 <= snapshot["judge"]["score"] <= 1.0
    assert "entropy_bits" in snapshot["judge"]
    assert snapshot["approval"] is None


def test_docs_label_the_paper_simulation():
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "python -m si_console.sim" in readme
    assert "Paper simulation" in readme
    assert "not trading advice" in readme
    changelog = (root.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "sim.py" in changelog
    assert "Paper simulation" in changelog
