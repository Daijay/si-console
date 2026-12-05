# Live demo event stream. The coordinator and the demo tool append
# small events here while a pane is running; the demo window polls the
# file and shows the agent chain as it happens. Demo mode only.
"""Append-only live event file for the three orchestrator panes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from si_console import config


def path(pane: str) -> Path:
    pane = str(pane).upper()
    return Path(config.DEMO_APP_DIR) / f"pane-{pane.lower()}" / "events.json"


def clear(pane: str) -> None:
    target = path(pane)
    target.parent.mkdir(parents=True, exist_ok=True)
    _write(target, [])


def append(pane: str, agent: str, status: str, label: str, detail: str = "") -> None:
    if not config.DEMO_MODE:
        return
    target = path(pane)
    target.parent.mkdir(parents=True, exist_ok=True)
    events = _read(target)
    events.append({
        "agent": agent, "status": status, "label": label, "detail": detail,
        "at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ"), "delay": 0.0,
    })
    _write(target, events[-40:])


def _read(target: Path) -> list[dict]:
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _write(target: Path, events: list[dict]) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(events, handle, indent=2, ensure_ascii=False)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
