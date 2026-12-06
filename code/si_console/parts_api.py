# JSON view of the parts self-test, for the bridge endpoint.
# No hardware is claimed: parts that cannot be tested here come
# back SKIPPED, never a fake PASS.
"""Parts self-test as JSON, for GET /health/parts."""

from __future__ import annotations

from si_console import parts


def parts_table(probes: dict | None = None) -> list[dict]:
    """The parts table: one {id, status, reason, cause, fix} dict
    per part. probes=None runs the live read-only checks; pass a
    probes dict to fake every check (tests)."""
    return parts.self_test(probes=probes)
