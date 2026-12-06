#!/usr/bin/env python3
"""Set the GPIO LEDs to a safe state when the bridge stops.

Called by bridge.service ExecStopPost. All LEDs off, except the red
button LED solid on when state.json says the console was frozen
(kill_active or resume_required): docs/GPIO_PIN_MAP.md requires that
pattern to survive a bridge death, and the old one-liner always
turned everything off, losing the kill signal. Best effort: any
failure (no gpiozero, no Pi, no state file) prints to stderr and
exits 0, so a stop never fails because of this script.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    try:
        from si_console import config
        from si_console.gpio_map import BUTTON_LEDS, STATUS_LEDS

        state: dict = {}
        if Path(config.STATE_PATH).is_file():
            try:
                state = json.loads(Path(config.STATE_PATH).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
        frozen = bool(state.get("kill_active") or state.get("resume_required"))

        from gpiozero import LED

        leds = {}
        for name, pin in {**STATUS_LEDS, **BUTTON_LEDS}.items():
            led = LED(pin)
            leds[name] = led
            led.off()
        if frozen:
            leds["red button"].on()
        for led in leds.values():
            led.close()
    except Exception as exc:  # noqa: BLE001 - best effort, never fail the stop
        print(f"gpio_safe_state: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
