# GPIO layer tests. No Pi, no gpiozero: a FakeGPIO records pins and
# button callbacks. These are the rules that matter: one press = one
# call, kill overrides LEDs, and the green button LED follows
# approval_pending. The electrical checks still need gpio_test on the
# bench; this file proves the logic around them.
"""GPIO layer tests with an in-memory pin backend."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, gpio_layer
from si_console.gpio_map import (
    BUTTON_LEDS,
    GREEN_BUTTON,
    KILL_SWITCH,
    RED_BUTTON,
    STATUS_LEDS,
)
from si_console.state_store import StateStore


@pytest.fixture
def layer(tmp_path, monkeypatch):
    # These tests cover the optional PTT and toggle hardware too, so
    # enable both explicitly. The trimmed booth build leaves them off.
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", True)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    calls = {"green": 0, "red": 0, "kill": []}

    def green():
        calls["green"] += 1

    def red():
        calls["red"] += 1

    monkeypatch.setattr(
        gpio_layer.bridge,
        "on_kill",
        lambda active: calls["kill"].append(active) or {"status": "ok"},
    )
    instance = gpio_layer.GPIOLayer(
        backend,
        handlers={"green": green, "red": red},
        store=store,
    )
    instance._build_leds()
    instance._bind_buttons()
    return instance, backend, store, calls


def test_one_press_is_one_call(layer):
    instance, backend, store, calls = layer
    for _ in range(100):
        backend.press(GREEN_BUTTON)
        backend.press(RED_BUTTON)
    assert calls["green"] == 100
    assert calls["red"] == 100


def test_button_debounce_matches_map(layer):
    instance, backend, store, calls = layer
    assert backend.buttons[GREEN_BUTTON]["bounce_time"] == 0.05
    assert backend.buttons[RED_BUTTON]["bounce_time"] == 0.05
    assert backend.buttons[KILL_SWITCH]["bounce_time"] == 0.02


def test_leds_follow_state(layer):
    instance, backend, store, calls = layer
    store.update(current_agent="signal", current_status="working")
    instance.render_leds()
    assert backend.leds[STATUS_LEDS["AGENT 1"]] is True
    assert backend.leds[STATUS_LEDS["COORD"]] is False


def test_approval_lights_green_button(layer):
    instance, backend, store, calls = layer
    store.update(current_agent="execution", current_status="working", approval_pending=True)
    instance.render_leds()
    assert backend.leds[BUTTON_LEDS["green button"]] is True


def test_kill_overrides_all_status_leds(layer):
    instance, backend, store, calls = layer
    store.update(
        current_agent="execution",
        current_status="working",
        approval_pending=True,
        kill_active=True,
    )
    instance.render_leds()
    for pin in STATUS_LEDS.values():
        assert backend.leds[pin] is False
    assert backend.leds[BUTTON_LEDS["green button"]] is False
    assert backend.leds[BUTTON_LEDS["red button"]] is True


def test_kill_is_polled_not_edge_triggered(layer, monkeypatch):
    """Run the real kill loop: one transition calls on_kill once,
    staying frozen does not repeat it, and a release calls it back."""
    instance, backend, store, calls = layer
    frozen = [False]
    monkeypatch.setattr(backend, "is_frozen", lambda: frozen[0])
    monkeypatch.setattr(gpio_layer, "KILL_POLL_SECONDS", 0.005)

    thread = __import__("threading").Thread(target=instance._kill_loop, daemon=True)
    thread.start()
    frozen[0] = True
    time.sleep(0.05)
    assert calls["kill"] == [True]
    time.sleep(0.05)
    assert calls["kill"] == [True]  # no repeat while held
    frozen[0] = False
    time.sleep(0.05)
    assert calls["kill"] == [True, False]
    instance._stop.set()
    thread.join(timeout=2)


def test_ptt_records_an_edge(layer):
    instance, backend, store, calls = layer
    from si_console.gpio_map import PTT_BUTTON

    backend.press(PTT_BUTTON)
    assert store.read()["last_ptt_at"]


def test_lang_toggle_flips_language(layer, monkeypatch):
    instance, backend, store, calls = layer
    from si_console.gpio_map import LANG_TOGGLE

    monkeypatch.setattr(config, "LANG", "en")
    backend.press(LANG_TOGGLE)
    assert config.LANG == "zh"
    assert store.read()["lang"] == "zh"


def test_concurrent_green_presses_run_handler_once(layer):
    """H17: the double-press guard is a lock, not a boolean. Eight
    gpiozero callback threads firing at once must run the green
    handler exactly once: the old boolean check-and-set let two
    threads in before either set the flag."""
    import threading

    instance, backend, store, calls = layer
    started = threading.Barrier(8)
    done = threading.Event()
    runs = []

    def slow_green():
        runs.append(1)
        done.wait(timeout=5)

    instance.handlers["green"] = slow_green
    threads = [
        threading.Thread(target=lambda: (started.wait(timeout=5), instance._on_green()))
        for _ in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    done.set()
    assert len(runs) == 1
