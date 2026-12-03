# gpio_safe_state.py tests. The script runs on bridge stop and must
# never fail the stop: any failure (no Pi, no gpiozero backend, no
# state file) prints to stderr and exits 0. No Pi is needed here.
"""Bridge-stop safe-state script tests."""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CODE_DIR = Path(__file__).resolve().parent.parent


def _run_script(state: dict | None, tmp_path: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if state is None:
        env["SI_STATE_PATH"] = str(tmp_path / "missing-state.json")
    else:
        state_file = tmp_path / "state.json"
        state_file.write_text(json.dumps(state), encoding="utf-8")
        env["SI_STATE_PATH"] = str(state_file)
    return subprocess.run(
        [sys.executable, str(CODE_DIR / "deploy" / "gpio_safe_state.py")],
        capture_output=True,
        text=True,
        cwd=str(CODE_DIR),
        env=env,
        timeout=30,
    )


def test_safe_state_exits_zero_without_a_pi(tmp_path):
    """No Pi here, so gpiozero cannot open a pin: the script still
    exits 0, because a stop must never fail on the LEDs."""
    result = _run_script({"kill_active": True}, tmp_path)
    assert result.returncode == 0


def test_safe_state_exits_zero_with_no_state_file(tmp_path):
    """A missing state.json is not an error: all LEDs off, exit 0."""
    result = _run_script(None, tmp_path)
    assert result.returncode == 0


def test_safe_state_script_is_executable():
    assert (CODE_DIR / "deploy" / "gpio_safe_state.py").stat().st_mode & 0o111
