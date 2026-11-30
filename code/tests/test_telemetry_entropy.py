"""Focused tests for judge entropy telemetry and the existing SQLite upgrade."""

import math
import sqlite3

import pytest

from si_console import config, telemetry
from si_console.ui_snapshot import _judge


def test_two_equal_choices_have_maximum_entropy():
    result = telemetry.probability_metrics({"left": 0.5, "right": 0.5})
    assert result == {"entropy_bits": 1.0, "entropy_norm": 1.0, "probability_count": 2}


def test_skewed_choices_have_low_entropy():
    result = telemetry.probability_metrics({"left": 0.99, "right": 0.01})
    assert result is not None
    assert result["entropy_bits"] < 0.1
    assert result["entropy_norm"] < 0.1


def test_three_equal_choices_have_maximum_normalized_entropy():
    result = telemetry.probability_metrics({"a": 1 / 3, "b": 1 / 3, "c": 1 / 3})
    assert result is not None
    assert result["entropy_bits"] == pytest.approx(math.log2(3), abs=1e-6)
    assert result["entropy_norm"] == 1.0


@pytest.mark.parametrize("probabilities", [
    None, {}, {"only": 1.0}, {"a": 0.5, "b": 0.4},
    {"a": -0.1, "b": 1.1}, {"a": float("nan"), "b": 0.0},
    {"a": float("inf"), "b": 0.0}, {"a": True, "b": 0.0},
    {"a": 0.0, "b": 0.0},
])
def test_invalid_distributions_are_unavailable(probabilities):
    assert telemetry.probability_metrics(probabilities) is None


def test_rounding_error_is_normalized():
    result = telemetry.probability_metrics({"a": 0.5001, "b": 0.5001})
    assert result is not None and result["entropy_norm"] == 1.0


def test_judge_telemetry_fields_are_written():
    telemetry.record(
        kind="judge", model="jev-1.14.0", ok=True,
        judge_confidence=0.91, judge_entropy_bits=0.08,
        judge_entropy_norm=0.08, judge_probability_count=2,
    )
    row = telemetry.rows(limit=1)[0]
    assert row["kind"] == "judge"
    assert row["judge_confidence"] == pytest.approx(0.91)
    assert row["judge_entropy_norm"] == pytest.approx(0.08)
    assert row["judge_probability_count"] == 2


def test_snapshot_exposes_latest_valid_metrics(monkeypatch):
    monkeypatch.setattr(telemetry, "rows", lambda limit=100: [{
        "kind": "judge", "ok": 1, "model": "jev-1.14.0",
        "judge_confidence": 0.91, "judge_entropy_bits": 0.08,
        "judge_entropy_norm": 0.08, "judge_probability_count": 2,
    }])
    assert _judge() == {
        "score": 0.91, "tier": "jev-1.14.0", "entropy_norm": 0.08,
        "entropy_bits": 0.08, "probability_count": 2,
    }


def test_failed_latest_judge_does_not_show_old_score(monkeypatch):
    monkeypatch.setattr(telemetry, "rows", lambda limit=100: [
        {"kind": "judge", "ok": 0, "judge_confidence": None},
        {"kind": "judge", "ok": 1, "model": "old", "judge_confidence": 0.95},
    ])
    assert _judge() is None


def test_old_database_is_migrated_without_losing_rows(tmp_path, monkeypatch):
    path = tmp_path / "old-telemetry.sqlite"
    monkeypatch.setattr(config, "TELEMETRY_PATH", path)
    conn = sqlite3.connect(path)
    conn.execute("""CREATE TABLE model_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
        kind TEXT NOT NULL, pane TEXT, tier TEXT, slot TEXT, provider TEXT,
        model TEXT, route_reason TEXT, input_tokens INTEGER, output_tokens INTEGER,
        latency_ms INTEGER, cost_usd REAL, ok INTEGER NOT NULL, error_code TEXT
    )""")
    conn.execute(
        "INSERT INTO model_calls (ts, kind, ok, error_code) VALUES (?, ?, ?, ?)",
        ("2026-11-28T12:00:00Z", "chat", 1, ""),
    )
    conn.commit()
    conn.close()
    migrated = telemetry._connect()
    try:
        columns = {row[1] for row in migrated.execute("PRAGMA table_info(model_calls)")}
        assert {"judge_confidence", "judge_entropy_bits", "judge_entropy_norm",
                "judge_probability_count"}.issubset(columns)
        row = migrated.execute(
            "SELECT ts, kind, ok, judge_confidence FROM model_calls WHERE id = 1"
        ).fetchone()
        assert row == ("2026-11-28T12:00:00Z", "chat", 1, None)
    finally:
        migrated.close()
