# Degraded-mode and offline-demo contract tests. These test the
# agreed interface from the parallel assembly-day workstreams:
# config.NO_MIC / SINGLE_SCREEN / OFFLINE_DEMO / DEAD_LEDS,
# config.parse_dead_leds, config.degraded_summary, dead-LED handling
# in the GPIO layer, the no-mic STT gate, and offline replay.
# No hardware, no network, no model keys: FakeGPIO, fakes and
# monkeypatch only. Scenarios are 2020 and 2022 only.
#
# Tests marked CONTRACT-ONLY fail in the base clone because the
# production names do not exist yet. That is expected: the tests pin
# the contract so the coordinator can see what is not implemented.
"""Degraded-mode and offline-demo contract tests."""

import inspect
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, replay
from si_console.state_store import StateStore

CODE_DIR = Path(__file__).resolve().parent.parent
DATA = CODE_DIR / "data" / "market"

# Canonical LED names, from gpio_map.py STATUS_LEDS + BUTTON_LEDS.
ALL_LEDS = {"COORD", "AGENT 1", "AGENT 2", "GUARD", "green button", "red button"}
PIN_TO_LED = {5: "COORD", 6: "AGENT 1", 13: "AGENT 2", 19: "GUARD", 20: "green button", 21: "red button"}

_SNIPPET = (
    "import json; from si_console import config; "
    "print(json.dumps({'no_mic': config.NO_MIC, "
    "'single_screen': config.SINGLE_SCREEN, "
    "'offline_demo': config.OFFLINE_DEMO, "
    "'dead_leds': sorted(config.DEAD_LEDS), "
    "'summary': config.degraded_summary()}))"
)


def _config_in_subprocess(extra_env):
    """Read the degraded config in a fresh process, the same way
    test_config_env.py does: config reads the environment at import."""
    env = dict(os.environ)
    for key in ("SI_NO_MIC", "SI_SINGLE_SCREEN", "SI_OFFLINE_DEMO", "SI_DEAD_LEDS"):
        env.pop(key, None)
    env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, "-c", _SNIPPET],
        cwd=CODE_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"config import failed: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def _require_config_attr(name):
    if not hasattr(config, name):
        pytest.fail(f"CONTRACT-ONLY: config.{name} does not exist yet in this clone")
    return getattr(config, name)


def _require_parse_dead_leds():
    fn = getattr(config, "parse_dead_leds", None)
    if not callable(fn):
        pytest.fail("CONTRACT-ONLY: config.parse_dead_leds does not exist yet in this clone")
    return fn


@pytest.fixture
def vault_env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "DATA_DIR", DATA)
    monkeypatch.setattr(config, "OUTBOX_PATH", tmp_path / "outbox.json")
    monkeypatch.setattr(config, "APPROVAL_PATH", tmp_path / "approval.json")
    return StateStore(tmp_path / "state.json")


def test_config_defaults_nothing_degraded():
    result = _config_in_subprocess({})
    assert result["no_mic"] is False
    assert result["single_screen"] is False
    assert result["offline_demo"] is False
    assert result["dead_leds"] == []
    assert result["summary"] == []


def test_si_no_mic_env_sets_flag_and_summary():
    result = _config_in_subprocess({"SI_NO_MIC": "1"})
    assert result["no_mic"] is True
    assert result["summary"], "degraded_summary must not be empty with no mic"
    assert any("mic" in line.lower() for line in result["summary"])


def test_si_single_screen_env_sets_flag_and_summary():
    result = _config_in_subprocess({"SI_SINGLE_SCREEN": "1"})
    assert result["single_screen"] is True
    assert result["summary"], "degraded_summary must not be empty on one screen"
    assert any("screen" in line.lower() for line in result["summary"])


def test_si_offline_demo_env_sets_flag_and_summary():
    result = _config_in_subprocess({"SI_OFFLINE_DEMO": "1"})
    assert result["offline_demo"] is True
    assert result["summary"], "degraded_summary must not be empty in offline demo"
    assert any("offline" in line.lower() for line in result["summary"])


def test_si_dead_leds_env_sets_frozenset_and_summary():
    result = _config_in_subprocess({"SI_DEAD_LEDS": "COORD,GUARD"})
    assert result["dead_leds"] == ["COORD", "GUARD"]
    assert result["summary"], "degraded_summary must not be empty with dead LEDs"
    joined = " ".join(result["summary"])
    assert "COORD" in joined and "GUARD" in joined


def test_parse_dead_leds_canonical_names():
    parse = _require_parse_dead_leds()
    assert parse("COORD") == frozenset({"COORD"})
    assert parse("COORD,GUARD") == frozenset({"COORD", "GUARD"})
    assert parse("coord,guard") == frozenset({"COORD", "GUARD"})
    assert parse("green button") == frozenset({"green button"})
    assert parse("RED BUTTON") == frozenset({"red button"})
    assert parse("AGENT 1, AGENT 2") == frozenset({"AGENT 1", "AGENT 2"})


def test_parse_dead_leds_pin_numbers():
    parse = _require_parse_dead_leds()
    assert parse("5") == frozenset({"COORD"})
    assert parse("6,13,19,20,21") == frozenset(
        {"AGENT 1", "AGENT 2", "GUARD", "green button", "red button"}
    )
    assert parse("5,6") == frozenset({"COORD", "AGENT 1"})


def test_parse_dead_leds_mixed_names_and_pins():
    parse = _require_parse_dead_leds()
    assert parse("COORD, 21") == frozenset({"COORD", "red button"})


def test_parse_dead_leds_unknown_names_ignored_with_warning(caplog, capsys):
    parse = _require_parse_dead_leds()
    with caplog.at_level("WARNING"):
        result = parse("COORD,NOT_A_LED,ZZZ")
    assert result == frozenset({"COORD"})
    warned = (
        "NOT_A_LED" in capsys.readouterr().err
        or "NOT_A_LED" in caplog.text
        or "unknown" in caplog.text.lower()
        or "WARN" in capsys.readouterr().err
    )
    assert warned, "unknown LED names must be ignored with a warning, not silently"


def test_parse_dead_leds_empty_and_blank_never_crash():
    parse = _require_parse_dead_leds()
    assert parse("") == frozenset()
    assert parse("   ") == frozenset()
    assert parse(",,,") == frozenset()


def test_parse_dead_leds_returns_frozenset():
    parse = _require_parse_dead_leds()
    assert isinstance(parse("COORD"), frozenset)


def test_degraded_summary_plain_english_for_each_flag(monkeypatch):
    _require_config_attr("NO_MIC")
    _require_config_attr("SINGLE_SCREEN")
    _require_config_attr("OFFLINE_DEMO")
    _require_config_attr("DEAD_LEDS")
    summary_fn = _require_config_attr("degraded_summary")
    monkeypatch.setattr(config, "NO_MIC", True)
    monkeypatch.setattr(config, "SINGLE_SCREEN", False)
    monkeypatch.setattr(config, "OFFLINE_DEMO", False)
    monkeypatch.setattr(config, "DEAD_LEDS", frozenset())
    lines = summary_fn()
    assert isinstance(lines, list)
    assert lines and all(isinstance(line, str) and line.strip() for line in lines)
    assert any("mic" in line.lower() for line in lines)
    monkeypatch.setattr(config, "NO_MIC", False)
    monkeypatch.setattr(config, "DEAD_LEDS", frozenset({"GUARD"}))
    lines = summary_fn()
    assert any("GUARD" in line for line in lines)


def test_gpio_dead_led_never_created_or_lit(tmp_path, monkeypatch):
    """With a dead LED configured, layer.start() succeeds, the dead
    LED is never created or lit, other LEDs still render, and the
    degraded state is recorded in the store."""
    _require_config_attr("DEAD_LEDS")
    from si_console import gpio_layer
    from si_console.gpio_map import STATUS_LEDS

    monkeypatch.setattr(config, "DEAD_LEDS", frozenset({"COORD"}))
    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(gpio_layer.bridge, "on_kill", lambda active: {"status": "ok"})
    layer = gpio_layer.GPIOLayer(
        backend,
        handlers={"green": lambda: None, "red": lambda: None},
        store=store,
    )
    layer.start()
    try:
        assert STATUS_LEDS["COORD"] not in backend.leds, "dead LED must never be created"
        store.update(current_agent="coordinator", current_status="working")
        layer.render_leds()
        assert backend.leds.get(STATUS_LEDS["COORD"]) is not True
        store.update(current_agent="signal", current_status="working")
        layer.render_leds()
        assert backend.leds[STATUS_LEDS["AGENT 1"]] is True, "live LEDs must still render"
        state = store.read()
        recorded = any(
            ("degrad" in key.lower() or "dead" in key.lower())
            or (isinstance(value, (list, set, str)) and "COORD" in str(value))
            for key, value in state.items()
        )
        assert recorded, f"degraded state not recorded in store: {state}"
    finally:
        layer.stop()


def test_gpio_dead_button_led_never_lit(tmp_path, monkeypatch):
    _require_config_attr("DEAD_LEDS")
    from si_console import gpio_layer
    from si_console.gpio_map import BUTTON_LEDS

    monkeypatch.setattr(config, "DEAD_LEDS", frozenset({"green button"}))
    monkeypatch.setattr(config, "PTT_ENABLED", False)
    monkeypatch.setattr(config, "LANG_TOGGLE_ENABLED", False)
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    monkeypatch.setattr(gpio_layer.bridge, "on_kill", lambda active: {"status": "ok"})
    layer = gpio_layer.GPIOLayer(
        backend,
        handlers={"green": lambda: None, "red": lambda: None},
        store=store,
    )
    layer.start()
    try:
        assert BUTTON_LEDS["green button"] not in backend.leds
        store.update(current_agent="execution", current_status="working", approval_pending=True)
        layer.render_leds()
        assert backend.leds.get(BUTTON_LEDS["green button"]) is not True
    finally:
        layer.stop()


def test_stt_no_mic_recorder_start_raises(monkeypatch):
    _require_config_attr("NO_MIC")
    from si_console import stt

    monkeypatch.setattr(config, "NO_MIC", True)

    class _FakeProcess:
        def __init__(self, cmd):
            Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 100)

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    recorder = stt.Recorder(popen=lambda cmd: _FakeProcess(cmd))
    with pytest.raises(stt.STTUnavailable):
        recorder.start()


def test_stt_no_mic_transcribe_file_raises(monkeypatch, tmp_path):
    _require_config_attr("NO_MIC")
    from si_console import stt

    monkeypatch.setattr(config, "NO_MIC", True)
    wav = tmp_path / "clip.wav"
    wav.write_bytes(b"RIFF" + b"\x00" * 100)

    class _FakeModel:
        def transcribe(self, path, language=None):
            raise AssertionError("transcriber must not run with no mic")

    with pytest.raises(stt.STTUnavailable):
        stt.transcribe_file(wav, "en", model=_FakeModel())


def test_replay_offline_completes_with_network_stubbed(vault_env, monkeypatch):
    if "offline" not in inspect.signature(replay.run).parameters:
        pytest.fail("CONTRACT-ONLY: replay.run has no offline parameter yet in this clone")

    def _no_socket(*args, **kwargs):
        raise RuntimeError("network is stubbed out for this test")

    monkeypatch.setattr(socket, "socket", _no_socket)
    result = replay.run("2022", store=vault_env, sleep=lambda _: None, offline=True)
    assert result["state"]["replay"] == "2022"
    assert result["state"]["replay_word"] == "ui_w_done"
    assert result["state"].get("offline_demo") is True, (
        "offline run must write offline_demo=True to state"
    )


def test_replay_offline_2020_scenario(vault_env):
    if "offline" not in inspect.signature(replay.run).parameters:
        pytest.fail("CONTRACT-ONLY: replay.run has no offline parameter yet in this clone")
    result = replay.run("2020", store=vault_env, sleep=lambda _: None, offline=True)
    assert result["state"].get("offline_demo") is True


def test_replay_main_offline_flag(vault_env, monkeypatch):
    """main() accepts --offline. If an arg-parsing helper exists it
    is tested instead; otherwise main is called with a patched argv."""
    helper = None
    for name in ("parse_args", "_parse_args", "parse_cli_args"):
        if callable(getattr(replay, name, None)):
            helper = getattr(replay, name)
    if helper is not None:
        args = helper(["2022", "--offline"])
        assert getattr(args, "offline", False) is True
        return
    if "--offline" not in inspect.getsource(replay.main):
        pytest.fail("CONTRACT-ONLY: replay.main has no --offline flag yet in this clone")
    monkeypatch.setattr(sys, "argv", ["replay", "2022", "--offline"])
    replay.main()
    assert vault_env.read().get("offline_demo") is True, (
        "main --offline must write offline_demo=True to state"
    )


def test_replay_scenarios_are_2020_and_2022_only():
    assert set(replay.SCENARIO_DATES) == {"2020", "2022"}
