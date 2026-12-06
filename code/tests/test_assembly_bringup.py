# Assembly bring-up script tests. These check code/deploy/bringup.sh
# and code/deploy/install_pi.sh, the scripts the other assembly-day
# workstreams are building. No hardware, no network, no model keys.
#
# Rule: bash -n checks skip gracefully when a script does not exist
# yet. Every other test here FAILS clearly (not an obscure error)
# when a script is missing, so the coordinator can see what is not
# yet integrated.
"""Assembly bring-up script tests."""

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

CODE_DIR = Path(__file__).resolve().parent.parent
DEPLOY_DIR = CODE_DIR / "deploy"
BRINGUP = DEPLOY_DIR / "bringup.sh"
INSTALL = DEPLOY_DIR / "install_pi.sh"

# What bringup.sh --help must promise to check, one word per check.
HELP_TOPICS = ("power", "display", "audio", "gpio", "stt", "services", "demo")


def _require_script(path):
    if not path.is_file():
        pytest.fail(
            f"{path.name} does not exist yet in {DEPLOY_DIR} "
            "(assembly workstream has not delivered it)"
        )
    return path


def test_bringup_and_install_scripts_parse():
    """bash -n on both scripts. Skips gracefully when a script does
    not exist yet."""
    for path in (BRINGUP, INSTALL):
        if not path.is_file():
            pytest.skip(f"{path.name} does not exist yet; nothing to syntax-check")
        proc = subprocess.run(
            ["bash", "-n", str(path)], capture_output=True, text=True, timeout=30
        )
        assert proc.returncode == 0, f"{path.name} fails bash -n: {proc.stderr}"


def test_bringup_help_exits_zero_and_lists_checks():
    _require_script(BRINGUP)
    proc = subprocess.run(
        ["bash", str(BRINGUP), "--help"], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, f"bringup.sh --help exited {proc.returncode}: {proc.stderr}"
    text = (proc.stdout + proc.stderr).lower()
    missing = [topic for topic in HELP_TOPICS if topic not in text]
    assert not missing, (
        f"bringup.sh --help does not mention: {', '.join(missing)}"
    )


def test_bringup_fail_lines_have_fix_hints():
    _require_script(BRINGUP)
    lines = BRINGUP.read_text(encoding="utf-8").splitlines()
    fail_lines = [i for i, line in enumerate(lines) if "FAIL" in line]
    assert fail_lines, "bringup.sh has no FAIL lines at all; its checks are not implemented"
    without_hint = []
    for i in fail_lines:
        window = "\n".join(lines[i : i + 6])
        if "Fix:" not in window:
            without_hint.append((i + 1, lines[i].strip()))
    assert not without_hint, (
        "FAIL lines with no Fix: hint nearby (same line or next 5 lines): "
        + "; ".join(f"line {n}: {text}" for n, text in without_hint)
    )


def test_install_pi_has_lgpio_factory_and_safe_state_boot():
    _require_script(INSTALL)
    text = INSTALL.read_text(encoding="utf-8")
    missing = []
    if "GPIOZERO_PIN_FACTORY=lgpio" not in text:
        missing.append("GPIOZERO_PIN_FACTORY=lgpio")
    if "gpio_safe_state" not in text:
        missing.append("gpio_safe_state boot path")
    assert not missing, (
        f"install_pi.sh is missing: {', '.join(missing)}"
    )


def test_bringup_script_is_executable_bash():
    _require_script(BRINGUP)
    first = BRINGUP.read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("#!") and "bash" in first, (
        f"bringup.sh shebang is not bash: {first!r}"
    )


def test_bringup_review_guards():
    """Review fixes: OS version is detected and warned about, a
    missing DISPLAY is a clear SKIP (not a misleading xrandr FAIL),
    the SenseVoice comparison never claims PASS without a bench
    run, a typed-y demo confirmation says it is not a physical
    pin read, and a SKIPPED kill switch fails the parts step
    instead of passing bring-up with an unread kill switch."""
    text = _require_script(BRINGUP).read_text(encoding="utf-8")
    assert "VERSION_CODENAME" in text
    assert "no DISPLAY, WAYLAND_DISPLAY or XDG_SESSION_TYPE" in text
    assert "no bench run yet" in text
    assert "NOT by a physical pin read" in text
    assert "KILL_SW.*SKIPPED" in text
    assert "has_gpio_hw" in text
    assert "do not demo without a readable kill switch" in text
    assert "trap" in text and "Bring-up interrupted" in text


def test_install_pi_script_is_executable_bash():
    _require_script(INSTALL)
    first = INSTALL.read_text(encoding="utf-8").splitlines()[0]
    assert first.startswith("#!") and "bash" in first, (
        f"install_pi.sh shebang is not bash: {first!r}"
    )
