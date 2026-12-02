# Offline replay tests. No model, no network, no Pi: the scenario is
# a fixed script, the numbers come from the committed price CSVs, and
# the screens read the same state.json as a live run. The key check is
# that a recorded word survives the snapshot and reaches the screen.
"""Offline replay tests."""

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, replay, ui_snapshot
from si_console.state_store import StateStore

DATA = Path(__file__).resolve().parent.parent / "data" / "market"


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "DATA_DIR", DATA)
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    return StateStore(tmp_path / "state.json")


def test_scenario_dates_are_fixed():
    assert replay.scenario_date("2020") == date(2020, 3, 16)
    assert replay.scenario_date("2022") == date(2022, 6, 15)
    with pytest.raises(ValueError):
        replay.scenario_date("2023")


def test_replay_ranking_is_real_and_deterministic(env):
    a = replay.ranking("2022")
    b = replay.ranking("2022")
    assert a == b
    assert a["replay_date"] == "2022-06-15"
    assert a["proposed"]
    assert all(0 < p["weight"] <= 1 for p in a["proposed"])


def test_replay_has_no_lookahead(env):
    a = replay.ranking("2020")
    assert a["replay_date"] == "2020-03-16"
    assert "2022" not in json.dumps(a["proposed"])


def test_replay_writes_state_and_finishes_done(env):
    result = replay.run("2022", store=env, sleep=lambda _: None)
    assert result["state"]["replay"] == "2022"
    assert result["state"]["mode"] == "replay"
    assert result["state"]["replay_word"] == "ui_w_done"
    assert result["state"]["approval_pending"] is False


def test_replay_never_sets_approved_by(env):
    """Only the bridge's green button may set approved_by in the
    vault. A recorded 'approved' word must not fake a real approval."""
    replay.run("2020", store=env, sleep=lambda _: None)
    from si_console.vault import read_note

    assert read_note("replay-2020").approved_by == ""


def test_replay_writes_no_approval_request(env):
    replay.run("2020", store=env, sleep=lambda _: None)
    from si_console import approval

    assert approval.read_request() == {}


def test_snapshot_shows_recorded_word(env):
    replay.run("2022", store=env, sleep=lambda _: None)
    snap = ui_snapshot.build(env)
    assert snap["console_state"] == "ui_w_done"
    assert snap["mode"] == "replay"
    assert snap["banner"] == "ui_f_replay"
    assert snap["approval"] is None


def test_snapshot_recorded_word_survives_each_step(env):
    for word, status, seconds, message_id in replay.STEPS:
        env.update(replay_word=word, replay="2020", mode="replay", current_status=status)
        snap = ui_snapshot.build(env)
        assert snap["console_state"] == word
        assert snap["banner"] == "ui_f_replay"


def test_kill_overrides_recorded_approval(env):
    env.update(replay_word="ui_w_approved", kill_active=True, mode="replay")
    snap = ui_snapshot.build(env)
    assert snap["console_state"] == "ui_w_frozen"


def test_replay_runs_twice_in_the_same_vault(env):
    """A second run in the same vault must re-run the script, not
    silently leave the first run's done note in place. Blocked and
    done are terminal, so the second run deletes the old note first
    and creates a fresh one; the steps then advance it again."""
    from si_console.vault import read_note

    first = replay.run("2022", store=env, sleep=lambda _: None)
    assert read_note("replay-2022").status == "done"
    assert first["state"]["replay_word"] == "ui_w_done"
    second = replay.run("2022", store=env, sleep=lambda _: None)
    assert second["state"]["replay_word"] == "ui_w_done"
    assert read_note("replay-2022").status == "done"
