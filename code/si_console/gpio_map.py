# GPIO pin map. Matches docs/GPIO_PIN_MAP.md. This file is the single
# source of truth for pins in code. gpio_test.py and the bridge GPIO
# layer import from here.
# Do not copy pin numbers into other files. Import them.
# BCM numbers in code, physical pin numbers in comments.
# Buttons are inputs, GPIO to ground, internal pull up, active low.
# Grounds: kill switch, push to talk and EN/ZH toggle go to the common
# GND bus on the perfboard, fed from Pi GND pins 6, 9 and 14. Green
# button ground is pin 14, red button ground is pin 20.
# LEDs are outputs to MOSFET gates, not direct to LEDs. Each
# IRLZ44N is a logic-level N-channel MOSFET, one per LED: gate to
# the GPIO pin, source to GND, drain to the LED cathode. The MOSFET
# switches the low side only. It never drives HIGH. The status LED
# path is 5V, then resistor, then LED anode, then LED cathode to the
# MOSFET drain, then MOSFET source to GND. Button LEDs run
# from 5V through their built-in resistors, no extra resistor. GPIO
# HIGH turns the LED on. GPIO LOW turns it off.
# The old build used a ULN2003AN Darlington array in the same place:
# same GPIO pins, same HIGH-on polarity, different driver chip. The
# ULN2003 is gone from the trimmed build (BOM_MINIMAL.csv); do not
# wire one. The channel numbers below are MOSFET channels, not
# ULN2003 channels.
# GPIO26 is free, not wired.
"""GPIO pin map. Single source of truth for pins."""

from __future__ import annotations

# --- Buttons, inputs, active low ---------------------------------------
GREEN_BUTTON = 17   # physical pin 11, approve
RED_BUTTON = 27     # physical pin 13, reject
KILL_SWITCH = 22    # physical pin 15, NC, LOW normal, HIGH frozen
PTT_BUTTON = 23     # physical pin 16, push to talk
LANG_TOGGLE = 24    # physical pin 18, EN / ZH toggle

# --- Status LEDs, outputs to MOSFET gates -------------------------------
# All 6 LEDs run through one IRLZ44N MOSFET each.
LED_COORD = 5       # physical pin 29, green, 150 ohm, MOSFET Ch1
LED_AGENT1 = 6      # physical pin 31, white, 100 ohm, MOSFET Ch2
LED_AGENT2 = 13     # physical pin 33, blue, 100 ohm, MOSFET Ch3
LED_GUARD = 19      # physical pin 35, yellow, 220 ohm, MOSFET Ch4

# --- Button LEDs, also through MOSFETs, from 5V, not from GPIO ---------
LED_GREEN_BUTTON = 20  # physical pin 38, MOSFET Ch5
LED_RED_BUTTON = 21    # physical pin 40, MOSFET Ch6

# --- Free pin ------------------------------------------------------------
# GPIO26, physical pin 37, is FREE. Do not wire it.
GPIO26_FREE = 26

# --- MOSFET channel map --------------------------------------------------
# Channel: (GPIO pin, LED name). One IRLZ44N per LED: gate to the
# GPIO pin, source to GND, drain to the LED cathode. This is the
# source of truth for the trimmed perfboard build.
MOSFET_CHANNELS = {
    1: (LED_COORD, "COORD"),
    2: (LED_AGENT1, "AGENT 1"),
    3: (LED_AGENT2, "AGENT 2"),
    4: (LED_GUARD, "GUARD"),
    5: (LED_GREEN_BUTTON, "green button"),
    6: (LED_RED_BUTTON, "red button"),
}

# --- ULN2003 channel map, for the HAT PCB only ---------------------------
# Channel: (ULN2003 input pin, ULN2003 output pin, GPIO pin, LED name).
# This describes the U1 footprint on pcb/si_console_hat.kicad_pcb, and
# pcb/check_nets.py validates the board against it. It is NOT the
# trimmed build: the booth build drives the same LEDs through the
# MOSFET_CHANNELS above. The GPIO pin per channel must match in both
# maps; test_gpio_map.py checks that. Do not delete this map without
# also updating pcb/check_nets.py and pcb/README.md.
ULN2003_CHANNELS = {
    1: (1, 16, LED_COORD, "COORD"),
    2: (2, 15, LED_AGENT1, "AGENT 1"),
    3: (3, 14, LED_AGENT2, "AGENT 2"),
    4: (4, 13, LED_GUARD, "GUARD"),
    5: (5, 12, LED_GREEN_BUTTON, "green button"),
    6: (6, 11, LED_RED_BUTTON, "red button"),
}

# --- LED names and pins, for the test script and the screens -------------
STATUS_LEDS = {
    "COORD": LED_COORD,
    "AGENT 1": LED_AGENT1,
    "AGENT 2": LED_AGENT2,
    "GUARD": LED_GUARD,
}
BUTTON_LEDS = {
    "green button": LED_GREEN_BUTTON,
    "red button": LED_RED_BUTTON,
}

# --- Status LED resistors, ohms, see docs/GPIO_PIN_MAP.md ---------------
# I equals (5V minus Vf minus the MOSFET drop) divided by R. The
# MOSFET drop is Rds(on) times I, negligible at these currents, so
# I is about (5V minus Vf) divided by R: green 18.7 mA, white and
# blue 18.0 mA, yellow 13.2 mA, all inside the 5 to 20 mA pass band.
# (The old ULN2003 build subtracted a Vce_sat of about 0.8V and read
# lower; the resistor values did not change.) Every Vf is ASSUMED:
# measure it with a multimeter on the bench. The two button LEDs use
# their built-in resistors and get no extra resistor.
LED_RESISTORS_OHM = {
    "COORD": 150,
    "AGENT 1": 100,
    "AGENT 2": 100,
    "GUARD": 220,
}

# --- Timing ---------------------------------------------------------------
# Debounce: gpiozero Button with bounce_time 0.05 s for green, red,
# and push to talk. Kill switch bounce_time 0.02 s. Kill poll every
# 100 ms. Use gpiozero, not RPi.GPIO. RPi.GPIO does not work on Pi 5.
DEBOUNCE_SECONDS = 0.05
KILL_DEBOUNCE_SECONDS = 0.02
KILL_POLL_SECONDS = 0.1
