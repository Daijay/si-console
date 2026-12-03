# Dec 8 bench checks (real Pi, real parts)

Run on the Raspberry Pi 5 with the trimmed booth build before the Dec 9 demo. Nothing in this file has run on a real Pi yet: every check below is unproven until it passes on the bench. Do the blocks-demo checks first; nice-to-have checks only after those pass.

Conventions: `code/` is the repo's `code/` folder on the Pi. `SI_GPIO_ENABLED=1` in `code/.env`. Every check that touches pins runs with the bridge stopped, so nothing else owns the pins.

## 1. Pi and OS (blocks-demo)

- [ ] Pi 5 boots from the 128 GB SanDisk Extreme card (the 64 GB card in the kit is a blank spare). Blocks-demo.
- [ ] `vcgencmd get_throttled` returns `0x0` after boot (27W GaN PSU in the kit; official PSU is the spare). Blocks-demo.
- [ ] `python3 --version` is 3.11 (Bookworm). Pins were verified on 3.12.3 on a laptop, not on 3.11: if `pip install -r requirements.txt` fails on a pin, that blocks the install. Blocks-demo.
- [ ] Clock is synced (`timedatectl show -p NTPSynchronized` is `yes`); HTTPS fails on a wrong clock and the Pi has no RTC battery. Blocks-demo.
- [ ] `bash code/deploy/install_pi.sh` completes, then `bash code/deploy/install_pi.sh --enable` starts bridge + coordinator. The enable gate is `smoke --minimal`; the full smoke check is advisory and fails without provider keys. Blocks-demo.
- [ ] `python3 -c "import lgpio"` succeeds in the venv. Without it the bridge restart-loops the first time it touches a pin. Blocks-demo.

## 2. GPIO pins and buttons (blocks-demo)

Run `python3 -m si_console.gpio_test` on the Pi, breadboard first, solder later. It tests LEDs, then buttons, then the kill poll. `python3 -m si_console.gpio_test presses` runs the 100-press test (120 s timeout).

- [ ] Green approve, GPIO17 (physical pin 11), active low: press once, the test prints `green pressed: True`. Blocks-demo.
- [ ] Red reject, GPIO27 (physical pin 13), active low: press once, the test prints `red pressed: True`. Blocks-demo.
- [ ] Kill switch, GPIO22 (physical pin 15), latching, normally closed: unpressed reads LOW (normal), pressed and latched reads HIGH (frozen). A broken wire also reads HIGH, which is fail-safe. Confirm with a multimeter before trusting code. Blocks-demo.
- [ ] Kill poll: press and release kill during the 10 s poll test; every change prints. A missed edge must not miss a kill. Blocks-demo.
- [ ] 100-press test: press green 100 times, count is exactly 100. If one press counts twice, raise `bounce_time` from 0.05 s to 0.1 s and test again. The test stops at the 120 s timeout instead of hanging. Blocks-demo.
- [ ] PTT button (GPIO23) and language toggle (GPIO24) are NOT wired in the trimmed build. `gpio_test` skips them unless `SI_PTT_ENABLED=1` / `SI_LANG_TOGGLE_ENABLED=1`. Do not wire them for the demo. Nice-to-have.

## 3. LEDs and MOSFETs (blocks-demo)

Six IRLZ44N logic-level N-channel MOSFETs, one per LED. Gate to GPIO, source to GND bus, drain to LED cathode. GPIO HIGH turns the LED on. The old ULN2003 array is gone; do not wire one. Pin numbers are unchanged from the old build.

- [ ] `test_leds`: each LED lights for 1 s in order: COORD GPIO5 (green, 150 ohm), AGENT 1 GPIO6 (white, 100 ohm), AGENT 2 GPIO13 (blue, 100 ohm), GUARD GPIO19 (yellow, 220 ohm), green button LED GPIO20, red button LED GPIO21. Blocks-demo.
- [ ] Measure each status LED current with a multimeter. Pass is 5 to 20 mA. Expected with the MOSFET drop (negligible): green about 18.7 mA, white and blue about 18.0 mA, yellow about 13.2 mA. All Vf values are assumed until measured. Blocks-demo.
- [ ] Button LEDs: confirm the delivered buttons have built-in resistors (no extra resistor) and measure the current before leaving them powered. Blocks-demo.
- [ ] No MOSFET is warm to the touch. A warm MOSFET means it is wired wrong or shorted: stop and check gate to GPIO, source to GND, drain to LED cathode, never drain to 5V. Blocks-demo.
- [ ] Kill behaviour on the LEDs: when kill is active, all 4 status LEDs are off and the red button LED is solid on. Green button LED glows when an approval is pending. Blocks-demo.
- [ ] Bridge-stop safe state: stop the bridge while frozen (`kill_active` in `state.json`), then check the LEDs: all off except the red button LED solid on. `deploy/gpio_safe_state.py` is called by `bridge.service` ExecStopPost. Blocks-demo.

## 4. Screens and kiosk (blocks-demo)

- [ ] Mini screen is the Waveshare 7 inch HDMI LCD (H), 1024x600. The old 5 inch 800x480 screen is not the demo screen; the PiShop 5 inch order arrives too late. Blocks-demo.
- [ ] Monitor window placement (H14, the exact Dec 8 check): with both screens on, run `bash code/deploy/install_pi.sh --kiosk --enable` and confirm by eye that the mini window fills only the 7 inch panel (0,0, size 1024x600) and the monitor window starts at x=1024 with no 224 px overlap onto the mini. `kiosk-monitor.service` sets `SI_KIOSK_POSITION=1024,0`; if the Pi's display settings put the mini on the right instead of the left, the monitor position is wrong and must be set in `/etc/default/si-kiosk-monitor`. Blocks-demo.
- [ ] Wayland vs X11 (H14): Pi 5 Bookworm defaults to Wayland (labwc); both kiosk units assume `DISPLAY=:0` (X11). Check which session the Pi actually runs (`echo $XDG_SESSION_TYPE` in the desktop session). If it is Wayland, set `SI_KIOSK_OZONE_PLATFORM=wayland` and `WAYLAND_DISPLAY` in the per-screen env file (`/etc/default/si-kiosk-mini`, `/etc/default/si-kiosk-monitor`), or switch the Pi to X11 with `raspi-config`. Do not assume: confirm the session, then confirm both windows appear. Blocks-demo.
- [ ] Chromium is installed (`command -v chromium`) and `kiosk.sh` waits for the bridge (up to 60 s) before opening the page. If the bridge never answers, the kiosk refuses to start instead of painting a connection error. Blocks-demo.
- [ ] Mini shows the bridge root page (`http://127.0.0.1:8001/`), monitor shows `/ui/monitor.html`, each in its own Chromium profile. Blocks-demo.

## 5. Audio and voice (nice-to-have: the demo runs on typed intake)

Voice is deferred, not cancelled: the demo does not need it. Do these only after the blocks-demo checks pass.

- [ ] `arecord -l` lists the USB mic. Pin its card in `.env` as `SI_STT_MIC`, for example `plughw:1,0`. `default` may be HDMI, not the USB mic. Nice-to-have.
- [ ] `arecord` exists (`alsa-utils`, installed by `install_pi.sh`). Nice-to-have.
- [ ] faster-whisper is NOT in `requirements.txt` on purpose: the bench test picks the STT model first. Do not install it blindly. The first PTT press downloads the model (base is about 140 MB); the code now refuses the download with under 500 MB free and reports VOICE OFF. Pre-download the picked model on the Pi before the demo so the first press is not a download. Nice-to-have.
- [ ] Bench the STT model before pinning `SI_STT_MODEL`: `base` is a default, not a bench result. SenseVoice Small is the first model to bench. Nice-to-have.
- [ ] Hold-to-record works end to end only if a PTT button is wired and `SI_PTT_ENABLED=1`. It is not wired in the trimmed build. Nice-to-have.

## 6. Services (blocks-demo)

- [ ] `systemctl status bridge.service coordinator.service` both active after `--enable`. Blocks-demo.
- [ ] Bridge API answers: `/api/health`, `/api/ui/health`, `/api/ui/state`, `/`, `/ui/monitor.html` all 200 on port 8001. Blocks-demo.
- [ ] Daily scheduler runs: the 11:00 briefing job (`daily_summary`) is registered when the bridge starts (bridge lifespan starts it). Check the bridge log, not just the process list. Nice-to-have.
- [ ] Coordinator panes B and C: `coordinator-b.service` and `coordinator-c.service` exist and render, but are NOT enabled by default. Start them deliberately only if the arena demo needs panes B and C; all three share one vault and one `.env`. Nice-to-have.
- [ ] Kill-switch poll freezes the console within 300 ms and lights the red-button LED with status LEDs off. Blocks-demo.

## 7. Demo flow (blocks-demo)

- [ ] Typed intake queues a task on a fresh vault (`intake.submit("buy XLK")` returns a `typed-...` task id). Blocks-demo.
- [ ] Green press approves, red press rejects, kill freezes (bridge returns 423 for working tasks while frozen). Blocks-demo.
- [ ] External-agent claim flow: unproven with a real agent. The bridge API (token, rate limit, claim/release, kill = 423) behaves in tests only. Try one real external-agent claim before the demo if time allows. Nice-to-have.

## Still unproven without the physical parts

- Every check above: nothing has run on a real Pi yet, including the GPIO layer, the MOSFET wiring, the screen placement, the mic, and Chromium under Wayland/X11.
- Resistor currents and LED forward voltages: all Vf values are assumed until measured on the bench.
- STT model choice and first-press download behaviour on the Pi's disk and network.
- The external-agent dispatch flow with a real agent.
- Python 3.11 on the Pi vs 3.12.3 where the pins were verified.
