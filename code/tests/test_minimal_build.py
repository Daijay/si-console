# Trimmed booth build. No voice, no PTT, no language toggle, no custom
# board and no LEDs: the software must start with only green, red and
# kill wired. State is shown on the screens, not on LED pins.
# No Pi, no key, no network.
"""Minimal-build config, GPIO binding and smoke tests."""

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, gpio_layer, smoke, strings, tool_runtime
from si_console.state_store import StateStore


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    monkeypatch.setattr(config, "VOICE_ENABLED", False)
    monkeypatch.setattr(config, "LANG", "en")
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    monkeypatch.setattr(config, "STRINGS_PATH", Path(__file__).resolve().parent.parent / "dashboard" / "strings.json")
    backend = gpio_layer.FakeGPIO()
    layer = gpio_layer.GPIOLayer(backend, store=StateStore(tmp_path / "state.json"))
    layer._build_leds()
    layer._bind_buttons()
    return layer, backend


def test_optional_hardware_is_off_by_default():
    assert config.PTT_ENABLED is False
    assert config.LANG_TOGGLE_ENABLED is False
    assert config.VOICE_ENABLED is False
    assert config.LEDS_ENABLED is False


def test_start_skips_leds_when_disabled(monkeypatch):
    # No LEDs are fitted: start must not build LED objects or run the
    # render thread. Buttons and the kill watchdog still come up.
    monkeypatch.setattr(config, "LEDS_ENABLED", False)
    layer = gpio_layer.GPIOLayer(gpio_layer.FakeGPIO())
    built, threads = [], []
    monkeypatch.setattr(layer, "_build_leds", lambda: built.append("leds"))
    monkeypatch.setattr(layer, "_bind_buttons", lambda: built.append("buttons"))
    monkeypatch.setattr(layer, "_start_thread", lambda name, target: threads.append(name))
    layer.start()
    assert built == ["buttons"]
    assert threads == ["gpio-kill"]
    layer.render_leds({"current_agent": "signal", "current_status": "working"})
    assert layer._leds == {}


def test_start_builds_leds_when_enabled(monkeypatch):
    # Wiring the LEDs back in must restore the original behaviour:
    # build the LED objects and run the render thread.
    monkeypatch.setattr(config, "LEDS_ENABLED", True)
    layer = gpio_layer.GPIOLayer(gpio_layer.FakeGPIO())
    built, threads = [], []
    monkeypatch.setattr(layer, "_build_leds", lambda: built.append("leds"))
    monkeypatch.setattr(layer, "_bind_buttons", lambda: built.append("buttons"))
    monkeypatch.setattr(layer, "_start_thread", lambda name, target: threads.append(name))
    layer.start()
    assert built == ["leds", "buttons"]
    assert threads == ["gpio-kill", "gpio-leds"]


def test_only_required_buttons_are_bound(env):
    layer, backend = env
    assert set(layer._buttons) == {"green", "red", "kill"}


def test_missing_ptt_and_toggle_do_not_stop_startup(env):
    layer, backend = env
    # Starting must not raise even though there is no ptt or lang pin.
    layer.stop()
    assert config.LANG == "en"


def test_speak_sentence_is_disabled_without_voice(env):
    result = tool_runtime.speak_sentence({"sentence_id": "status_ready", "lang": "en"})
    assert result["status"] == "voice_disabled"
    from si_console import outbox

    assert outbox.drain() == []


def test_unknown_sentence_still_fails(env):
    with pytest.raises(Exception):
        tool_runtime.speak_sentence({"sentence_id": "no_such_id", "lang": "en"})


def test_mosfet_driver_is_documentation_only(env, monkeypatch):
    # GPIO HIGH still lights the LED. No branch may depend on the label.
    state = {"current_agent": "signal", "current_status": "working"}
    monkeypatch.setattr(config, "LED_DRIVER", "mosfet")
    env[0].render_leds(state, now=0.0)
    on_mosfet = dict(env[1].leds)
    monkeypatch.setattr(config, "LED_DRIVER", "uln2003")
    env[0].render_leds(state, now=0.0)
    assert env[1].leds == on_mosfet
    from si_console.gpio_map import STATUS_LEDS

    assert env[1].leds[STATUS_LEDS["AGENT 1"]] is True


def test_minimal_smoke_needs_no_network(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("minimal smoke must not touch the network")

    monkeypatch.setattr(smoke, "check_network", no_network)
    monkeypatch.setattr(smoke, "check_keys", no_network)
    out = io.StringIO()
    code = smoke.run(minimal=True, out=out)
    assert code == 0
    assert "Minimal build ready." in out.getvalue()
    assert "tier t0" not in out.getvalue()


def test_minimal_smoke_reports_missing_price_files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    out = io.StringIO()
    assert smoke.run(minimal=True, out=out) == 1
    assert "replay prices" in out.getvalue()
