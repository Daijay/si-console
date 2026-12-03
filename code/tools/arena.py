# Arena contest runner. Compares worker tiers for a set of prompts
# using the same rules-only router the coordinator uses. --dry makes
# no model calls, so it is safe to run at the booth. Without --dry it
# dispatches through the router and can spend API credits.
"""Compare routes for a list of prompts. Usage: python tools/arena.py --dry"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from si_console import router  # noqa: E402

PROMPTS = [
    ("signal", "Rank the sector ETFs for the replay date."),
    ("format", "Shorten this status line to one line."),
    ("code", "Debug the import error in the bridge."),
    ("research", "Summarise the notes on this sector."),
]


def contest(prompts=None, dry: bool = True) -> list[dict]:
    rows = []
    for skill, prompt in prompts or PROMPTS:
        decision = router.route(prompt, skill)
        rows.append({"skill": skill, "tier": decision.tier, "reason": decision.reason})
        if not dry:
            result = router.dispatch(prompt, skill=skill)
            rows[-1]["status"] = (
                "escalate" if result.escalate else
                "zero_path" if result.zero_path else "ran"
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry", action="store_true", help="route only, no model calls")
    args = parser.parse_args()
    for row in contest(dry=args.dry):
        print(f"{row['skill']:<10} {row['tier']:<3} {row['reason']}")


if __name__ == "__main__":
    main()
