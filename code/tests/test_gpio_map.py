# These tests check the GPIO pin map in gpio_map.py. No test
# touches real GPIO. No test needs a Pi. The map is the single
# source of truth. gpio_test.py imports it, it does not copy it.
# Run with: cd scratch && python3 -m pytest tests/test_gpio_map.py -v
"""GPIO map tests. Pins, channels, and resistors."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from si_console import gpio_map, gpio_test


def test_status_led_pins():
    # COORD GPIO5, AGENT 1 GPIO6, AGENT 2 GPIO13, GUARD GPIO19.
    assert gpio_map.STATUS_LEDS == {
        "COORD": 5,
        "AGENT 1": 6,
        "AGENT 2": 13,
        "GUARD": 19,
    }
    assert gpio_map.LED_COORD == 5
    assert gpio_map.LED_AGENT1 == 6
    assert gpio_map.LED_AGENT2 == 13
    assert gpio_map.LED_GUARD == 19


def test_button_pins():
    assert gpio_map.GREEN_BUTTON == 17
    assert gpio_map.RED_BUTTON == 27
    assert gpio_map.KILL_SWITCH == 22
    assert gpio_map.PTT_BUTTON == 23
    assert gpio_map.LANG_TOGGLE == 24


def test_button_led_pins():
    assert gpio_map.BUTTON_LEDS == {
        "green button": 20,
        "red button": 21,
    }
    assert gpio_map.LED_GREEN_BUTTON == 20
    assert gpio_map.LED_RED_BUTTON == 21


def test_gpio26_is_free_and_unused():
    assert gpio_map.GPIO26_FREE == 26
    used = set(gpio_map.STATUS_LEDS.values())
    used |= set(gpio_map.BUTTON_LEDS.values())
    used |= {
        gpio_map.GREEN_BUTTON,
        gpio_map.RED_BUTTON,
        gpio_map.KILL_SWITCH,
        gpio_map.PTT_BUTTON,
        gpio_map.LANG_TOGGLE,
    }
    assert 26 not in used


def test_no_pin_is_used_twice():
    pins = list(gpio_map.STATUS_LEDS.values())
    pins += list(gpio_map.BUTTON_LEDS.values())
    pins += [
        gpio_map.GREEN_BUTTON,
        gpio_map.RED_BUTTON,
        gpio_map.KILL_SWITCH,
        gpio_map.PTT_BUTTON,
        gpio_map.LANG_TOGGLE,
    ]
    assert len(pins) == len(set(pins))


def test_mosfet_channel_map():
    # Six MOSFET channels used, one per LED. Each channel maps one
    # GPIO pin to one LED name. The trimmed build drives the LEDs
    # through MOSFETs instead of the ULN2003.
    assert len(gpio_map.MOSFET_CHANNELS) == 6
    assert gpio_map.MOSFET_CHANNELS[1] == (5, "COORD")
    assert gpio_map.MOSFET_CHANNELS[2] == (6, "AGENT 1")
    assert gpio_map.MOSFET_CHANNELS[3] == (13, "AGENT 2")
    assert gpio_map.MOSFET_CHANNELS[4] == (19, "GUARD")
    assert gpio_map.MOSFET_CHANNELS[5] == (20, "green button")
    assert gpio_map.MOSFET_CHANNELS[6] == (21, "red button")


def test_uln2003_map_matches_mosfet_map():
    # The ULN2003 map is not gone: pcb/check_nets.py validates the
    # HAT PCB against it, and the HAT is still the ULN2003 board.
    # The two maps must agree on the GPIO pin and LED name per
    # channel, or the board and the bench build disagree on wiring.
    assert len(gpio_map.ULN2003_CHANNELS) == 6
    for channel, (gpio, name) in gpio_map.MOSFET_CHANNELS.items():
        in_pin, out_pin, uln_gpio, uln_name = gpio_map.ULN2003_CHANNELS[channel]
        assert uln_gpio == gpio
        assert uln_name == name
        assert in_pin == channel
        assert out_pin == 17 - channel


def test_led_resistors():
    # COORD green 150, AGENT 1 white 100, AGENT 2 blue 100, GUARD
    # yellow 220. Button LEDs have built-in resistors, so none here.
    assert gpio_map.LED_RESISTORS_OHM == {
        "COORD": 150,
        "AGENT 1": 100,
        "AGENT 2": 100,
        "GUARD": 220,
    }


def test_gpio_test_imports_the_same_map():
    # gpio_test.py must import the map, not keep its own copy. If
    # the map changes in gpio_map.py, the test script follows.
    assert gpio_test.STATUS_LEDS is gpio_map.STATUS_LEDS
    assert gpio_test.BUTTON_LEDS is gpio_map.BUTTON_LEDS
    assert gpio_test.GREEN_BUTTON == gpio_map.GREEN_BUTTON
    assert gpio_test.KILL_SWITCH == gpio_map.KILL_SWITCH
    assert gpio_test.LANG_TOGGLE == gpio_map.LANG_TOGGLE
