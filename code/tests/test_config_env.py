# Config must survive a typo in .env. Every numeric setting is read
# at import time, and one bad value used to raise ValueError and stop
# the bridge, the coordinator and the smoke check from starting at
# all (only SI_STT_MAX_SECONDS was guarded). These tests re-import
# config in a subprocess, because the module reads the environment
# once at import and the running test process already imported it.
"""A malformed numeric .env value falls back to the default."""

import os
import subprocess
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent

SNIPPET = (
    "from si_console import config; "
    "print(config.DEEPSEEK_DAILY_CAP_USD, config.ROUND_LIMIT, "
    "config.BRIDGE_PORT, config.STT_MAX_SECONDS, "
    "config.REPLAY_CASH_RESERVE, config.BRIEFING_HOUR)"
)


def _run(extra_env: dict) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(extra_env)
    # Keep the test's own .env out of the way: the child reads the
    # same code/.env, which is empty/absent in the repo.
    return subprocess.run(
        [sys.executable, "-c", SNIPPET],
        cwd=CODE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_bad_numeric_env_values_fall_back_to_defaults():
    proc = _run({
        "SI_DEEPSEEK_DAILY_CAP_USD": "abc",
        "SI_ROUND_LIMIT": "xyz",
        "SI_BRIDGE_PORT": "notaport",
        "SI_STT_MAX_SECONDS": "nope",
        "SI_REPLAY_CASH_RESERVE": "lots",
        "SI_BRIEFING_HOUR": "25ish",
    })
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "5.0 3 8001 30 0.1 11"
    assert "WARN" in proc.stderr


def test_valid_numeric_env_values_are_still_honoured():
    proc = _run({
        "SI_DEEPSEEK_DAILY_CAP_USD": "2.5",
        "SI_ROUND_LIMIT": "5",
        "SI_BRIDGE_PORT": "8123",
        "SI_STT_MAX_SECONDS": "10",
        "SI_REPLAY_CASH_RESERVE": "0.2",
        "SI_BRIEFING_HOUR": "9",
    })
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "2.5 5 8123 10 0.2 9"


def test_empty_numeric_env_values_use_defaults():
    proc = _run({
        "SI_DEEPSEEK_DAILY_CAP_USD": "",
        "SI_ROUND_LIMIT": "",
        "SI_BRIDGE_PORT": "",
    })
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "5.0 3 8001 30 0.1 11"
