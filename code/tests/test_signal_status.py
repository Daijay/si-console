# Signal role can finish its own task. Regression: signal could not
# call update_task_status, so every signal task escalated at the round
# limit even when the work was done. Done on an order task still needs
# a green press, for every role including signal.
"""Signal role and update_task_status tests. Mocked DeepSeek, temp vault."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, coordinator, models
from si_console.coordinator import run_task
from si_console.guard import GuardState
from si_console.tools import tool_names_for_role
from si_console.vault import (
    TaskNote,
    create_task,
    new_task_body,
    read_note,
    update_status,
)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Point the vault at a temp folder. Returns the folder."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    return root


def _make_task(task_id, task_type="signal"):
    note = TaskNote(
        id=task_id,
        agent="signal",
        status="queued",
        type=task_type,
        body=new_task_body(
            summary="Test signal task.",
            numbers="No prices in this test.",
            next_step="Rank the sectors.",
            deps=[],
        ),
    )
    create_task(note)
    update_status(task_id, "working")
    return note


def _reply(tool_calls=None, data=None):
    return models.ModelReply(
        text="",
        tier="coordinator",
        provider="deepseek",
        model="deepseek-flash",
        input_tokens=10,
        output_tokens=5,
        data=data,
        tool_calls=tool_calls,
    )


def _tool_call(name, args):
    return {"function": {"name": name, "arguments": json.dumps(args)}}


def test_signal_marks_own_signal_task_done(vault, monkeypatch):
    """A signal task finishes in one round once the role may call
    update_task_status. Before the fix this was a GUARD_BLOCK, the
    round was rejected, and the task escalated with ROUND_LIMIT."""
    _make_task("2026-12-02-signal-001")

    def fake_complete(*args, **kwargs):
        return _reply(
            tool_calls=[
                _tool_call(
                    "update_task_status",
                    {"task_id": "2026-12-02-signal-001", "status": "done"},
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    result = run_task("2026-12-02-signal-001", GuardState())
    assert result.done is True
    assert result.rounds_used == 1
    assert read_note("2026-12-02-signal-001").status == "done"


def test_signal_done_on_order_task_still_needs_green(vault, monkeypatch):
    """Done on an order task needs approval even for signal. With no
    green press the call never runs and the task blocks on timeout,
    it is never marked done."""
    _make_task("2026-12-02-signal-002", task_type="order")

    def fake_complete(*args, **kwargs):
        return _reply(
            tool_calls=[
                _tool_call(
                    "update_task_status",
                    {"task_id": "2026-12-02-signal-002", "status": "done"},
                )
            ]
        )

    monkeypatch.setattr(models, "complete", fake_complete)
    # Fake clock: each poll advances a minute, so 120 s expires fast.
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(
        coordinator, "_sleep", lambda seconds: clock.__setitem__(0, clock[0] + 60)
    )
    result = run_task("2026-12-02-signal-002", GuardState())
    assert result.done is False
    assert result.reason_code == "HUMAN_TIMEOUT"
    assert any(
        "approval timeout for update_task_status" in line
        for line in result.log_lines
    )
    task = read_note("2026-12-02-signal-002")
    assert task.status == "blocked"
    assert task.status != "done"


def test_signal_tool_list_has_status_not_shell_or_slides(vault):
    """The role gain is narrow: status only. Signal still may not
    run shell commands or make slides."""
    names = tool_names_for_role("signal")
    assert "update_task_status" in names
    assert "shell_run" not in names
    assert "make_slides" not in names
