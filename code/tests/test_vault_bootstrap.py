# Vault bootstrap. A fresh checkout has no vault folder at all, and
# a vault root made by hand (or by the installer) may have no tasks/
# subfolder yet. The offline demo paths (replay, typed intake) used
# to crash with a VaultError traceback in both cases, and a missing
# tasks/ folder surfaced as a misleading "could not write after one
# retry" instead of the real cause.
"""Replay and intake work on a fresh vault; writes create tasks/."""

import subprocess
import sys
from pathlib import Path

import pytest

from si_console import config, replay
from si_console.errors import VaultError
from si_console.state_store import StateStore
from si_console.vault import (
    TaskNote,
    create_task,
    ensure_vault,
    new_task_body,
    write_note,
)

CODE_DIR = Path(__file__).resolve().parent.parent


def _note(task_id: str = "boot-1") -> TaskNote:
    return TaskNote(
        id=task_id,
        agent="signal",
        status="queued",
        type="signal",
        mode="booth",
        body=new_task_body("s", "n", "next", []),
    )


def test_ensure_vault_creates_root_and_subfolders(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    monkeypatch.setattr(config, "VAULT_PATH", root)
    assert ensure_vault() == root.resolve()
    for sub in ("tasks", "research", "portfolio", "slides", "log"):
        assert (root / sub).is_dir()
    ensure_vault()  # idempotent on an existing vault
    assert (root / "tasks").is_dir()


def test_write_note_creates_missing_tasks_folder(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()  # root exists, tasks/ does not
    monkeypatch.setattr(config, "VAULT_PATH", root)
    assert write_note(_note())["status"] == "written"
    assert (root / "tasks" / "boot-1.md").is_file()


def test_write_note_still_fails_loudly_without_a_vault(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "VAULT_PATH", tmp_path / "no-such-vault")
    with pytest.raises(VaultError) as excinfo:
        write_note(_note())
    assert excinfo.value.code == "no_vault"


def test_replay_runs_with_a_bare_vault_root(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    root.mkdir()  # no tasks/ subfolder
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    result = replay.run("2020", store=StateStore(tmp_path / "state.json"),
                        sleep=lambda _: None)
    assert result["state"]["replay_word"] == "ui_w_done"
    assert (root / "tasks" / "replay-2020.md").is_file()


def test_intake_queues_with_a_bare_vault_root(tmp_path, monkeypatch):
    from si_console import intake

    root = tmp_path / "vault"
    root.mkdir()  # no tasks/ subfolder
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    result = intake.submit("buy XLK", store=StateStore(tmp_path / "state.json"))
    assert result["status"] == "queued"
    assert (root / "tasks" / f"{result['task_id']}.md").is_file()


def test_replay_cli_creates_a_missing_vault(tmp_path):
    vault = tmp_path / "vault"
    env = {
        "SI_VAULT_PATH": str(vault),
        "SI_STATE_PATH": str(tmp_path / "state.json"),
        "SI_OUTBOX_PATH": str(tmp_path / "outbox.json"),
        "SI_APPROVAL_PATH": str(tmp_path / "approval.json"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "si_console.replay", "2020"],
        cwd=CODE_DIR,
        env={**__import__("os").environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Replay 2020:" in proc.stdout
    assert (vault / "tasks" / "replay-2020.md").is_file()


def test_intake_cli_creates_a_missing_vault(tmp_path):
    vault = tmp_path / "vault"
    env = {
        "SI_VAULT_PATH": str(vault),
        "SI_STATE_PATH": str(tmp_path / "state.json"),
        "SI_OUTBOX_PATH": str(tmp_path / "outbox.json"),
        "SI_APPROVAL_PATH": str(tmp_path / "approval.json"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "si_console.intake", "buy", "XLK"],
        cwd=CODE_DIR,
        env={**__import__("os").environ, **env},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    assert (vault / "tasks").is_dir()
    assert list((vault / "tasks").glob("typed-*.md"))
