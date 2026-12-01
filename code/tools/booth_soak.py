# Booth soak: run the approval/expiry cycle many times with fake pins
# and a fixed clock, then assert no drift between state.json and the
# vault. No Pi, no key, no network. Run from code/:
#     python tools/booth_soak.py [cycles]
"""Deterministic soak of the live approval loop."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from si_console import approval, bridge, config  # noqa: E402
from si_console.state_store import ClaimStore, StateStore  # noqa: E402
from si_console.vault import TaskNote, create_task, new_task_body, read_note, update_status  # noqa: E402


def soak(cycles: int) -> dict:
    root = Path(tempfile.mkdtemp(prefix="si-soak-"))
    (root / "tasks").mkdir(parents=True)
    config.VAULT_PATH = root
    config.APPROVAL_PATH = root / "approval.json"
    config.OUTBOX_PATH = root / "outbox.json"
    store = StateStore(root / "state.json")
    bridge.state_store = store
    bridge.claim_store = ClaimStore(root / "claims.json")
    for name, value in (
        ("kill_active", False), ("resume_required", False),
        ("approval_pending", False), ("approval_task_id", ""),
    ):
        setattr(bridge, name, value)

    outcomes = {"approved": 0, "rejected": 0, "expired": 0, "killed": 0}
    for i in range(cycles):
        task_id = f"soak-{i}"
        create_task(TaskNote(
            id=task_id, agent="execution", status="queued", type="order",
            risk_check="pass", body=new_task_body("S.", "N.", "N.", []),
        ))
        update_status(task_id, "working")
        request = approval.write_request(task_id, "shell_run", {"command": "ls -l"})
        bridge.poll_approval(now=request["requested_at"] + 1)
        mode = ("approved", "rejected", "expired", "killed")[i % 4]
        if mode == "approved":
            assert bridge.on_green_press()["status"] == "approved"
            assert read_note(task_id).approved_by == "human"
        elif mode == "rejected":
            assert bridge.on_red_press()["status"] == "rejected"
            assert read_note(task_id).risk_reason == "HUMAN_REJECT"
        elif mode == "expired":
            bridge.poll_approval(now=request["requested_at"] + 121)
            assert read_note(task_id).risk_reason == "HUMAN_TIMEOUT"
        else:
            bridge.on_kill(True)
            assert read_note(task_id).risk_reason == "KILL_SWITCH"
            bridge.on_kill(False)
            assert bridge.on_green_press()["status"] == "resumed"
        outcomes[mode] += 1
        assert approval.read_request() == {}
        assert store.read()["approval_pending"] is False

    return {"cycles": cycles, "outcomes": outcomes, "dir": str(root)}


def main() -> None:
    cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    result = soak(cycles)
    print(f"soak OK: {result['cycles']} cycles, {result['outcomes']}")


if __name__ == "__main__":
    main()
