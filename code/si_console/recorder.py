# Live-run recorder. One line per tool call, written outside the vault
# so a replay can feed the same validation and GUARD path a live run
# used. The file is append-only JSONL: a crash loses at most the last
# line, and the player skips malformed lines.
"""Append-only record of live tool calls, for offline replay."""

from __future__ import annotations

import json
import time
from pathlib import Path

from si_console import config


def record_path() -> Path:
    return Path(config.RECORD_PATH)


def clear() -> None:
    record_path().write_text("", encoding="utf-8")


def append(name: str, args: dict, task_id: str = "") -> dict:
    """Record one validated tool call. Never store keys or full notes."""
    event = {
        "tool": name,
        "args": args,
        "task_id": task_id,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    path = record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def load() -> list[dict]:
    """Read the recording, skipping a torn last line."""
    path = record_path()
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("tool"):
            events.append(event)
    return events
