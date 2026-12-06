# Parts self-test, wiring hints, failure log, watch and endpoint
# tests. Mock pins only: no Pi, no hardware, no network.
"""Tests for si_console.parts and GET /health/parts."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, parts
from si_console.gpio_layer import FakeGPIO
from si_console.gpio_map import (
    GREEN_BUTTON,
    KILL_SWITCH,
    LED_AGENT1,
    LED_COORD,
    LED_GUARD,
    RED_BUTTON,
)

CODE_DIR = Path(__file__).resolve().parent.parent
MOCKUPS = CODE_DIR / "dashboard" / "mockups"

EXPECTED_IDS = [
    "GREEN_BTN", "RED_BTN", "KILL_SW", "PTT_BTN", "LANG_SW",
    "LED_COORD", "LED_AGENT1", "LED_AGENT2", "LED_GUARD",
    "LED_GREEN_BTN", "LED_RED_BTN",
    "SCREEN_MINI", "SCREEN_MONITOR", "MIC", "SOUNDBAR",
    "PI_POWER", "SD_CARD", "NETWORK",
]


def by_id(results):
    return {row["id"]: row for row in results}


def test_part_registry_has_exact_ids_pins_and_channels():
    assert parts.PART_IDS == EXPECTED_IDS
    by_id_parts = {p["id"]: p for p in parts.PARTS}
    assert by_id_parts["GREEN_BTN"]["pin"] == GREEN_BUTTON == 17
    assert by_id_parts["RED_BTN"]["pin"] == RED_BUTTON == 27
    assert by_id_parts["KILL_SW"]["pin"] == KILL_SWITCH == 22
    assert by_id_parts["LED_COORD"]["pin"] == LED_COORD == 5
    assert by_id_parts["LED_COORD"]["channel"] == 1
    assert by_id_parts["LED_AGENT1"]["channel"] == 2
    assert by_id_parts["LED_GUARD"]["channel"] == 4
    assert by_id_parts["LED_RED_BTN"]["channel"] == 6
    assert by_id_parts["SCREEN_MINI"]["device"] == "HDMI-A-1"
    assert by_id_parts["SCREEN_MONITOR"]["device"] == "HDMI-A-2"


def test_empty_probes_skips_everything():
    results = parts.self_test(probes={})
    assert [row["id"] for row in results] == EXPECTED_IDS
    assert all(row["status"] == "SKIPPED" for row in results)
    assert all(row["reason"].startswith("not testable here: ") for row in results)
    assert all(set(row) == {"id", "status", "reason", "cause", "fix"}
               for row in results)


def test_green_button_never_pressed():
    results = parts.self_test(
        probes={"button_samples": {GREEN_BUTTON: [False, False, False]}})
    row = by_id(results)["GREEN_BTN"]
    assert row["status"] == "FAIL"
    assert row["reason"] == "GREEN_BTN (GPIO17) never read LOW when pressed"
    assert row["cause"] and row["fix"]


def test_green_button_pressed_and_released_passes():
    results = parts.self_test(
        probes={"button_samples": {GREEN_BUTTON: [False, True, False]}})
    row = by_id(results)["GREEN_BTN"]
    assert row["status"] == "PASS"


def test_button_always_pressed():
    results = parts.self_test(
        probes={"button_samples": {GREEN_BUTTON: [True, True, True]}})
    row = by_id(results)["GREEN_BTN"]
    assert row["status"] == "FAIL"
    assert "reads pressed all the time" in row["reason"]
    assert row["cause"] and row["fix"]


def test_led_coord_on_at_boot():
    results = parts.self_test(probes={"led_boot": {LED_COORD: True}})
    row = by_id(results)["LED_COORD"]
    assert row["status"] == "FAIL"
    assert row["reason"] == "LED_COORD (GPIO5) on at boot, gate pull-down missing?"
    assert row["cause"] and row["fix"]


def test_led_off_at_boot_passes():
    results = parts.self_test(probes={"led_boot": {LED_COORD: False}})
    assert by_id(results)["LED_COORD"]["status"] == "PASS"


def test_mic_missing_from_arecord():
    results = parts.self_test(
        probes={"arecord": "**** List of CAPTURE Hardware Devices ****\n"})
    row = by_id(results)["MIC"]
    assert row["status"] == "FAIL"
    assert row["reason"] == "MIC not listed in arecord -l"
    assert row["cause"] and row["fix"]


def test_mic_listed_passes():
    arecord = ("**** List of CAPTURE Hardware Devices ****\n"
               "card 1: USB [USB Audio], device 0: USB Audio [USB Audio]\n")
    results = parts.self_test(probes={"arecord": arecord})
    assert by_id(results)["MIC"]["status"] == "PASS"


def test_screen_mini_missing_from_randr():
    results = parts.self_test(
        probes={"randr": "HDMI-A-2 connected 1920x1080+1024+0\n"})
    row = by_id(results)["SCREEN_MINI"]
    assert row["status"] == "FAIL"
    assert row["reason"] == "SCREEN_MINI not detected on HDMI-A-1"
    assert row["cause"] and row["fix"]


def test_screens_detected_pass():
    randr = ("HDMI-A-1 connected 1024x600+0+0\n"
             "HDMI-A-2 connected 1920x1080+1024+0\n")
    results = parts.self_test(probes={"randr": randr})
    assert by_id(results)["SCREEN_MINI"]["status"] == "PASS"
    assert by_id(results)["SCREEN_MONITOR"]["status"] == "PASS"


def test_every_fail_has_cause_and_fix():
    probes = {
        "button_samples": {GREEN_BUTTON: [False] * 3, RED_BUTTON: [True] * 3},
        "led_boot": {LED_COORD: True},
        "led_lit": {LED_AGENT1: LED_COORD},
        "arecord": "no devices",
        "aplay": "no devices",
        "randr": "",
        "throttled": "throttled=0x50005",
        "disk": 100,
        "network": False,
        "kill": {"pressed": False, "frozen": False},
    }
    results = parts.self_test(probes=probes)
    fails = [row for row in results if row["status"] == "FAIL"]
    assert len(fails) >= 10
    for row in fails:
        assert row["cause"], row["id"]
        assert row["fix"], row["id"]


def test_wiring_hint_always_pressed():
    hints = parts.wiring_hints(
        {"button_samples": {GREEN_BUTTON: [True, True]}})
    assert any("GREEN_BTN (GPIO17) reads pressed all the time" in h
               for h in hints)


def test_wiring_hint_never_pressed():
    hints = parts.wiring_hints(
        {"button_samples": {GREEN_BUTTON: [False, False]}})
    assert any("GREEN_BTN (GPIO17) never read LOW when pressed" in h
               for h in hints)


def test_wiring_hint_two_inputs_changing_together():
    samples = [False, True, False, True]
    hints = parts.wiring_hints(
        {"button_samples": {GREEN_BUTTON: samples, RED_BUTTON: samples}})
    assert any("changed together" in h and "shared wire" in h for h in hints)
    assert any("GREEN_BTN" in h and "RED_BTN" in h for h in hints)


def test_wiring_hint_no_shared_wire_when_different():
    hints = parts.wiring_hints(
        {"button_samples": {GREEN_BUTTON: [False, True, False],
                            RED_BUTTON: [True, False, True]}})
    assert not any("changed together" in h for h in hints)


def test_wiring_hint_led_wrong_channel():
    hints = parts.wiring_hints({"led_lit": {LED_AGENT1: LED_COORD}})
    assert len(hints) == 1
    assert "Asked for LED_AGENT1 (GPIO6) but GPIO5 lit" in hints[0]
    assert "swapped" in hints[0]


def test_wiring_hint_kill_inverted():
    hints = parts.wiring_hints(
        {"kill": {"pressed": True, "frozen": True}})
    assert any("reads inverted" in h for h in hints)
    assert any("is_frozen is not is_pressed" in h for h in hints)


def test_wiring_hint_kill_normal_is_quiet():
    hints = parts.wiring_hints(
        {"kill": {"pressed": True, "frozen": False}})
    assert hints == []


def test_kill_frozen_at_rest_fails():
    results = parts.self_test(
        probes={"kill": {"pressed": False, "frozen": True}})
    row = by_id(results)["KILL_SW"]
    assert row["status"] == "FAIL"
    assert "frozen at rest" in row["reason"]


def test_kill_armed_passes():
    results = parts.self_test(
        probes={"kill": {"pressed": True, "frozen": False}})
    assert by_id(results)["KILL_SW"]["status"] == "PASS"


def test_fake_gpio_no_kill_counts_as_frozen():
    """Review fix: FakeGPIO must fail closed like RealGPIO. A fake
    that reported 'not frozen' for a missing kill switch would mask
    the fault the safety logic must catch."""
    assert FakeGPIO().is_frozen() is True


def test_lang_toggle_closed_is_not_a_fault():
    """Review fix: LANG_SW is a toggle, not a momentary button.
    Closed all the time is ZH, open all the time is EN; neither
    is a wiring fault, and neither may raise a hint."""
    from si_console.gpio_map import LANG_TOGGLE

    results = parts.self_test(
        probes={"button_samples": {LANG_TOGGLE: [True, True, True]}})
    assert by_id(results)["LANG_SW"]["status"] == "PASS"
    assert "ZH" in by_id(results)["LANG_SW"]["reason"]
    results = parts.self_test(
        probes={"button_samples": {LANG_TOGGLE: [False, False, False]}})
    assert by_id(results)["LANG_SW"]["status"] == "PASS"
    assert "EN" in by_id(results)["LANG_SW"]["reason"]
    hints = parts.wiring_hints(
        {"button_samples": {LANG_TOGGLE: [True, True, True]}})
    assert hints == []
    hints = parts.wiring_hints(
        {"button_samples": {LANG_TOGGLE: [False, False, False]}})
    assert hints == []


def test_failure_log_writes_json_lines(tmp_path):
    log = tmp_path / "part_failures.log"
    parts.log_part_failure("GREEN_BTN", "GREEN_BTN (GPIO17) never read LOW "
                           "when pressed", "check the wiring", log)
    parts.log_part_failure("MIC", "MIC not listed in arecord -l",
                           "plug in the USB mic", log)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["part_id"] == "GREEN_BTN"
    assert first["reason"] == ("GREEN_BTN (GPIO17) never read LOW "
                               "when pressed")
    assert first["fix"] == "check the wiring"
    assert first["timestamp"]
    assert set(first) == {"timestamp", "part_id", "reason", "fix"}


def test_failure_log_default_path_is_configurable(tmp_path, monkeypatch):
    custom = tmp_path / "custom" / "failures.log"
    monkeypatch.setattr(config, "PART_FAILURES_LOG", custom)
    returned = parts.log_part_failure("MIC", "MIC not listed in arecord -l",
                                      "plug in the USB mic")
    assert returned == custom
    assert json.loads(custom.read_text(encoding="utf-8").splitlines()[0])["part_id"] == "MIC"


def test_log_failures_logs_only_fails(tmp_path):
    results = parts.self_test(probes={
        "button_samples": {GREEN_BUTTON: [False] * 3},
        "arecord": "USB mic here",
    })
    log = tmp_path / "failures.log"
    assert parts.log_failures(results, log) == 1
    assert json.loads(log.read_text(encoding="utf-8"))["part_id"] == "GREEN_BTN"


def test_table_failures_first_and_fix_on_same_line():
    results = parts.self_test(probes={
        "button_samples": {GREEN_BUTTON: [False] * 3},
        "arecord": "card 1: USB [USB Audio]",
    })
    table = parts.format_table(results)
    lines = table.splitlines()
    statuses = [line.split()[1] for line in lines[2:-1]]
    assert statuses[0] == "FAIL"
    assert statuses == sorted(statuses, key={"FAIL": 0, "SKIPPED": 1, "PASS": 2}.get)
    for line in lines:
        if "FAIL" in line:
            assert "Fix: " in line, line


def test_json_output_shape():
    results = parts.self_test(probes={})
    data = json.loads(parts.parts_json(results))
    assert [row["id"] for row in data["parts"]] == EXPECTED_IDS


def test_watch_fake_gpio_flips_on_press():
    backend = FakeGPIO()
    seen: list[str] = []

    def press_once(_seconds):
        backend.press(GREEN_BUTTON)

    parts.watch(backend, iterations=2, print_fn=lambda block: seen.append(block),
                sleep_fn=press_once)
    assert len(seen) == 2
    assert "GREEN_BTN" in seen[0] and "released" in seen[0].split("GREEN_BTN")[1].split("\n")[0]
    assert "pressed" in seen[1].split("GREEN_BTN")[1].split("\n")[0]
    assert "KILL_SW" in seen[0] and "normal" in seen[0]
    assert not any("PASS" in block for block in seen)


def test_watch_fake_gpio_kill_flip():
    backend = FakeGPIO()
    seen: list[str] = []

    def latch_once(_seconds):
        backend.release(KILL_SWITCH)

    parts.watch(backend, iterations=2, print_fn=lambda block: seen.append(block),
                sleep_fn=latch_once)
    assert "normal" in seen[0].split("KILL_SW")[1].split("\n")[0]
    assert "FROZEN" in seen[1].split("KILL_SW")[1].split("\n")[0]


def test_watch_cli_fake_bounded(capsys):
    assert parts.main(["--watch", "--fake", "--iterations", "1"]) == 0
    out = capsys.readouterr().out
    assert "GREEN_BTN" in out and "KILL_SW" in out
    assert "PASS" not in out


def test_health_parts_endpoint_skipped_without_hardware(monkeypatch):
    from fastapi.testclient import TestClient

    from si_console import bridge

    monkeypatch.setattr(parts, "_live_probes", lambda: {
        "arecord": None, "aplay": None, "randr": None,
        "throttled": None, "disk": None, "network": None,
    })
    client = TestClient(bridge.app)
    resp = client.get("/health/parts")
    assert resp.status_code == 200
    rows = resp.json()["parts"]
    assert [row["id"] for row in rows] == EXPECTED_IDS
    assert all(row["status"] == "SKIPPED" for row in rows), rows
    assert all(row["status"] != "PASS" for row in rows)


def test_health_parts_endpoint_live_shape():
    from fastapi.testclient import TestClient

    from si_console import bridge

    client = TestClient(bridge.app)
    resp = client.get("/health/parts")
    assert resp.status_code == 200
    rows = resp.json()["parts"]
    assert [row["id"] for row in rows] == EXPECTED_IDS
    assert all(set(row) == {"id", "status", "reason", "cause", "fix"}
               for row in rows)
    assert all(row["status"] in ("PASS", "FAIL", "SKIPPED") for row in rows)
    # Buttons and LEDs never run live probes: SKIPPED without a
    # backend or samples, never a fake PASS.
    for part_id in ("GREEN_BTN", "RED_BTN", "KILL_SW", "PTT_BTN", "LANG_SW",
                    "LED_COORD", "LED_AGENT1", "LED_AGENT2", "LED_GUARD",
                    "LED_GREEN_BTN", "LED_RED_BTN"):
        assert by_id(rows)[part_id]["status"] == "SKIPPED", part_id


def test_parts_panel_ui_ids():
    strings = json.loads((CODE_DIR / "dashboard" / "strings.json").read_text())
    for part_id in ("ui_parts_title", "ui_parts_subtitle",
                    "ui_parts_reason", "ui_parts_fix"):
        assert part_id in strings["en"], part_id
        assert part_id in strings["zh"], part_id
    html = (MOCKUPS / "parts.html").read_text(encoding="utf-8")
    assert "js/parts.js" in html
    assert 'id="parts"' in html
    js = (MOCKUPS / "js" / "parts.js").read_text(encoding="utf-8")
    assert "/health/parts" in js
    assert "ui_parts_title" in js and "ui_parts_fix" in js
    assert "tile fail" in js or '"fail"' in js or "fail" in js
    worker = (MOCKUPS / "worker.html").read_text(encoding="utf-8")
    assert "parts.html" in worker
    assert (MOCKUPS / "parts.html").is_file()
