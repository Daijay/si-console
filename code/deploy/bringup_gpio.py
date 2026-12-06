#!/usr/bin/env python3
"""Assembly-day GPIO bring-up helper for SI Console.

Lights each LED in turn and waits for each button press, so the
operator can confirm the wiring on the bench before the demo. Pins
come from si_console.gpio_map, the single source of truth; this file
never hard-codes a pin number.

Kill switch is NC: LOW normal, HIGH frozen. Frozen is read with
is_frozen(), never with is_pressed() alone: is_pressed is True while
the switch is closed (normal) and False while latched (frozen).

Usage, from the repo's code/ folder:
  python3 deploy/bringup_gpio.py --leds [--fake]
  python3 deploy/bringup_gpio.py --buttons [--fake]
  python3 deploy/bringup_gpio.py --kill [--fake]
  python3 deploy/bringup_gpio.py --wait-green [--fake]
Modes can be combined; each runs in order. --fake uses FakeGPIO
from si_console.gpio_layer (no Pi, no gpiozero) and simulates the
presses, so the modes can be exercised in tests. Exit 0 when every
check is confirmed, 1 on any no, fail or timeout.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# gpiozero must use the lgpio pin factory on Pi 5. Set in-process
# before anything imports gpiozero (the real backend imports it
# lazily, so this takes effect).
os.environ["GPIOZERO_PIN_FACTORY"] = "lgpio"

from si_console import config as _config  # noqa: E402
from si_console.gpio_map import (  # noqa: E402
    BUTTON_LEDS,
    DEBOUNCE_SECONDS,
    GREEN_BUTTON,
    KILL_DEBOUNCE_SECONDS,
    KILL_SWITCH,
    LANG_TOGGLE,
    PTT_BUTTON,
    RED_BUTTON,
    STATUS_LEDS,
)

# Buttons checked by --buttons, in the order the operator presses
# them: (label, pin, enabled). Green and red are always wired.
# PTT and the language toggle are optional hardware: they are only
# wired when SI_PTT_ENABLED=1 / SI_LANG_TOGGLE_ENABLED=1, and the
# trimmed build leaves both off. Waiting 60 s for a press on a
# button that is not wired is a hang, not a test, so an unwired
# button is skipped, never waited on.
BUTTON_CHECKS = [
    ("green", GREEN_BUTTON, True),
    ("red", RED_BUTTON, True),
    ("PTT", PTT_BUTTON, None),
    ("language", LANG_TOGGLE, None),
]


def _button_enabled(label: str) -> bool:
    """True when this button is wired and enabled in .env."""
    if label == "PTT":
        return bool(_config.PTT_ENABLED)
    if label == "language":
        return bool(_config.LANG_TOGGLE_ENABLED)
    return True


def led_names() -> list[str]:
    """LED names in check order: status LEDs, then button LEDs."""
    return [*STATUS_LEDS, *BUTTON_LEDS]


def led_pins() -> dict[str, int]:
    """LED name to pin, from gpio_map."""
    return {**STATUS_LEDS, **BUTTON_LEDS}


def parse_yes_no(answer: str) -> bool | None:
    """True for yes, False for no, None for anything else."""
    clean = (answer or "").strip().lower()
    if clean in ("y", "yes"):
        return True
    if clean in ("n", "no"):
        return False
    return None


def is_frozen_from_pressed(is_pressed: bool) -> bool:
    """NC kill: pressed (LOW) is normal, released (HIGH) is frozen."""
    return not is_pressed


def describe_kill(is_pressed: bool, is_frozen: bool) -> str:
    """One line stating the kill state, for the operator log."""
    state = "FROZEN (latched)" if is_frozen else "normal (armed)"
    return f"kill: is_pressed={is_pressed} is_frozen={is_frozen} -> {state}"


def wait_for_press(button, timeout: float = 60.0, poll: float = 0.1) -> bool:
    """True when button.is_pressed turns True within timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if button.is_pressed:
            return True
        time.sleep(poll)
    return False


def wait_for_frozen(backend, wanted: bool, timeout: float = 60.0) -> bool:
    """True when backend.is_frozen() reaches `wanted` in time."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if backend.is_frozen() == wanted:
            return True
        time.sleep(0.1)
    return False


def run_leds(backend, input_fn=input, print_fn=print) -> bool:
    """Light each LED in turn; the operator confirms each one."""
    ok = True
    for name in led_names():
        led = backend.make_led(led_pins()[name])
        try:
            led.on()
            answer = parse_yes_no(input_fn(f"Is {name} lit? [y/n] "))
            if answer is True:
                print_fn(f"PASS LED {name}: confirmed lit")
            elif answer is False:
                print_fn(f"FAIL LED {name}: operator said not lit")
                ok = False
            else:
                print_fn(f"FAIL LED {name}: answer was not y or n")
                ok = False
        finally:
            led.off()
            led.close()
    return ok


def run_buttons(backend, timeout: float = 60.0, simulate: bool = False,
                print_fn=print) -> bool:
    """Wait for each button press in turn; print pin and result.
    Buttons that are not wired and enabled are skipped, not waited
    on: a 60 s timeout per missing button would stall the bring-up
    and then FAIL for hardware that was never installed."""
    ok = True
    for label, pin, _enabled in BUTTON_CHECKS:
        if not _button_enabled(label):
            print_fn(f"SKIP button {label}: pin {pin} not wired/enabled")
            continue
        button = backend.make_button(pin, DEBOUNCE_SECONDS)
        try:
            if simulate:
                # Fake run: press the pin a moment after the wait
                # starts, so the mode passes with no hardware.
                threading.Timer(0.2, lambda p=pin: backend.press(p)).start()
            print_fn(f"Press the {label} button (pin {pin})...")
            if wait_for_press(button, timeout):
                print_fn(f"PASS button {label}: pin {pin} pressed")
            else:
                print_fn(f"FAIL button {label}: pin {pin} no press in {timeout:g}s")
                ok = False
        finally:
            button.close()
    return ok


def run_kill(backend, timeout: float = 60.0, simulate: bool = False,
             input_fn=input, print_fn=print) -> bool:
    """Check the NC kill switch with is_frozen(), never is_pressed
    alone. PASS only when frozen reads True latched and False normal."""
    button = backend.make_button(KILL_SWITCH, KILL_DEBOUNCE_SECONDS)
    try:
        backend.watch_kill(button)
        pressed = bool(button.is_pressed)
        frozen = bool(backend.is_frozen())
        print_fn(describe_kill(pressed, frozen))
        if frozen:
            print_fn("FAIL kill: frozen while normal, check the wiring")
            return False
        print_fn("PASS kill normal: is_frozen=False while armed")
        if simulate:
            threading.Timer(0.2, lambda: backend.release(KILL_SWITCH)).start()
        else:
            input_fn("Latch the kill switch now, then press Enter... ")
        if not wait_for_frozen(backend, True, timeout):
            print_fn("FAIL kill: is_frozen never went True when latched")
            return False
        print_fn(describe_kill(bool(button.is_pressed), True))
        print_fn("PASS kill latched: is_frozen=True")
        if simulate:
            threading.Timer(0.2, lambda: backend.press(KILL_SWITCH)).start()
        else:
            input_fn("Unlatch the kill switch now, then press Enter... ")
        if not wait_for_frozen(backend, False, timeout):
            print_fn("FAIL kill: is_frozen never went False after unlatch")
            return False
        print_fn(describe_kill(bool(button.is_pressed), False))
        print_fn("PASS kill unlatched: is_frozen=False")
        return True
    finally:
        button.close()


def run_wait_green(backend, timeout: float = 120.0, simulate: bool = False,
                   print_fn=print) -> bool:
    """Wait for one green press (demo approval confirmation)."""
    button = backend.make_button(GREEN_BUTTON, DEBOUNCE_SECONDS)
    try:
        if simulate:
            threading.Timer(0.2, lambda: backend.press(GREEN_BUTTON)).start()
        print_fn(f"Press the GREEN button (pin {GREEN_BUTTON})...")
        if wait_for_press(button, timeout):
            print_fn(f"PASS green: pin {GREEN_BUTTON} pressed (operator-confirmed)")
            return True
        print_fn(f"FAIL green: pin {GREEN_BUTTON} no press in {timeout:g}s")
        return False
    finally:
        button.close()


def build_backend(fake: bool):
    """FakeGPIO for --fake, RealGPIO (gpiozero + lgpio) otherwise."""
    from si_console.gpio_layer import FakeGPIO, RealGPIO

    return FakeGPIO() if fake else RealGPIO()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="SI Console GPIO bring-up: LEDs, buttons, kill switch."
    )
    parser.add_argument("--leds", action="store_true", help="light each LED, confirm each")
    parser.add_argument("--buttons", action="store_true", help="wait for green, red, PTT, language presses")
    parser.add_argument("--kill", action="store_true", help="check the NC kill switch with is_frozen()")
    parser.add_argument("--wait-green", action="store_true", help="wait for one green press")
    parser.add_argument("--fake", action="store_true", help="use FakeGPIO, simulate presses (tests)")
    parser.add_argument("--timeout", type=float, default=60.0, help="seconds to wait per press (default 60)")
    args = parser.parse_args(argv)
    if not (args.leds or args.buttons or args.kill or args.wait_green):
        parser.print_usage(sys.stderr)
        print("error: pick at least one mode: --leds, --buttons, --kill, --wait-green",
              file=sys.stderr)
        return 2
    try:
        backend = build_backend(args.fake)
    except Exception as exc:  # noqa: BLE001 - no backend means no GPIO check
        print(f"FAIL gpio: could not open the GPIO backend: {exc}")
        return 1
    ok = True
    if args.leds:
        ok = run_leds(backend) and ok
    if args.buttons:
        ok = run_buttons(backend, args.timeout, simulate=args.fake) and ok
    if args.kill:
        ok = run_kill(backend, args.timeout, simulate=args.fake) and ok
    if args.wait_green:
        ok = run_wait_green(backend, 120.0, simulate=args.fake) and ok
    print("GPIO bring-up: PASS" if ok else "GPIO bring-up: FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
