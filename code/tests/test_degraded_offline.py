# Degraded modes and offline demo tests. No Pi, no mic, no network:
# dead LEDs are skipped by FakeGPIO, the mic-off path raises instead
# of faking audio, and the offline replay runs with socket calls
# stubbed to raise. Config reload tests use a subprocess-free reload
# (setenv + importlib.reload); each one restores config in a finally
# block so later tests see the defaults again.
"""Degraded modes (SI_NO_MIC / SI_SINGLE_SCREEN / SI_DEAD_LED /
SI_OFFLINE_DEMO) and offline replay tests."""

import importlib
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, gpio_layer, replay, stt, ui_snapshot
from si_console.gpio_map import (
    BUTTON_LEDS,
    PTT_BUTTON,
    STATUS_LEDS,
)
from si_console.state_store import StateStore

DATA = Path(__file__).resolve().parent.parent / "data" / "market"
_DEGRADED_VARS = ("SI_NO_MIC", "SI_SINGLE_SCREEN", "SI_DEAD_LED", "SI_OFFLINE_DEMO")


def _reload_config(monkeypatch, env):
    for name in _DEGRADED_VARS:
        monkeypatch.delenv(name, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    importlib.reload(config)


def _restore_config(monkeypatch):
    for name in _DEGRADED_VARS:
        monkeypatch.delenv(name, raising=False)
    importlib.reload(config)


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "DATA_DIR", DATA)
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    return StateStore(tmp_path / "state.json")


# --- parse_dead_leds ------------------------------------------------------


def test_parse_dead_leds_names():
    assert config.parse_dead_leds("COORD") == frozenset({"COORD"})
    assert config.parse_dead_leds("COORD,GUARD") == frozenset({"COORD", "GUARD"})
    assert config.parse_dead_leds("AGENT 1,AGENT 2") == frozenset({"AGENT 1", "AGENT 2"})


def test_parse_dead_leds_pins():
    assert config.parse_dead_leds("5") == frozenset({"COORD"})
    assert config.parse_dead_leds("6,13,19,20,21") == frozenset(
        {"AGENT 1", "AGENT 2", "GUARD", "green button", "red button"}
    )


def test_parse_dead_leds_case_insensitive_and_buttons():
    assert config.parse_dead_leds("coord") == frozenset({"COORD"})
    assert config.parse_dead_leds("CoOrD, guard") == frozenset({"COORD", "GUARD"})
    assert config.parse_dead_leds("green button") == frozenset({"green button"})
    assert config.parse_dead_leds("RED BUTTON") == frozenset({"red button"})
    assert config.parse_dead_leds("agent1") == frozenset({"AGENT 1"})


def test_parse_dead_leds_unknown_ignored_with_warning(capsys):
    assert config.parse_dead_leds("COORD,BOGUS,99") == frozenset({"COORD"})
    err = capsys.readouterr().err
    assert "WARN" in err
    assert "BOGUS" in err


def test_parse_dead_leds_empty():
    assert config.parse_dead_leds("") == frozenset()
    assert config.parse_dead_leds("  ,  ") == frozenset()


# --- degraded_summary via env reload --------------------------------------


def test_degraded_summary_empty_by_default(monkeypatch):
    _reload_config(monkeypatch, {})
    try:
        assert config.NO_MIC is False
        assert config.SINGLE_SCREEN is False
        assert config.OFFLINE_DEMO is False
        assert config.DEAD_LEDS == frozenset()
        assert config.degraded_summary() == []
    finally:
        _restore_config(monkeypatch)


def test_degraded_summary_no_mic(monkeypatch):
    _reload_config(monkeypatch, {"SI_NO_MIC": "1"})
    try:
        assert config.NO_MIC is True
        assert config.degraded_summary() == [
            "Mic disabled (SI_NO_MIC=1): voice off, type commands instead."
        ]
    finally:
        _restore_config(monkeypatch)


def test_degraded_summary_single_screen(monkeypatch):
    _reload_config(monkeypatch, {"SI_SINGLE_SCREEN": "yes"})
    try:
        assert config.SINGLE_SCREEN is True
        assert config.degraded_summary() == [
            "Single screen (SI_SINGLE_SCREEN=1): monitor kiosk not started."
        ]
    finally:
        _restore_config(monkeypatch)


def test_degraded_summary_dead_led(monkeypatch):
    _reload_config(monkeypatch, {"SI_DEAD_LED": "COORD"})
    try:
        assert config.DEAD_LEDS == frozenset({"COORD"})
        assert config.degraded_summary() == [
            "LED dead (SI_DEAD_LED=COORD): COORD LED skipped."
        ]
    finally:
        _restore_config(monkeypatch)


def test_degraded_summary_offline_demo(monkeypatch):
    _reload_config(monkeypatch, {"SI_OFFLINE_DEMO": "true"})
    try:
        assert config.OFFLINE_DEMO is True
        assert config.degraded_summary() == [
            "Offline demo (SI_OFFLINE_DEMO=1): replay only, no model calls."
        ]
    finally:
        _restore_config(monkeypatch)


def test_degraded_summary_all_flags(monkeypatch):
    _reload_config(
        monkeypatch,
        {
            "SI_NO_MIC": "1",
            "SI_SINGLE_SCREEN": "1",
            "SI_DEAD_LED": "COORD,GUARD",
            "SI_OFFLINE_DEMO": "1",
        },
    )
    try:
        summary = config.degraded_summary()
        assert len(summary) == 5
        assert summary[0].startswith("Mic disabled")
        assert summary[1].startswith("Single screen")
        assert "COORD LED skipped" in summary[2]
        assert "GUARD LED skipped" in summary[3]
        assert summary[4].startswith("Offline demo")
    finally:
        _restore_config(monkeypatch)


# --- GPIO layer -----------------------------------------------------------


def test_gpio_layer_skips_dead_led_and_still_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEAD_LEDS", frozenset({"COORD"}))
    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    monkeypatch.setattr(config, "NO_MIC", False)
    monkeypatch.setattr(config, "SINGLE_SCREEN", False)
    monkeypatch.setattr(config, "OFFLINE_DEMO", False)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(
        gpio_layer.bridge,
        "on_kill",
        lambda active: {"status": "ok"},
    )
    layer = gpio_layer.GPIOLayer(backend, store=store)
    try:
        layer.start()
        # The dead LED's pin is never created; the others still are.
        assert STATUS_LEDS["COORD"] not in backend.leds
        for name, pin in STATUS_LEDS.items():
            if name != "COORD":
                assert pin in backend.leds
        for pin in BUTTON_LEDS.values():
            assert pin in backend.leds
        # Other LEDs still render from state.
        store.update(current_agent="signal", current_status="working")
        layer.render_leds()
        assert backend.leds[STATUS_LEDS["AGENT 1"]] is True
        # Degraded state recorded in the store at start.
        degraded = store.read().get("degraded") or []
        assert "LED dead (SI_DEAD_LED=COORD): COORD LED skipped." in degraded
    finally:
        layer.stop()


def test_gpio_layer_no_mic_does_not_bind_ptt(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEAD_LEDS", frozenset())
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    monkeypatch.setattr(config, "NO_MIC", True)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(
        gpio_layer.bridge,
        "on_kill",
        lambda active: {"status": "ok"},
    )
    layer = gpio_layer.GPIOLayer(backend, store=store)
    try:
        layer.start()
        assert "ptt" not in layer._buttons
        assert PTT_BUTTON not in backend.devices
        assert layer.recorder.recording is False
    finally:
        layer.stop()


def test_gpio_layer_single_screen_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DEAD_LEDS", frozenset())
    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    monkeypatch.setattr(config, "SINGLE_SCREEN", True)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(
        gpio_layer.bridge,
        "on_kill",
        lambda active: {"status": "ok"},
    )
    layer = gpio_layer.GPIOLayer(backend, store=store)
    try:
        layer.start()
        assert any("Single screen" in item for item in store.read().get("degraded") or [])
    finally:
        layer.stop()


# --- STT ------------------------------------------------------------------


def test_recorder_start_raises_with_no_mic(monkeypatch):
    monkeypatch.setattr(config, "NO_MIC", True)
    recorder = stt.Recorder(popen=lambda cmd: None)
    with pytest.raises(stt.STTUnavailable, match="Mic disabled"):
        recorder.start()


def test_transcribe_file_raises_with_no_mic(monkeypatch):
    monkeypatch.setattr(config, "NO_MIC", True)

    class _FakeModel:
        def transcribe(self, path, language=None):
            raise AssertionError("transcriber must not be called")

    with pytest.raises(stt.STTUnavailable, match="Mic disabled"):
        stt.transcribe_file("/tmp/nope.wav", "en", model=_FakeModel())


# --- Replay offline -------------------------------------------------------


def test_replay_offline_completes_with_network_stubbed(env, monkeypatch):
    class _BoomSocket:
        def __init__(self, *args, **kwargs):
            raise OSError("network blocked in test")

    monkeypatch.setattr(socket, "socket", _BoomSocket)
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("network blocked")))
    result = replay.run("2020", store=env, sleep=lambda _: None, offline=True)
    assert result["state"]["mode"] == "replay"
    assert result["state"]["offline_demo"] is True
    assert result["state"]["replay_word"] == "ui_w_done"
    assert "Offline demo: replay only, no model calls." in result["state"].get("degraded") or []


def test_replay_not_offline_sets_no_offline_flag(env):
    result = replay.run("2020", store=env, sleep=lambda _: None, offline=False)
    assert result["state"].get("offline_demo") is not True


def test_assert_offline_safe(monkeypatch):
    monkeypatch.setattr(config, "OFFLINE_DEMO", False)
    assert replay.assert_offline_safe() is None
    monkeypatch.setattr(config, "OFFLINE_DEMO", True)
    with pytest.raises(RuntimeError, match="Offline demo"):
        replay.assert_offline_safe()


def test_replay_main_offline_flag(monkeypatch, tmp_path, capsys):
    import si_console.vault as vault_mod

    monkeypatch.setattr(vault_mod, "ensure_vault", lambda: None)
    monkeypatch.setattr(config, "OFFLINE_DEMO", False)
    seen = {}

    def fake_run(scenario, offline=False, **kwargs):
        seen["scenario"] = scenario
        seen["offline"] = offline
        return {"ranking": {"proposal_text": "test proposal"}}

    monkeypatch.setattr(replay, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["replay", "--offline", "--scenario", "2022"])
    replay.main()
    assert seen == {"scenario": "2022", "offline": True}
    assert "Offline demo" in capsys.readouterr().out


def test_replay_main_reads_offline_demo_from_config(monkeypatch, capsys):
    import si_console.vault as vault_mod

    monkeypatch.setattr(vault_mod, "ensure_vault", lambda: None)
    monkeypatch.setattr(config, "OFFLINE_DEMO", True)
    seen = {}

    def fake_run(scenario, offline=False, **kwargs):
        seen["scenario"] = scenario
        seen["offline"] = offline
        return {"ranking": {"proposal_text": "test proposal"}}

    monkeypatch.setattr(replay, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["replay", "2020"])
    replay.main()
    assert seen == {"scenario": "2020", "offline": True}


def test_replay_main_positional_scenario_not_offline(monkeypatch):
    import si_console.vault as vault_mod

    monkeypatch.setattr(vault_mod, "ensure_vault", lambda: None)
    monkeypatch.setattr(config, "OFFLINE_DEMO", False)
    seen = {}

    def fake_run(scenario, offline=False, **kwargs):
        seen["scenario"] = scenario
        seen["offline"] = offline
        return {"ranking": {"proposal_text": "test proposal"}}

    monkeypatch.setattr(replay, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["replay", "2022"])
    replay.main()
    assert seen == {"scenario": "2022", "offline": False}


# --- UI snapshot surfaces degraded ----------------------------------------


def test_ui_snapshot_surfaces_degraded(env):
    env.update(
        mode="booth",
        degraded=["Mic disabled (SI_NO_MIC=1): voice off, type commands instead."],
        lang="en",
    )
    snap = ui_snapshot.build(env)
    assert snap["degraded"] == [
        "Mic disabled (SI_NO_MIC=1): voice off, type commands instead."
    ]
