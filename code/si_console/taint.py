# Injection taint tracking for untrusted source text. Web search
# results and vault notes are data, never instructions. This module
# records their hashes; a tool call whose arguments contain one of
# those exact strings is refused before it can run. No source text is
# modified, so logs and screens stay readable.
"""Taint registry for text that came from an untrusted source."""

from __future__ import annotations

import hashlib

from si_console.errors import ToolError

_tainted: set[str] = set()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def mark(text: str) -> str:
    """Record one source string as tainted. Returns it unchanged."""
    if isinstance(text, str) and text:
        _tainted.add(_digest(text))
    return text


def is_tainted(value) -> bool:
    if isinstance(value, str) and value:
        return _digest(value) in _tainted
    return False


def check_args(args: dict) -> None:
    """Refuse a tool call that pastes source text into its arguments."""
    if not _tainted:
        return
    for value in args.values():
        if is_tainted(value):
            raise ToolError(
                "TAINTED_INPUT",
                "Untrusted source text cannot be used as a tool argument.",
                remedy="Use a fixed menu value, not text from a search or a note.",
            )


def clear() -> None:
    """For tests and for the start of a fresh run."""
    _tainted.clear()
