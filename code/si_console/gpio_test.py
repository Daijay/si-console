# GPIO test script. Run this on the Pi before connecting the bridge
# program. It tests buttons, LEDs through the six IRLZ44N MOSFETs,
# the kill switch, and the language toggle, one at a time, with plain
# output.
# Usage on the Pi: python3 -m si_console.gpio_test
# Run it on a breadboard first. Solder later. Do not run it on a
# laptop. It needs real GPIO. It needs gpiozero, which does not work
# on a laptop. On a laptop it will fail at import, and that is fine.
# GPIO map imported from si_console/gpio_map.py. That file is the
# single source of truth for pins. Do not copy pin numbers here. The
# status LED names are COORD, AGENT 1, AGENT 2, GUARD. COORD is
# GPIO5, AGENT 1 is GPIO6, AGENT 2 is GPIO13, GUARD is GPIO19.
# All 6 LEDs run through one IRLZ44N MOSFET each (trimmed build;
# the old ULN2003 array is gone, see BOM_MINIMAL.csv). GPIO26 is free.
# Buttons are inputs, GPIO to ground, internal pull up, active low.
# Green approve GPIO17, physical pin 11. Red reject GPIO27, pin 13.
# Kill freeze GPIO22, physical pin 15, wired normally closed.
# Push to talk GPIO23, physical pin 16. Only wired when
# SI_PTT_ENABLED=1; the trimmed build has no PTT button, so the
# button test skips it unless it is enabled.
# Language toggle GPIO24, physical pin 18. Only wired when
# SI_LANG_TOGGLE_ENABLED=1; the trimmed build has no toggle, so the
# button test skips it unless it is enabled.
# LEDs are outputs to MOSFET gates, not direct to LEDs. Each
# IRLZ44N is a logic-level N-channel MOSFET, one per LED: gate to
# the GPIO pin, source to GND, drain to the LED cathode. The MOSFET
# switches the low side and never drives HIGH. The LED path is 5V,
# then resistor, then LED anode, then LED cathode to the MOSFET
# drain, then MOSFET source to GND.
# GPIO HIGH turns the LED on. GPIO LOW turns it off.
# MOSFET channel map (one MOSFET per LED, gate = GPIO pin):
#   Ch1 GPIO5 to COORD LED, green, 150 ohm
#   Ch2 GPIO6 to AGENT 1 LED, white, 100 ohm
#   Ch3 GPIO13 to AGENT 2 LED, blue, 100 ohm
#   Ch4 GPIO19 to GUARD LED, yellow, 220 ohm
#   Ch5 GPIO20 to green button LED
#   Ch6 GPIO21 to red button LED
# Resistor math: see docs/GPIO_PIN_MAP.md. Every Vf is ASSUMED.
# Measure the current with a multimeter on the bench. Do not guess.
# Button LEDs run from 5V through their built-in resistors. Do not add
# another resistor.
# A MOSFET gate draws almost no current, so a 3.3V GPIO pin drives it
# directly. Bench test every channel before soldering. If a channel
# is dim or warm, stop and check the wiring: gate to GPIO, source to
# GND, drain to the LED cathode, never drain to 5V.
# Kill switch logic: not pressed, NC closed, GPIO22 reads LOW,
# normal. Pressed and latched, NC open, GPIO22 reads HIGH, frozen.
# A broken wire also reads HIGH, frozen. That is fail safe. Test
# with a multimeter before trusting code. Poll every 100 ms. Do not
# rely on an edge event only.
# Debounce: gpiozero Button with bounce_time 0.05 s for green, red,
# and push to talk. Kill switch bounce_time 0.02 s. Test with 100
# button presses, no double execution. Use gpiozero, not RPi.GPIO.
# RPi.GPIO does not work on Pi 5.
"""GPIO test script. Buttons, LEDs via IRLZ44N MOSFETs, kill, toggle."""

from __future__ import annotations

import time

from si_console import config

# GPIO map, Rev R2. Imported, not copied. gpio_map.py is the truth.
from si_console.gpio_map import (
    BUTTON_LEDS,
    GREEN_BUTTON,
    DEBOUNCE_SECONDS,
    KILL_DEBOUNCE_SECONDS,
    KILL_POLL_SECONDS,
    KILL_SWITCH,
    LANG_TOGGLE,
    PTT_BUTTON,
    RED_BUTTON,
    STATUS_LEDS,
)


def test_leds() -> None:
    """Turn on each LED for 1 second, in order. Watch each one.
    If a LED stays dark, check the resistor, the LED direction, the
    MOSFET gate, drain and source wiring, and the 5V rail, in that
    order. If a LED is dim, check the resistor value and that the
    MOSFET source is on GND and the drain is on the LED cathode.
    If a MOSFET is warm, stop: a warm MOSFET means it is wired
    wrong or shorted, never leave it powered."""
    from gpiozero import LED

    print("LED test. Each LED should light for 1 second.")
    for name, pin in {**STATUS_LEDS, **BUTTON_LEDS}.items():
        print(f"  {name} GPIO{pin} on")
        led = LED(pin)
        led.on()
        time.sleep(1)
        led.off()
        led.close()
    print("LED test done. All LEDs off.")


def test_buttons() -> None:
    """Press each wired button once when asked. Prints what it saw.
    Green and red are active low. Kill is LOW normal, HIGH frozen.
    The toggle is read on change. The PTT button and the language
    toggle exist only in the full build: when SI_PTT_ENABLED or
    SI_LANG_TOGGLE_ENABLED is off (the trimmed build), they are not
    created and not asked for, so the test cannot block waiting for
    a button that is not wired. Press Ctrl+C to stop."""
    from gpiozero import Button

    print("Button test. Press each button when asked. Ctrl+C to stop.")
    green = Button(GREEN_BUTTON, bounce_time=DEBOUNCE_SECONDS)
    red = Button(RED_BUTTON, bounce_time=DEBOUNCE_SECONDS)
    kill = Button(KILL_SWITCH, bounce_time=KILL_DEBOUNCE_SECONDS)
    ptt = Button(PTT_BUTTON, bounce_time=DEBOUNCE_SECONDS) if config.PTT_ENABLED else None
    lang = Button(LANG_TOGGLE, bounce_time=DEBOUNCE_SECONDS) if config.LANG_TOGGLE_ENABLED else None
    try:
        input("Hold green and press Enter: ")
        print(f"  green pressed: {green.is_pressed} (expect True)")
        input("Hold red and press Enter: ")
        print(f"  red pressed: {red.is_pressed} (expect True)")
        if ptt is not None:
            input("Hold push to talk and press Enter: ")
            print(f"  push to talk held: {ptt.is_pressed} (expect True)")
        else:
            print("  push to talk: not wired in this build, skipped")
        print(f"  kill frozen (HIGH): {not kill.is_pressed} (expect False when normal)")
        if lang is not None:
            print(f"  toggle state: {lang.is_pressed} (EN or ZH, label the switch)")
        else:
            print("  language toggle: not wired in this build, skipped")
    finally:
        green.close()
        red.close()
        kill.close()
        if ptt is not None:
            ptt.close()
        if lang is not None:
            lang.close()
    print("Button test done.")


def test_kill_loop(seconds: int = 10) -> None:
    """Poll the kill switch every 100 ms for N seconds. Print the
    state each time it changes. Press and release the kill switch
    during the test. A missed edge must not miss a kill, so polling
    is the rule, not edge events only."""
    from gpiozero import Button

    print(f"Kill poll test for {seconds} seconds. Press and release kill.")
    kill = Button(KILL_SWITCH, bounce_time=KILL_DEBOUNCE_SECONDS)
    last = not kill.is_pressed
    print(f"  start frozen: {last} (expect False)")
    end = time.time() + seconds
    while time.time() < end:
        now = not kill.is_pressed
        if now != last:
            print(f"  kill changed to frozen: {now}")
            last = now
        time.sleep(KILL_POLL_SECONDS)
    kill.close()
    print("Kill poll test done.")


def test_100_presses(timeout_seconds: float = 120) -> None:
    """Press green 100 times. Counts presses. No double execution
    means the count is 100, not more. If one press counts twice,
    raise bounce_time from 0.05 s to 0.1 s and test again. The test
    stops at the timeout (default 120 s) instead of waiting forever,
    so a dead button or a missed press ends the run with the count
    so far instead of hanging the bench session."""
    from gpiozero import Button

    print(f"100 press test. Press green 100 times, or wait {timeout_seconds:.0f} s for the timeout.")
    green = Button(GREEN_BUTTON, bounce_time=DEBOUNCE_SECONDS)
    count = [0]

    def on_press() -> None:
        count[0] += 1
        if count[0] % 10 == 0:
            print(f"  count {count[0]}")

    green.when_pressed = on_press
    deadline = time.monotonic() + timeout_seconds
    try:
        while count[0] < 100 and time.monotonic() < deadline:
            time.sleep(KILL_POLL_SECONDS)
    except KeyboardInterrupt:
        pass
    finally:
        green.close()
    if count[0] < 100:
        print(f"100 press test stopped early. Count: {count[0]} (expect 100).")
    else:
        print(f"100 press test done. Count: {count[0]} (expect 100).")


def main() -> None:
    """Run all tests in order: LEDs, buttons, kill poll."""
    import sys

    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("all", "leds"):
        test_leds()
    if which in ("all", "buttons"):
        test_buttons()
    if which in ("all", "kill"):
        test_kill_loop()
    if which == "presses":
        test_100_presses()
    print("GPIO test done.")


if __name__ == "__main__":
    main()
