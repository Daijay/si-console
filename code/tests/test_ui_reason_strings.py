# Every valid reason code must have screen text in both languages.
# ui_snapshot builds outcome.id as f"ui_reason_{code}", so the old
# checker could not see these ids and 24 of 27 had no sentence. The
# kiosk would have painted a raw id instead of a word. No Pi, no keys.
"""Reason-code screen copy coverage tests."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from si_console import config, vault
from si_console.state_store import StateStore
from si_console.ui_snapshot import build

STRINGS = Path(__file__).resolve().parent.parent / "dashboard" / "strings.json"


def test_every_reason_code_has_both_languages():
    data = json.loads(STRINGS.read_text(encoding="utf-8"))
    for code in vault.REASON_CODES:
        key = f"ui_reason_{code}"
        assert data["en"].get(key), f"{key} missing in EN"
        assert data["zh"].get(key), f"{key} missing in ZH"


def test_snapshot_outcome_id_resolves(tmp_path, monkeypatch):
    """The emitted outcome id, not just the vault code, must resolve."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    from si_console.vault import TaskNote, create_task, new_task_body, update_status

    create_task(
        TaskNote(
            id="t-001",
            agent="coordinator",
            status="working",
            type="signal",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    update_status("t-001", "blocked", "GUARD_BLOCK")
    store = StateStore(tmp_path / "state.json")
    store.update(current_task_id="t-001")
    snap = build(store)
    assert snap["outcome"]["id"] == "ui_reason_GUARD_BLOCK"
    data = json.loads(STRINGS.read_text(encoding="utf-8"))
    assert data["en"][snap["outcome"]["id"]]
    assert data["zh"][snap["outcome"]["id"]]
