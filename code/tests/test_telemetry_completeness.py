# Telemetry completeness. The judge already computes a confidence;
# these tests prove it survives to the screen, that an old database
# gains the column without losing rows, and that a stale failure does
# not leave the screen stuck on models-down. No Pi, no key, no network.
"""Telemetry confidence, migration and fault-signal tests."""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, telemetry, ui_snapshot
from si_console.state_store import StateStore
from si_console.vault import TaskNote, create_task, new_task_body


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "telemetry.sqlite"
    monkeypatch.setattr(config, "TELEMETRY_PATH", path)
    return path


def test_confidence_is_recorded(db):
    telemetry.record(kind="judge", slot="jev", confidence=0.86, ok=True)
    row = telemetry.rows()[0]
    assert row["confidence"] == 0.86


def test_confidence_defaults_to_none(db):
    telemetry.record(kind="chat", slot="hy4", ok=True)
    assert telemetry.rows()[0]["confidence"] is None


def test_old_database_is_migrated(db):
    """A Pi that already has telemetry.sqlite must not lose rows when
    the new column is added on first connect."""
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE model_calls (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts TEXT NOT NULL, kind TEXT NOT NULL, pane TEXT, tier TEXT,"
        " slot TEXT, provider TEXT, model TEXT, route_reason TEXT,"
        " input_tokens INTEGER, output_tokens INTEGER, latency_ms INTEGER,"
        " cost_usd REAL, ok INTEGER NOT NULL, error_code TEXT)"
    )
    conn.execute(
        "INSERT INTO model_calls (ts, kind, slot, ok) VALUES (?,?,?,?)",
        ("2026-11-28T10:00:00Z", "judge", "jev", 1),
    )
    conn.commit()
    conn.close()

    assert telemetry.rows()[0]["confidence"] is None
    telemetry.record(kind="judge", slot="qwen-judge", confidence=0.7)
    rows = telemetry.rows()
    assert len(rows) == 2
    assert rows[0]["confidence"] == 0.7
    assert rows[1]["confidence"] is None

    cols = {r[1] for r in sqlite3.connect(str(db)).execute("PRAGMA table_info(model_calls)")}
    assert "confidence" in cols


def test_snapshot_shows_newest_judge_score(db, tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    create_task(
        TaskNote(
            id="t-001",
            agent="coordinator",
            status="working",
            type="signal",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    store = StateStore(tmp_path / "state.json")
    store.update(current_task_id="t-001")

    telemetry.record(kind="judge", slot="jev", confidence=0.5)
    telemetry.record(kind="judge", slot="qwen-judge", confidence=0.86)
    snap = ui_snapshot.build(store)
    assert snap["judge"] == {"score": 0.86, "tier": "qwen-judge"}


def test_newest_model_call_decides_fault(db):
    telemetry.record(kind="chat", slot="hy4", ok=False, error_code="API_TIMEOUT")
    assert ui_snapshot._models_fault(telemetry.rows(), "") is True
    telemetry.record(kind="chat", slot="hy4", ok=True)
    assert ui_snapshot._models_fault(telemetry.rows(), "") is False


def test_state_model_error_is_a_fault():
    assert ui_snapshot._models_fault([], "API_TIMEOUT") is True
