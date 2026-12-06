# Part registry, self-test, wiring-fault hints and failure log for
# SI Console assembly day.
#
# Kill switch reminder: the switch is NC (normally closed). LOW is
# normal, HIGH is frozen. is_frozen() is NOT is_pressed(): with the
# internal pull-up, is_pressed is True while the switch is closed
# (normal, LOW) and False while it is latched (frozen, HIGH). A
# broken wire reads HIGH and freezes the console, which is fail
# safe. Never read the kill state from is_pressed() alone.
#
# Pins come only from si_console.gpio_map, the single source of
# truth. No pin number is retyped here except inside user-facing
# reason strings that name the pin, e.g. "GPIO17".
#
# Nothing in this module claims a PASS for hardware it has not
# tested. A part that cannot be tested in this environment returns
# SKIPPED with a reason starting "not testable here: ". The bridge
# endpoint, the bring-up table and the Parts panel all show SKIPPED
# parts as grey/amber, never green.
#
# Usage:
#   python -m si_console.parts --table [--fake]
#   python -m si_console.parts --json
#   python -m si_console.parts --watch [--fake] [--iterations N]
"""Part registry and self-test for SI Console assembly day."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from si_console import config
from si_console.gpio_map import (
    GREEN_BUTTON,
    KILL_SWITCH,
    LANG_TOGGLE,
    LED_AGENT1,
    LED_AGENT2,
    LED_COORD,
    LED_GREEN_BUTTON,
    LED_GUARD,
    LED_RED_BUTTON,
    MOSFET_CHANNELS,
    PTT_BUTTON,
    RED_BUTTON,
)

# --- Part registry -------------------------------------------------------
# One entry per physical part. kind is button, led, screen, audio,
# power, storage or network. pin is a BCM pin from gpio_map, channel
# is the MOSFET channel (1-6) for LEDs, device is the OS device or
# output the part is checked against. The same IDs are used in docs,
# the UI and the logs.

_PART_LED_NAMES = {
    LED_COORD: "LED_COORD",
    LED_AGENT1: "LED_AGENT1",
    LED_AGENT2: "LED_AGENT2",
    LED_GUARD: "LED_GUARD",
    LED_GREEN_BUTTON: "LED_GREEN_BTN",
    LED_RED_BUTTON: "LED_RED_BTN",
}
_LED_CHANNEL = {pin: ch for ch, (pin, _name) in MOSFET_CHANNELS.items()}

PARTS = [
    {"id": "GREEN_BTN", "name": "Green approve button", "kind": "button",
     "pin": GREEN_BUTTON, "device": "", "test": "press it, must read LOW"},
    {"id": "RED_BTN", "name": "Red reject button", "kind": "button",
     "pin": RED_BUTTON, "device": "", "test": "press it, must read LOW"},
    {"id": "KILL_SW", "name": "Kill switch (NC)", "kind": "button",
     "pin": KILL_SWITCH, "device": "",
     "test": "LOW normal, HIGH frozen, read with is_frozen()"},
    {"id": "PTT_BTN", "name": "Push-to-talk button", "kind": "button",
     "pin": PTT_BUTTON, "device": "", "test": "press it, must read LOW"},
    {"id": "LANG_SW", "name": "Language toggle switch", "kind": "button",
     "pin": LANG_TOGGLE, "device": "",
     "test": "closed is ZH, open is EN"},
    {"id": "LED_COORD", "name": "Coordinator LED (green)", "kind": "led",
     "pin": LED_COORD, "channel": _LED_CHANNEL[LED_COORD],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "LED_AGENT1", "name": "Agent 1 LED (white)", "kind": "led",
     "pin": LED_AGENT1, "channel": _LED_CHANNEL[LED_AGENT1],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "LED_AGENT2", "name": "Agent 2 LED (blue)", "kind": "led",
     "pin": LED_AGENT2, "channel": _LED_CHANNEL[LED_AGENT2],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "LED_GUARD", "name": "Guard LED (yellow)", "kind": "led",
     "pin": LED_GUARD, "channel": _LED_CHANNEL[LED_GUARD],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "LED_GREEN_BTN", "name": "Green button LED", "kind": "led",
     "pin": LED_GREEN_BUTTON, "channel": _LED_CHANNEL[LED_GREEN_BUTTON],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "LED_RED_BTN", "name": "Red button LED", "kind": "led",
     "pin": LED_RED_BUTTON, "channel": _LED_CHANNEL[LED_RED_BUTTON],
     "device": "", "test": "off at boot, lights on its own channel"},
    {"id": "SCREEN_MINI", "name": "7 inch mini screen 1024x600",
     "kind": "screen", "pin": None, "device": "HDMI-A-1",
     "test": "detected on HDMI-A-1 at 0,0, mode 1024x600"},
    {"id": "SCREEN_MONITOR", "name": "MSI portable monitor",
     "kind": "screen", "pin": None, "device": "HDMI-A-2",
     "test": "detected on HDMI-A-2 at 1024,0"},
    {"id": "MIC", "name": "USB microphone", "kind": "audio",
     "pin": None, "device": "arecord -l",
     "test": "USB mic listed in arecord -l"},
    {"id": "SOUNDBAR", "name": "USB soundbar", "kind": "audio",
     "pin": None, "device": "aplay -l",
     "test": "USB soundbar listed in aplay -l"},
    {"id": "PI_POWER", "name": "Pi power / throttling", "kind": "power",
     "pin": None, "device": "vcgencmd get_throttled",
     "test": "throttled=0x0, no undervoltage"},
    {"id": "SD_CARD", "name": "SD card free space", "kind": "storage",
     "pin": None, "device": "/",
     "test": "at least 1 GB free on /"},
    {"id": "NETWORK", "name": "Network route", "kind": "network",
     "pin": None, "device": "default route",
     "test": "a default route is present"},
]

PART_IDS = [part["id"] for part in PARTS]
_INPUT_PARTS = [
    (part["id"], part["pin"]) for part in PARTS if part["kind"] == "button"
]
_LED_PARTS = [
    (part["id"], part["pin"]) for part in PARTS if part["kind"] == "led"
]
_LED_NAME_BY_PIN = {part["pin"]: part["id"] for part in PARTS if part["kind"] == "led"}
_INPUT_NAME_BY_PIN = {part["pin"]: part["id"] for part in PARTS if part["kind"] == "button"}

SKIPPED_PREFIX = "not testable here: "


def _result(part_id: str, status: str, reason: str, cause: str = "",
            fix: str = "") -> dict:
    """One self-test row. Status is PASS, FAIL or SKIPPED."""
    return {"id": part_id, "status": status, "reason": reason,
            "cause": cause, "fix": fix}


def _skipped(part_id: str, why: str) -> dict:
    return _result(part_id, "SKIPPED", SKIPPED_PREFIX + why)


# --- Probes --------------------------------------------------------------
# A probe is a value or a zero-argument callable returning a value.
# Probes let tests fake every check without hardware. When probes is
# None, the live system commands run. When a probes dict is given,
# only the keys in it are used; a missing key means that check is
# not testable here, and no live command runs for it.

def _resolve(value):
    """Call a callable probe, pass a plain value through."""
    return value() if callable(value) else value


def _run(cmd: list[str]) -> str | None:
    """Run a read-only system command, None when it is missing or
    fails. Never raises: an untestable check is SKIPPED, not a
    crash."""
    if shutil.which(cmd[0]) is None:
        return None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


def _live_probes() -> dict:
    """Live probes: read-only commands and files on this machine."""
    randr = _run(["xrandr", "--query"])
    if randr is None:
        randr = _run(["wlr-randr"])
    disk = None
    try:
        disk = shutil.disk_usage("/").free
    except OSError:
        disk = None
    route = False
    try:
        route_text = Path("/proc/net/route").read_text(encoding="utf-8")
        route = any(
            line.split("\t")[1] == "00000000"
            for line in route_text.splitlines()[1:]
            if "\t" in line and len(line.split("\t")) > 1
        )
    except OSError:
        route = False
    return {
        "arecord": _run(["arecord", "-l"]),
        "aplay": _run(["aplay", "-l"]),
        "randr": randr,
        "throttled": _run(["vcgencmd", "get_throttled"]),
        "disk": disk,
        "network": route,
    }


def _probe(probes: dict | None, live: dict, key: str):
    """One probe value: from the injected dict when given, else from
    the live probes. Returns (present, value)."""
    if probes is not None:
        if key not in probes:
            return False, None
        try:
            return True, _resolve(probes[key])
        except Exception:  # noqa: BLE001 - a bad probe is untestable
            return False, None
    return True, live.get(key)


# --- Wiring-fault hints ---------------------------------------------------
# observations: {
#   "button_samples": {pin: [is_pressed, ...]},
#   "led_boot": {pin: True/False at boot},
#   "led_lit": {asked_pin: lit_pin},
#   "kill": {"pressed": bool, "frozen": bool},
# }

def _pin_name(pin: int) -> str:
    part_id = _INPUT_NAME_BY_PIN.get(pin) or _LED_NAME_BY_PIN.get(pin)
    return f"{part_id} (GPIO{pin})" if part_id else f"GPIO{pin}"


def wiring_hints(observations: dict) -> list[str]:
    """Plain-English wiring faults from raw observations. Each hint
    names the part and the pin, and says what is probably wrong."""
    hints: list[str] = []
    samples = observations.get("button_samples") or {}
    for pin, readings in samples.items():
        readings = list(readings)
        if not readings:
            continue
        # LANG_SW is a toggle switch, not a momentary button: closed
        # (pressed, ZH) all the time is a normal position, and open
        # (released, EN) all the time is the other normal position.
        # Neither is a wiring fault, so it gets no hint either way.
        if pin == LANG_TOGGLE:
            continue
        if all(readings):
            hints.append(
                f"{_pin_name(pin)} reads pressed all the time: check for "
                "a short to ground or a stuck button."
            )
        elif not any(readings):
            hints.append(
                f"{_pin_name(pin)} never read LOW when pressed: check the "
                "button wiring and its ground, then press again."
            )
    changing = {
        pin: readings for pin, readings in samples.items()
        if readings and any(readings) and not all(readings)
    }
    pins = sorted(changing)
    for i, pin_a in enumerate(pins):
        for pin_b in pins[i + 1:]:
            if list(changing[pin_a]) == list(changing[pin_b]):
                hints.append(
                    f"{_pin_name(pin_a)} and {_pin_name(pin_b)} changed "
                    "together: likely a shared wire or a short between "
                    f"GPIO{pin_a} and GPIO{pin_b}."
                )
    for pin, on in (observations.get("led_boot") or {}).items():
        if on:
            hints.append(
                f"{_pin_name(pin)} on at boot, gate pull-down missing?"
            )
    for asked, lit in (observations.get("led_lit") or {}).items():
        if lit != asked:
            hints.append(
                f"Asked for {_pin_name(asked)} but GPIO{lit} lit: the "
                "MOSFET gate wires are swapped, check the gate wiring "
                "for those two channels."
            )
    kill = observations.get("kill") or {}
    if "pressed" in kill and "frozen" in kill:
        if bool(kill["pressed"]) == bool(kill["frozen"]):
            hints.append(
                "Kill switch reads inverted: is_pressed and is_frozen "
                "disagree with the NC wiring. LOW is normal, HIGH is "
                "frozen, and is_frozen is not is_pressed. Check the NC "
                "contact and the pull-up."
            )
    return hints


# --- Self-test -----------------------------------------------------------

def _sample_backend(backend, sample_seconds: float) -> dict[int, list[bool]]:
    """Sample every input pin on a backend that exposes its devices
    (FakeGPIO). Returns {pin: [is_pressed, ...]}. Empty when the
    backend cannot be sampled: live pin reads need a sampling
    backend, and a RealGPIO has none here."""
    devices = getattr(backend, "devices", None)
    if not devices:
        return {}
    readings: dict[int, list[bool]] = {pin: [] for _id, pin in _INPUT_PARTS}
    steps = 5
    for _ in range(steps):
        for _id, pin in _INPUT_PARTS:
            device = devices.get(pin)
            readings[pin].append(bool(device.is_pressed) if device else False)
        time.sleep(sample_seconds / steps)
    return readings


def self_test(backend=None, probes: dict | None = None,
              sample_seconds: float = 0.5) -> list[dict]:
    """Self-test every part in PARTS order. Returns one dict per part:
    {id, status, reason, cause, fix}. Probes are injectable so tests
    can fake every check without hardware. A part that cannot be
    tested here is SKIPPED, never a fake PASS."""
    live = _live_probes() if probes is None else {}
    samples: dict[int, list[bool]] = {}
    _present, samples_probe = _probe(probes, live, "button_samples")
    if samples_probe:
        samples = {pin: list(readings)
                   for pin, readings in dict(samples_probe).items()}
    elif backend is not None:
        samples = _sample_backend(backend, sample_seconds)
    _present, led_boot = _probe(probes, live, "led_boot")
    led_boot = dict(led_boot) if led_boot else {}
    _present, led_lit = _probe(probes, live, "led_lit")
    led_lit = dict(led_lit) if led_lit else {}
    _present, kill_probe = _probe(probes, live, "kill")
    kill_probe = dict(kill_probe) if kill_probe else {}
    if backend is not None and not kill_probe:
        kill_device = getattr(backend, "devices", {}).get(KILL_SWITCH)
        if kill_device is not None:
            kill_probe = {"pressed": bool(kill_device.is_pressed),
                          "frozen": bool(backend.is_frozen())}

    observations = {
        "button_samples": samples,
        "led_boot": led_boot,
        "led_lit": led_lit,
        "kill": kill_probe,
    }
    hints = wiring_hints(observations)
    shared_hint = next(
        (h for h in hints if "changed together" in h), "")

    results: list[dict] = []
    for part in PARTS:
        part_id, kind = part["id"], part["kind"]
        pin = part.get("pin")
        if part_id == "LANG_SW":
            # Toggle switch, not a momentary button: it stays closed
            # (ZH) or open (EN) for as long as it is left there, so
            # "pressed all the time" and "never pressed" are both
            # normal positions, never a fault. Report the position.
            readings = samples.get(pin)
            if readings is None:
                results.append(_skipped(
                    part_id,
                    "no language toggle reading (flip the toggle during a bench check)"))
            elif any(readings):
                results.append(_result(
                    part_id, "PASS",
                    "LANG_SW readable: closed, language ZH"))
            else:
                results.append(_result(
                    part_id, "PASS",
                    "LANG_SW readable: open, language EN"))
        elif kind == "button" and part_id != "KILL_SW":
            readings = samples.get(pin)
            if readings is None:
                results.append(_skipped(
                    part_id,
                    "no button samples (press the button during a bench check)"))
            elif not any(readings):
                results.append(_result(
                    part_id, "FAIL",
                    f"{part_id} (GPIO{pin}) never read LOW when pressed",
                    "button not wired, ground open, or the press did not register",
                    "check the button wiring and its ground, press firmly, then re-run"))
            elif all(readings):
                results.append(_result(
                    part_id, "FAIL",
                    f"{part_id} (GPIO{pin}) reads pressed all the time",
                    "short to ground or a stuck button",
                    "check for a short to ground and free the button, then re-run"))
            else:
                cause = shared_hint
                results.append(_result(
                    part_id, "PASS",
                    f"{part_id} pressed and released during the check",
                    cause,
                    "check the shared wire, then re-run" if cause else ""))
        elif part_id == "KILL_SW":
            if "pressed" not in kill_probe or "frozen" not in kill_probe:
                results.append(_skipped(
                    part_id,
                    "no kill switch reading (needs a Pi or a kill probe)"))
            elif bool(kill_probe.get("pressed")) == bool(kill_probe.get("frozen")):
                results.append(_result(
                    part_id, "FAIL",
                    "KILL_SW reads inverted: is_pressed and is_frozen disagree",
                    "is_frozen is not is_pressed; NC wiring is inverted or the pull-up is wrong",
                    "check the NC contact: LOW is normal, HIGH is frozen, then re-run"))
            elif kill_probe.get("frozen"):
                results.append(_result(
                    part_id, "FAIL",
                    f"KILL_SW (GPIO{pin}) reads frozen at rest",
                    "switch latched, or the NC wire is broken (a broken wire reads HIGH and freezes, fail safe)",
                    "unlatch the kill switch; if it stays frozen, check the NC wiring with a meter"))
            else:
                results.append(_result(
                    part_id, "PASS",
                    "KILL_SW armed: LOW normal, is_frozen False"))
        elif kind == "led":
            led_name = _LED_NAME_BY_PIN[pin]
            if led_name in config.DEAD_LEDS:
                results.append(_skipped(
                    part_id, f"marked dead in SI_DEAD_LED ({led_name})"))
            elif pin in led_boot and led_boot[pin]:
                results.append(_result(
                    part_id, "FAIL",
                    f"{part_id} (GPIO{pin}) on at boot, gate pull-down missing?",
                    "10k gate pull-down resistor missing or the MOSFET gate is floating",
                    "fit a 10k ohm pull-down from the gate to GND, then re-run"))
            elif pin in led_lit and led_lit[pin] != pin:
                lit = led_lit[pin]
                results.append(_result(
                    part_id, "FAIL",
                    f"{part_id} (GPIO{pin}) lit the wrong channel: GPIO{lit} lit instead",
                    "MOSFET gate wires swapped between channels",
                    "check the gate wiring for the two channels, then re-run"))
            elif pin in led_lit:
                results.append(_result(
                    part_id, "PASS",
                    f"{part_id} lit on its own channel"))
            elif pin in led_boot:
                results.append(_result(
                    part_id, "PASS",
                    f"{part_id} off at boot"))
            else:
                results.append(_skipped(
                    part_id,
                    "no boot LED reading (needs a Pi at boot)"))
        elif part_id == "SCREEN_MINI":
            _present, randr = _probe(probes, live, "randr")
            if randr is None:
                results.append(_skipped(
                    part_id, "no xrandr or wlr-randr output"))
            elif "HDMI-A-1" not in randr:
                results.append(_result(
                    part_id, "FAIL",
                    "SCREEN_MINI not detected on HDMI-A-1",
                    "mini screen not plugged in, no power, or the wrong HDMI port",
                    "plug the 7 inch panel into HDMI-A-1 (HDMI0, nearest the USB-C port) and reboot, then re-run"))
            elif "1024x600" not in randr:
                results.append(_result(
                    part_id, "FAIL",
                    "SCREEN_MINI on HDMI-A-1 is not 1024x600",
                    "wrong mode on the mini output",
                    "set HDMI-A-1 to 1024x600 in the Pi display settings, then re-run"))
            else:
                results.append(_result(
                    part_id, "PASS",
                    "SCREEN_MINI on HDMI-A-1 at 1024x600"))
        elif part_id == "SCREEN_MONITOR":
            _present, randr = _probe(probes, live, "randr")
            if randr is None:
                results.append(_skipped(
                    part_id, "no xrandr or wlr-randr output"))
            elif "HDMI-A-2" not in randr:
                results.append(_result(
                    part_id, "FAIL",
                    "SCREEN_MONITOR not detected on HDMI-A-2",
                    "monitor not plugged in, no power, or the wrong HDMI port",
                    "plug the monitor into HDMI-A-2 (HDMI1) with its own power brick, then re-run"))
            else:
                results.append(_result(
                    part_id, "PASS",
                    "SCREEN_MONITOR detected on HDMI-A-2"))
        elif part_id == "MIC":
            if config.NO_MIC:
                results.append(_skipped(part_id, "SI_NO_MIC=1, mic disabled"))
                continue
            _present, arecord = _probe(probes, live, "arecord")
            if arecord is None:
                results.append(_skipped(part_id, "arecord not found"))
            elif "usb" not in arecord.lower():
                results.append(_result(
                    part_id, "FAIL",
                    "MIC not listed in arecord -l",
                    "USB mic not plugged in or not recognised",
                    "plug in the USB mic, check lsusb, then re-run"))
            else:
                results.append(_result(
                    part_id, "PASS", "USB mic listed in arecord -l"))
        elif part_id == "SOUNDBAR":
            _present, aplay = _probe(probes, live, "aplay")
            if aplay is None:
                results.append(_skipped(part_id, "aplay not found"))
            elif "usb" not in aplay.lower():
                results.append(_result(
                    part_id, "FAIL",
                    "SOUNDBAR not listed in aplay -l",
                    "USB soundbar not plugged in or not recognised",
                    "plug in the USB soundbar, check lsusb, then re-run"))
            else:
                results.append(_result(
                    part_id, "PASS", "USB soundbar listed in aplay -l"))
        elif part_id == "PI_POWER":
            _present, throttled = _probe(probes, live, "throttled")
            if throttled is None:
                results.append(_skipped(part_id, "vcgencmd not found"))
            else:
                match = re.search(r"throttled=(0x[0-9a-fA-F]+)", throttled)
                if match is None:
                    results.append(_skipped(
                        part_id, "could not parse vcgencmd output"))
                elif match.group(1) == "0x0":
                    results.append(_result(
                        part_id, "PASS", "throttled=0x0, no undervoltage"))
                else:
                    results.append(_result(
                        part_id, "FAIL",
                        f"PI_POWER throttled: {match.group(1)}",
                        "undervoltage or thermal throttling",
                        "use the official 27W 5V/5A supply, check the USB-C cable, then re-run"))
        elif part_id == "SD_CARD":
            _present, disk = _probe(probes, live, "disk")
            if disk is None:
                results.append(_skipped(part_id, "no disk reading"))
            else:
                free_bytes = disk["free_bytes"] if isinstance(disk, dict) else disk
                free_gb = float(free_bytes) / 1_000_000_000
                if free_gb < 1:
                    results.append(_result(
                        part_id, "FAIL",
                        f"SD_CARD less than 1 GB free ({free_gb:.2f} GB)",
                        "card nearly full",
                        "free space or reflash a larger card, then re-run"))
                else:
                    results.append(_result(
                        part_id, "PASS",
                        f"SD_CARD {free_gb:.1f} GB free"))
        elif part_id == "NETWORK":
            _present, network = _probe(probes, live, "network")
            if network is None:
                results.append(_skipped(part_id, "no network check"))
            elif network:
                results.append(_result(
                    part_id, "PASS", "default route present"))
            else:
                results.append(_result(
                    part_id, "FAIL",
                    "NETWORK unreachable: no default route",
                    "no wifi or Ethernet route",
                    "check the wifi or Ethernet cable, then re-run"))
    return results


# --- Failure log ---------------------------------------------------------

def log_part_failure(part_id: str, reason: str, fix: str,
                     path: Path | str | None = None) -> Path:
    """Append one JSON line per failure: timestamp, part id, reason,
    fix. Default path is config.PART_FAILURES_LOG (vault log dir,
    overridable with SI_PART_FAILURES_LOG). Never a laptop path."""
    log_path = Path(path) if path is not None else config.PART_FAILURES_LOG
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "part_id": part_id,
        "reason": reason,
        "fix": fix,
    }
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return log_path


def log_failures(results: list[dict], path: Path | str | None = None) -> int:
    """Log every FAIL row in results. Returns how many were logged."""
    count = 0
    for row in results:
        if row["status"] == "FAIL":
            log_part_failure(row["id"], row["reason"], row["fix"], path)
            count += 1
    return count


# --- Table and JSON ------------------------------------------------------

def _sort_key(row: dict) -> int:
    """Failures first, then skipped, then passes."""
    return {"FAIL": 0, "SKIPPED": 1, "PASS": 2}[row["status"]]


def format_table(results: list[dict]) -> str:
    """One line per part: part ID, status, reason, fix. Failures
    first. Every FAIL row carries its fix on the same line, as
    "Fix: <fix>", so bringup.sh never prints a bare FAIL."""
    rows = sorted(results, key=_sort_key)
    lines = ["part ID          status   reason",
             "---------------  -------  ------"]
    for row in rows:
        fix = f"Fix: {row['fix']}" if row["status"] == "FAIL" else "-"
        lines.append(
            f"{row['id']:<16} {row['status']:<8} {row['reason']}  {fix}")
    fails = sum(1 for row in results if row["status"] == "FAIL")
    skipped = sum(1 for row in results if row["status"] == "SKIPPED")
    passed = sum(1 for row in results if row["status"] == "PASS")
    lines.append(f"parts: {fails} failed, {skipped} skipped, {passed} passed")
    return "\n".join(lines)


def parts_json(results: list[dict]) -> str:
    """The same table as JSON, for the bridge endpoint and --json."""
    return json.dumps({"parts": results}, indent=2)


# --- Live watch ----------------------------------------------------------

def live_states(backend) -> list[tuple[str, str]]:
    """One snapshot of live input and LED state. No verdicts: this
    only reports what the pins read right now, never a PASS."""
    states: list[tuple[str, str]] = []
    devices = getattr(backend, "devices", None) or {}
    for part_id, pin in _INPUT_PARTS:
        if part_id == "KILL_SW":
            frozen = bool(backend.is_frozen())
            states.append((part_id, "FROZEN" if frozen else "normal"))
            continue
        device = devices.get(pin)
        pressed = bool(device.is_pressed) if device is not None else False
        states.append((part_id, "pressed" if pressed else "released"))
    leds = getattr(backend, "leds", None) or {}
    for part_id, pin in _LED_PARTS:
        on = leds.get(pin)
        if on is None:
            on = False
        states.append((part_id, "on" if on else "off"))
    return states


def watch(backend, iterations: int | None = None, interval: float = 0.2,
          print_fn=print, sleep_fn=time.sleep) -> None:
    """Show live state of every input about 5 times a second.
    Pressing a button flips its tile, flipping the kill switch
    flips it. No PASS verdicts: live state only. iterations bounds
    the loop for tests; None runs until interrupted."""
    for part_id, pin in _INPUT_PARTS:
        button = backend.make_button(pin)
        if part_id == "KILL_SW":
            backend.watch_kill(button)
    for _part_id, pin in _LED_PARTS:
        backend.make_led(pin)
    count = 0
    while iterations is None or count < iterations:
        lines = [f"{part_id:<16} {state}"
                 for part_id, state in live_states(backend)]
        print_fn("\n".join(lines))
        count += 1
        if iterations is None or count < iterations:
            sleep_fn(interval)


# --- CLI -----------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="SI Console parts self-test, table, JSON and live watch.")
    parser.add_argument("--table", action="store_true",
                        help="print the parts table once (default)")
    parser.add_argument("--json", action="store_true",
                        help="print the parts table as JSON")
    parser.add_argument("--watch", action="store_true",
                        help="show live input state, about 5 times a second")
    parser.add_argument("--fake", action="store_true",
                        help="use FakeGPIO, no Pi (tests and laptop)")
    parser.add_argument("--iterations", type=int, default=None,
                        help="watch iterations, then stop (tests)")
    args = parser.parse_args(argv)
    if args.watch:
        try:
            from si_console.gpio_layer import FakeGPIO, RealGPIO
            backend = FakeGPIO() if args.fake else RealGPIO()
        except Exception as exc:  # noqa: BLE001 - no backend, no watch
            print(f"parts watch: could not open the GPIO backend: {exc}",
                  file=sys.stderr)
            return 1
        try:
            watch(backend, iterations=args.iterations)
        except KeyboardInterrupt:
            pass
        return 0
    results = self_test()
    if args.json:
        print(parts_json(results))
    else:
        print(format_table(results))
    return 0 if all(row["status"] != "FAIL" for row in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
