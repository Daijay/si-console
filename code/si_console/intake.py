# Typed task intake. The way to start a live task until speech to text
# is built, and the function speech to text will call afterwards. Text
# goes through the same fixed vocabulary as voice. It only queues a
# task: it never runs a tool and never approves anything.
#   python -m si_console.intake "buy XLK"
#   python -m si_console.intake "买入 XLK"
"""Turn one typed command into one queued task."""

from __future__ import annotations

import sys
from datetime import datetime, timezone

from si_console import approval, config, outbox, voice_intents
from si_console.errors import VaultError
from si_console.state_store import StateStore
from si_console.vault import TaskNote, create_task, ensure_vault, list_tasks, new_task_body


def submit(text: str, store: StateStore | None = None) -> dict:
    """Queue a signal task for a buy or sell command. Refused while the
    console is frozen or already has a live task."""
    state = (store or StateStore()).read()
    if state.get("kill_active") or state.get("resume_required"):
        return {"status": "refused", "note": "KILL ACTIVE"}
    intent = voice_intents.match_intent(text)
    if intent["intent"] != "propose_sector_move":
        return {"status": "refused", "note": "NOT A BUY OR SELL COMMAND"}
    live = [
        t for t in list_tasks()
        if t.status in ("queued", "working") and not t.id.startswith("replay-")
    ]
    if live or approval.read_request():
        return {"status": "refused", "note": "BUSY"}
    lang = state.get("lang") or config.LANG
    proposal = f"{intent['direction']} {intent['ticker']}"
    task = TaskNote(
        id="typed-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f"),
        agent="signal",
        status="queued",
        type="signal",
        mode=config.MODE,
        proposal=proposal,
        ticker=intent["ticker"],
        lang=lang,
        body=new_task_body(
            summary=f"Typed command: {proposal}",
            numbers="None yet. The rules engine computes them.",
            next_step="Coordinator picks this up.",
            deps=[],
        ),
    )
    create_task(task)
    outbox.publish("message", intent["sentence_id"], lang)
    return {"status": "queued", "task_id": task.id}


def main() -> None:
    try:
        # A fresh checkout has no vault yet. Typed intake is the
        # offline demo path, so create the vault folders instead of
        # crashing with a VaultError traceback (see vault.ensure_vault).
        ensure_vault()
        result = submit(" ".join(sys.argv[1:]))
    except VaultError as exc:
        print(f"Intake failed: {exc.message}")
        if exc.remedy:
            print(f"Fix: {exc.remedy}")
        raise SystemExit(2)
    print(result.get("task_id") or result["note"])
    if result["status"] != "queued":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
