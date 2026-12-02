# serve_forever runs stuck_watchdog. Regression: the watchdog existed
# and was tested directly, but the service loop never called it, so a
# task stuck in working stayed working forever and the queue could
# never move past it.
"""Watchdog in the service loop tests. Temp vault, fake clock."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, coordinator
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
    """Point the vault at a temp folder. Returns the folder."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    return root


def _make_working(task_id, vault_root, backdate_seconds=None):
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
    if backdate_seconds is not None:
        # write_note stamps now, so render the note and write the file
        # directly to control the timestamp.
        stale = read_note(task_id)
        stale.updated = (
            datetime.now(timezone.utc) - timedelta(seconds=backdate_seconds)
        ).isoformat()
        (vault_root / "tasks" / f"{task_id}.md").write_text(
            stale.render(), encoding="utf-8"
        )
    return note


def _run_loop_bounded(monkeypatch, iterations=5):
    """Run serve_forever with a fast fake clock and a sleep that stops
    the loop. The clock jumps 15 s per call, so the 30 s watchdog
    fires within a few iterations."""
    clock = [1000.0]

    def fake_mono():
        clock[0] += 15
        return clock[0]

    monkeypatch.setattr(coordinator, "_monotonic", fake_mono)
    calls = [0]

    def fake_sleep(seconds):
        calls[0] += 1
        if calls[0] > iterations:
            raise _StopLoop

    monkeypatch.setattr("si_console.coordinator.time.sleep", fake_sleep)
    with pytest.raises(_StopLoop):
        coordinator.serve_forever()


def test_serve_forever_blocks_stale_working_task(vault, monkeypatch):
    """A task working for more than 300 s is blocked with STUCK by
    the running service, not only by a direct watchdog call."""
    _make_working("2026-12-02-stale-001", vault, backdate_seconds=400)
    _run_loop_bounded(monkeypatch)
    task = read_note("2026-12-02-stale-001")
    assert task.status == "blocked"
    assert task.risk_reason == "STUCK"


def test_serve_forever_leaves_fresh_working_task_alone(vault, monkeypatch):
    """A task updated seconds ago is not stuck. The loop leaves it
    working."""
    _make_working("2026-12-02-fresh-001", vault)
    _run_loop_bounded(monkeypatch)
    assert read_note("2026-12-02-fresh-001").status == "working"
