# Explicit console state machine. Today the four spec states are
# implied by task status plus flags in state.json, which makes it
# possible for two readers to disagree. This module owns the states
# and the legal transitions. It does not drive GPIO or screens: it
# derives one state from the same files they read and rejects illegal
# transitions, so a button or a stale note cannot jump straight from
# KILLED to AWAITING_APPROVAL.
"""Explicit IDLE / RUNNING / AWAITING_APPROVAL / KILLED state machine."""

from __future__ import annotations

from si_console.errors import GuardError

IDLE = "IDLE"
RUNNING = "RUNNING"
AWAITING_APPROVAL = "AWAITING_APPROVAL"
KILLED = "KILLED"
STATES = (IDLE, RUNNING, AWAITING_APPROVAL, KILLED)

# A kill always wins. The only exit from KILLED is RESET, which is
# switch release plus one green press; it never resumes a half done
# action and never approves a stale proposal.
_TRANSITIONS = {
    IDLE: {"START": RUNNING, "KILL": KILLED},
    RUNNING: {
        "ASK": AWAITING_APPROVAL,
        "FINISH": IDLE,
        "BLOCK": IDLE,
        "KILL": KILLED,
    },
    AWAITING_APPROVAL: {
        "GREEN": RUNNING,
        "RED": IDLE,
        "TIMEOUT": IDLE,
        "KILL": KILLED,
    },
    KILLED: {"RESET": IDLE},
}


def from_state(state: dict) -> str:
    """Derive the machine state from the screen cache. Kill wins over
    everything, matching the screen priority rules."""
    if state.get("kill_active") or state.get("resume_required"):
        return KILLED
    if state.get("approval_pending"):
        return AWAITING_APPROVAL
    if state.get("current_status") in ("queued", "working"):
        return RUNNING
    return IDLE


def transition(current: str, event: str) -> str:
    """Return the next state or raise GUARD_BLOCK on an illegal jump."""
    if current not in STATES:
        raise GuardError("GUARD_BLOCK", f"Unknown machine state: {current!r}.")
    if event not in _TRANSITIONS[current]:
        raise GuardError(
            "GUARD_BLOCK",
            f"Cannot {event} from {current}.",
            remedy=f"Allowed: {', '.join(sorted(_TRANSITIONS[current]))}.",
        )
    return _TRANSITIONS[current][event]


def allows(current: str, event: str) -> bool:
    try:
        transition(current, event)
    except GuardError:
        return False
    return True
