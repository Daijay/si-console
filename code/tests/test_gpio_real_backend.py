"""The real gpiozero backend on simulated pins. FakeGPIO tests the
policy; this file proves the same layer works against gpiozero."""

import gc
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

gpiozero = pytest.importorskip("gpiozero")
from gpiozero.pins.mock import MockFactory

from si_console import config, gpio_layer
from si_console.gpio_map import GREEN_BUTTON, KILL_SWITCH, LANG_TOGGLE
from si_console.state_store import StateStore


@pytest.fixture
def rig(tmp_path, monkeypatch):
    previous = gpiozero.Device.pin_factory
    factory = MockFactory()
    gpiozero.Device.pin_factory = factory
    monkeypatch.setattr(config, "LANG", "en")
    # The language-toggle tests cover optional hardware; enable it.
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", True)
    calls = {"green": 0, "kill": []}
    monkeypatch.setattr(
        gpio_layer.bridge,
        "on_kill",
        lambda active: calls["kill"].append(active) or {"status": "ok"},
    )
    layer = gpio_layer.GPIOLayer(
        gpio_layer.RealGPIO(),
        handlers={
            "green": lambda: calls.__setitem__("green", calls["green"] + 1),
            "red": lambda: None,
        },
        store=StateStore(tmp_path / "state.json"),
    )
    layer._build_leds()
    layer._bind_buttons()
    factory.pin(KILL_SWITCH).drive_low()  # NC switch closed to ground
    gc.collect()
    import time

    time.sleep(0.05)
    # No debounce delay on simulated edges.
    yield layer, factory, calls
    layer.stop()
    factory.reset()
    gpiozero.Device.pin_factory = previous


def test_green_press_reaches_handler_after_gc(rig):
    layer, factory, calls = rig
    pin = factory.pin(GREEN_BUTTON)
    pin.drive_high()
    pin.drive_low()
    assert calls["green"] == 1


def test_kill_polarity(rig):
    layer, factory, calls = rig
    assert layer.gpio.is_frozen() is False
    factory.pin(KILL_SWITCH).drive_high()  # latched, or a broken wire
    import time

    time.sleep(0.05)
    assert layer.gpio.is_frozen() is True


def test_kill_latched_at_boot_is_reported(rig):
    layer, factory, calls = rig
    import threading
    import time

    factory.pin(KILL_SWITCH).drive_high()
    time.sleep(0.05)
    thread = threading.Thread(target=layer._kill_loop, daemon=True)
    thread.start()
    time.sleep(0.25)
    layer._stop.set()
    thread.join(timeout=2)
    assert calls["kill"] == [True]


def test_language_follows_switch_position(rig):
    layer, factory, calls = rig
    import time

    pin = factory.pin(LANG_TOGGLE)
    assert config.LANG == "en"
    pin.drive_low()
    time.sleep(0.1)
    assert config.LANG == "zh"
    pin.drive_high()
    time.sleep(0.1)
    assert config.LANG == "en"


def test_no_kill_button_counts_as_frozen():
    assert gpio_layer.RealGPIO().is_frozen() is True
