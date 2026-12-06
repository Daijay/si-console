"""Tests for the assembly-day bring-up scripts.

Covers deploy/bringup.sh, deploy/install_pi.sh and
deploy/bringup_gpio.py. Nothing here touches real hardware: the GPIO
helper runs with --fake (FakeGPIO, simulated presses), and the shell
script runs with every step skipped, which must exit 0 in this VM
because no Pi hardware is present and SKIP is never a FAIL.
"""

import importlib.util
import subprocess
import sys
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
DEPLOY_DIR = CODE_DIR / "deploy"
BRINGUP_SH = DEPLOY_DIR / "bringup.sh"
INSTALL_SH = DEPLOY_DIR / "install_pi.sh"
BRINGUP_GPIO = DEPLOY_DIR / "bringup_gpio.py"
SYSTEMD_DIR = CODE_DIR / "systemd"

ENV = {"PATH": "/usr/bin:/bin:/usr/local/bin", "PYTHONPATH": str(CODE_DIR)}


def _load_gpio_helper():
    spec = importlib.util.spec_from_file_location("bringup_gpio", BRINGUP_GPIO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_gpio(*args, stdin_text=""):
    return subprocess.run(
        [sys.executable, str(BRINGUP_GPIO), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        timeout=60,
        env={**ENV, "PYTHONPATH": str(CODE_DIR)},
    )


def test_bash_syntax_bringup():
    result = subprocess.run(["bash", "-n", str(BRINGUP_SH)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_bash_syntax_install():
    result = subprocess.run(["bash", "-n", str(INSTALL_SH)],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_bringup_help_lists_steps():
    result = subprocess.run(["bash", str(BRINGUP_SH), "--help"],
                            capture_output=True, text=True)
    assert result.returncode == 0
    for step in ("power", "display", "audio", "gpio", "stt", "services", "demo"):
        assert step in result.stdout.lower(), step


def test_bringup_all_skipped_exits_zero():
    """No Pi hardware in this VM: every step SKIP, exit 0, no FAIL."""
    result = subprocess.run(
        ["bash", str(BRINGUP_SH),
         "--skip-gpio", "--skip-stt", "--skip-services", "--skip-demo"],
        capture_output=True, text=True, timeout=120,
        env={**ENV, "HOME": "/tmp", "XDG_SESSION_TYPE": "tty"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "FAIL" not in result.stdout


def test_bringup_gpio_help():
    result = _run_gpio("--help")
    assert result.returncode == 0
    assert "--leds" in result.stdout and "--kill" in result.stdout


def test_bringup_gpio_fake_leds_all_yes():
    result = _run_gpio("--fake", "--leds", stdin_text="y\n" * 6)
    assert result.returncode == 0, result.stdout + result.stderr
    for name in ("COORD", "AGENT 1", "AGENT 2", "GUARD",
                 "green button", "red button"):
        assert name in result.stdout, name


def test_bringup_gpio_fake_leds_one_no_fails():
    result = _run_gpio("--fake", "--leds", stdin_text="y\ny\nn\ny\ny\ny\n")
    assert result.returncode == 1
    assert "FAIL LED AGENT 2" in result.stdout


def test_bringup_gpio_fake_buttons():
    result = _run_gpio("--fake", "--buttons")
    assert result.returncode == 0, result.stdout + result.stderr
    for pin in ("17", "27", "23", "24"):
        assert pin in result.stdout, pin


def test_bringup_gpio_skips_unwired_ptt_and_language(monkeypatch):
    """Review fix: PTT and the language toggle are optional hardware.
    When they are not enabled, --buttons must SKIP them, not wait
    60 s each for a press on a button that was never wired."""
    from si_console import config
    from si_console.gpio_layer import FakeGPIO

    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    helper = _load_gpio_helper()
    seen: list[str] = []
    assert helper.run_buttons(
        FakeGPIO(), timeout=0.5, simulate=True, print_fn=seen.append
    ) is True
    text = "\n".join(seen)
    assert "SKIP button PTT" in text
    assert "SKIP button language" in text
    assert "PASS button green" in text
    assert "PASS button red" in text


def test_bringup_gpio_fake_kill():
    result = _run_gpio("--fake", "--kill")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "is_frozen=True" in result.stdout
    assert "is_frozen=False" in result.stdout


def test_bringup_gpio_fake_wait_green():
    result = _run_gpio("--fake", "--wait-green")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "operator-confirmed" in result.stdout


def test_parse_yes_no():
    helper = _load_gpio_helper()
    assert helper.parse_yes_no("y") is True
    assert helper.parse_yes_no("YES") is True
    assert helper.parse_yes_no("n") is False
    assert helper.parse_yes_no("No") is False
    assert helper.parse_yes_no("maybe") is None
    assert helper.parse_yes_no("") is None


def test_is_frozen_from_pressed_nc_logic():
    """NC kill: pressed (LOW) is normal, released (HIGH) is frozen."""
    helper = _load_gpio_helper()
    assert helper.is_frozen_from_pressed(True) is False
    assert helper.is_frozen_from_pressed(False) is True


def test_led_names_cover_all_six():
    helper = _load_gpio_helper()
    assert helper.led_names() == ["COORD", "AGENT 1", "AGENT 2", "GUARD",
                                  "green button", "red button"]
    pins = helper.led_pins()
    assert len(pins) == 6
    assert pins["COORD"] == 5 and pins["red button"] == 21


def test_describe_kill_states():
    helper = _load_gpio_helper()
    assert "FROZEN" in helper.describe_kill(False, True)
    assert "normal" in helper.describe_kill(True, False)


def test_systemd_units_set_lgpio_factory():
    for unit in ("bridge", "coordinator", "coordinator-b", "coordinator-c",
                 "kiosk-mini", "kiosk-monitor"):
        text = (SYSTEMD_DIR / f"{unit}.service").read_text(encoding="utf-8")
        assert "Environment=GPIOZERO_PIN_FACTORY=lgpio" in text, unit


def test_gpio_safe_state_unit_exists():
    text = (SYSTEMD_DIR / "si-gpio-safe-state.service").read_text(encoding="utf-8")
    assert "WantedBy=multi-user.target" in text
    assert "gpio_safe_state.py" in text
    assert "Type=oneshot" in text
    assert "Environment=GPIOZERO_PIN_FACTORY=lgpio" in text


def test_install_pi_has_stt_flag_and_safe_state():
    text = INSTALL_SH.read_text(encoding="utf-8")
    assert "--stt" in text
    assert "faster-whisper" in text
    assert "si-gpio-safe-state" in text
    assert "requirements.txt" in text
    # faster-whisper stays out of requirements.txt as a dependency
    # (it is only named in a comment saying it is NOT listed).
    req_lines = [
        line.split("#")[0].strip()
        for line in (CODE_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
    ]
    assert not any(line.startswith("faster-whisper") for line in req_lines)
