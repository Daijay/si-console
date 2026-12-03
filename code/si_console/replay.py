# Offline replay. A deterministic recorded run for the booth: no
# DeepSeek, no web search, no network, no Pi. It computes real numbers
# from the committed price CSVs and writes the same files the live
# path writes (vault notes, state.json, outbox.json), so the screens
# and the bridge need no replay-specific code.
#
# The replay is driven by a fixed script of steps. Each step is a
# known situation, not a model reply. The only computed part is the
# ranking, which comes from rules_engine.rank_sectors on the real
# CSVs with a fixed replay date. The same date and files always give
# the same proposal; that is the whole point of a booth demo.
#
# Replay never sets approved_by in the vault: only the bridge's green
# button may do that. The "approved" screen word comes from the
# recorded script in state.json, and the snapshot keeps showing it
# while in replay mode. No approval request file is written, so a
# replay can never be mistaken for a live proposal.
#
# Run: python -m si_console.replay 2020   (or 2022)
"""Deterministic offline replay of one booth scenario."""

from __future__ import annotations

import json
import logging
import time
from datetime import date

from si_console import config, outbox, recorder, rules_engine
from si_console.errors import VaultError
from si_console.state_store import StateStore
from si_console.vault import (
    TaskNote,
    create_task,
    delete_note,
    new_task_body,
    update_status,
)

log = logging.getLogger(__name__)

# Fixed replay dates. These are in the demo script; the price files
# go to 2023-12-29, so both dates have 60 trading days of history.
SCENARIO_DATES = {"2020": "2020-03-16", "2022": "2022-06-15"}

# One step = (screen word, task status, wait seconds, message id).
# The words are checked against strings.json by tools/check_ui_ids.py.
STEPS: list[tuple[str, str, float, str]] = [
    ("ui_w_ready", "queued", 1.0, "status_ready"),
    ("ui_w_listening", "queued", 0.8, "proposal_received"),
    ("ui_w_thinking", "working", 1.0, ""),
    ("ui_w_working", "working", 1.0, ""),
    ("ui_w_waiting", "working", 2.0, "approval_pending"),
    ("ui_w_approved", "working", 1.0, "proposal_received"),
    ("ui_w_done", "done", 1.0, "portfolio_ready"),
]


def scenario_date(scenario: str) -> date:
    value = SCENARIO_DATES.get(str(scenario))
    if value is None:
        raise ValueError(
            f"Unknown replay scenario: {scenario!r}. Use one of: "
            + ", ".join(sorted(SCENARIO_DATES))
        )
    return date.fromisoformat(value)


def ranking(scenario: str) -> dict:
    """Real ranking from real prices, up to the scenario date only."""
    return rules_engine.rank_sectors(scenario_date(scenario))


def build_task(scenario: str, result: dict) -> TaskNote:
    """One task note describing the replay proposal. The numbers are
    computed, never invented by a model."""
    return TaskNote(
        id=f"replay-{scenario}",
        agent="execution",
        status="queued",
        type="order",
        mode="booth",
        replay_date=result["replay_date"],
        proposal=result["proposal_text"],
        lang=config.LANG,
        body=new_task_body(
            summary=f"Replay {scenario}: {result['proposal_text']}",
            numbers=str(result["rules"]),
            next_step="Recorded run. No approval request is sent.",
            deps=[],
        ),
    )


def _write_state(
    store: StateStore,
    task_id: str,
    word: str,
    status: str,
    scenario: str,
) -> dict:
    store.update(
        current_task_id=task_id,
        current_agent="execution",
        current_status=status,
        approval_pending=False,
        mode="replay",
        replay=scenario,
        replay_word=word,
        lang=config.LANG,
    )
    return store.read()


def run(
    scenario: str = "2020",
    store: StateStore | None = None,
    sleep=None,
) -> dict:
    """Run one recorded scenario. Sleep is injectable so tests are
    instant. Returns the final state, the ranking and the task id."""
    scenario = str(scenario)
    result = ranking(scenario)
    store = store or StateStore()
    sleep = sleep if sleep is not None else time.sleep
    task = build_task(scenario, result)

    # A fresh vault is expected. A note left by a previous run in the
    # same vault must be replaced: blocked and done are terminal, so
    # re-queueing a done replay note would be refused, and the script
    # would run with the state file advancing while the vault note
    # stayed done. Delete only on a duplicate, after the new note
    # is built: if the replacement create fails, the old note is
    # still there.
    try:
        create_task(task)
    except VaultError as exc:
        if exc.code != "duplicate_task":
            raise
        delete_note(task.id)
        create_task(task)

    for word, status, seconds, message_id in STEPS:
        if message_id:
            outbox.publish("message", message_id, config.LANG)
        _write_state(store, task.id, word, status, scenario)
        if status == "queued":
            update_status(task.id, "queued")
        else:
            update_status(task.id, status)
        sleep(seconds)

    return {"state": store.read(), "ranking": result, "task_id": task.id}


def run_recording(store: StateStore | None = None, sleep=None) -> dict:
    """Play a recorded live run through the same validation, GUARD and
    approval path the live call used. A recorded NEEDS APPROVAL tool
    still waits for a green press; recording never bypasses the gate.
    """
    from si_console import coordinator
    from si_console.guard import GuardState
    from si_console.vault import read_note

    events = recorder.load()
    store = store or StateStore()
    sleep = sleep if sleep is not None else time.sleep
    ran = []
    for event in events:
        task_id = str(event.get("task_id", ""))
        try:
            task = read_note(task_id)
        except Exception as exc:
            log.debug("replay skipped unreadable task %s: %s", task_id, exc)
            continue
        call = {
            "function": {
                "name": event["tool"],
                "arguments": json.dumps(event.get("args") or {}),
            }
        }
        log: list = []
        try:
            coordinator._run_one_tool_call(call, task, GuardState(), log)
        except Exception as exc:  # noqa: BLE001 - one bad call must not stop playback
            log.append(f"replay failed: {type(exc).__name__}")
        ran.append({"tool": event["tool"], "log": log})
        sleep(0.01)
    return {"calls": ran, "state": store.read()}


def main() -> None:
    import sys

    from si_console.vault import ensure_vault

    scenario = sys.argv[1] if len(sys.argv) > 1 else config.REPLAY_SCENARIO
    try:
        # A fresh checkout has no vault yet. The replay is the offline
        # demo path, so create the vault folders instead of crashing
        # with a VaultError traceback (see vault.ensure_vault).
        ensure_vault()
        result = run(scenario)
    except ValueError as exc:
        print(exc)
        raise SystemExit(2) from None
    except VaultError as exc:
        print(f"Replay failed: {exc.message}")
        if exc.remedy:
            print(f"Fix: {exc.remedy}")
        raise SystemExit(2) from None
    print(f"Replay {scenario}: {result['ranking']['proposal_text']}")
    print(f"State written to {config.STATE_PATH}")


if __name__ == "__main__":
    main()
