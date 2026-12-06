# Assembly day runbook (Sunday Dec 6)

Work top to bottom, in this order. Do not skip ahead: a failed step
blocks the steps after it. Every step lists what to do, what you
should see, and what to do if it fails. Nothing in this file has run
on a real Pi yet. Steps marked UNVERIFIED have no verified result on
real hardware; treat them as checks to run, not as facts.

Branch: `feat/assembly-bringup`, commit `065539b`. Pin numbers in this
file are quoted from `code/si_console/gpio_map.py`, the single source
of truth. Do not rewire from memory. Do not check out
`feat/dec9-readiness` for this runbook: that branch has no
`bringup.sh`, no `parts.py`, and no fault locator.

Conventions: `code/` is the repo's `code/` folder on the Pi.
`SI_GPIO_ENABLED=1` in `code/.env`. Every check that touches pins
runs with the bridge stopped, so nothing else owns the pins.

## 0. Prep to do tonight (Saturday Dec 5)

### 0.1 Flash the card

- What to do: with Raspberry Pi Imager, flash Raspberry Pi OS
  Bookworm 64-bit onto the 128 GB SanDisk Extreme card. In the
  Imager settings (gear icon), set the hostname, a user and password,
  enable SSH, and preset the wifi SSID and password. Use the 64 GB
  card only as a blank spare.
- Expected output: Imager reports the write and verify as complete.
  The Pi boots to a login prompt or desktop on first power-on, and
  `ssh <user>@<hostname>.local` connects.
- If this fails, do this: reflash the same card once. If it still
  fails, flash the spare 64 GB card and keep the 128 GB card aside
  as the suspect, do not keep retrying the same card.

### 0.2 Clone the repo and copy .env

- What to do: on the Pi, clone the repo and check out
  `feat/assembly-bringup` at `065539b` (`git log --oneline -1` must
  show it). Copy `.env` from the laptop to `code/.env`
  (`scp <laptop>/code/.env <user>@<pi>:<code>/.env`), then
  `chmod 600 code/.env`. Fill in DeepSeek, GLM, Bailian and Bocha
  keys if you have them; no key, no model, the console still boots
  and the sim still runs.
- Expected output: `git log --oneline -1` shows `065539b Loop 2:
  degraded modes surface in the UI snapshot`. `ls -l code/.env` shows `-rw-------`.
- If this fails, do this: if the clone fails, check the Pi has
  network (`ping -c 3 8.8.8.8`) and try again. If `.env` is missing
  keys, continue anyway; the installer and the minimal smoke check
  do not need provider keys.

### 0.3 Install without enabling services yet

- What to do: run `bash code/deploy/install_pi.sh` with no flags.
  Do not pass `--enable` yet. This installs system packages
  (python3-venv, python3-lgpio, alsa-utils, curl, chromium), builds
  the venv with `--system-site-packages`, installs Python deps,
  creates the vault folders, checks `.env`, checks the clock, and
  renders the systemd units. It runs the free smoke check at the
  end.
- Expected output: the installer ends with the "Done. Next:" lines.
  `smoke --minimal` passes. The full smoke check may warn about
  provider keys or tiers; that is advisory and does not block the
  demo.
- If this fails, do this: read the error, it names the missing
  piece. If `lgpio` is not importable in the venv with
  `SI_GPIO_ENABLED=1`, the installer fails hard on purpose; install
  `python3-lgpio` (`sudo apt install -y python3-lgpio`) and rerun.
  If the clock is not synced, run `sudo timedatectl set-ntp true`
  and wait a minute; HTTPS fails on a wrong clock and the Pi has no
  RTC battery.

## 1. Power and boot

### 1.1 Power supply

- What to do: power the Pi from the official Raspberry Pi 27W
  5V/5A USB-C supply. (The RasTech kit GaN supply is the one in
  hand; the official supply is the spare. If you boot on the GaN
  supply, run the check in 1.2 and swap to the official supply at
  the first sign of undervoltage.) Plug in both USB audio devices
  and both screens before checking again in step 7.
- Expected output: the Pi boots, the red power LED stays solid, and
  the green activity LED blinks during boot.
- If this fails, do this: if the Pi does not boot or the red LED
  blinks, swap to the official 27W supply and a known-good USB-C
  cable, then reboot. Do not boot the demo on a phone charger: a
  non-5V/5A supply caps USB at 600 mA instead of 1.6 A.

### 1.2 Throttled check

- What to do: after boot, run `vcgencmd get_throttled` and
  `vcgencmd measure_temp`.
- Expected output: `throttled=0x0`. Temperature well under 80C with
  the Active Cooler fitted (about 45-58C in one secondary source,
  UNVERIFIED on this build).
- If this fails, do this: any nonzero `throttled` value means
  undervoltage or thermal throttling has happened. Switch to the
  official 27W supply first, check the cooler fan is spinning and
  seated, then reboot and recheck. Do not proceed to the screen or
  GPIO steps on a throttled Pi; the failures later will look like
  software bugs.

## 2. Screens

### 2.1 Connect before boot

- What to do: connect HDMI-A-1 (HDMI0, the Pi port nearest the
  USB-C power port) to the Waveshare 7 inch 1024x600 panel, and
  HDMI-A-2 (HDMI1) to the MSI portable monitor, before boot. The
  mini is the leftmost display; the monitor starts at x=1024.
  Power the MSI monitor from its own brick, never from the Pi.
- Expected output: both screens light on boot and show the desktop.
- If this fails, do this: if a screen stays dark, reseat its micro
  HDMI cable and check the monitor has its own power. If only one
  screen shows, check the Pi display settings for the missing
  output before touching any kiosk config.

### 2.2 Pick X11 or Wayland, then confirm the session

- What to do: Bookworm defaults to Wayland (labwc). Dual-screen
  Chromium placement is the top risk: no verified two-Chromium
  on-labwc recipe exists, and Wayland clients cannot set their own
  window position. The reported working route is X11: run
  `sudo raspi-config`, Advanced, Wayland, W1 X11, then reboot.
  Then run `echo $XDG_SESSION_TYPE` in the desktop session.
- Expected output: `x11`. (UNVERIFIED: the exact two-profile X11
  autostart on Bookworm Pi 5 with these screens, and whether two
  Chromium instances need separate `--user-data-dir` profiles.)
- If this fails, do this: if the session still reports `wayland`,
  rerun raspi-config and confirm the reboot happened. If X11 breaks
  something you need (Raspberry Pi Connect needs Wayland and does
  not work with X11), fall back to the labwc title-rule route in
  the research notes and test it with two dummy pages before
  trusting it; do not mix the two routes.

### 2.3 Confirm the layout

- What to do: on X11 run `xrandr`; on Wayland run `wlr-randr`.
  Run these from a terminal on the desktop, not over plain SSH:
  over SSH with no DISPLAY set, `xrandr` prints "Can't open
  display" and proves nothing. Confirm the mini is 1024x600 at
  0,0 and the monitor is at 1024,0. On Wayland the layout command is
  `wlr-randr --output HDMI-A-1 --mode 1024x600@60 --pos 0,0`.
  Do not use old `hdmi_group` / `hdmi_mode` / `hdmi_cvt` in
  config.txt; on Bookworm KMS they do not work. If the panel needs
  a mode line at all, it goes in `/boot/firmware/cmdline.txt` as
  `video=HDMI-A-1:1024x600M@60` (UNVERIFIED whether this exact
  panel needs it). Disable screen blanking in raspi-config,
  Display Options, Screen Blanking, No.
- Expected output: `xrandr` / `wlr-randr` lists HDMI-A-1 at
  1024x600, position 0,0, and HDMI-A-2 at position 1024,0.
  (UNVERIFIED: the exact output text on this Pi; check the
  resolution and the positions, not the wording.)
- If this fails, do this: if the monitor window overlaps the mini
  by 224 px, the position is stale (the old x=800 value); the
  monitor position must be 1024,0 in
  `/etc/default/si-kiosk-monitor`. If the Pi arranges the mini on
  the right instead of the left, fix the arrangement in the Pi
  display settings first, then restart the kiosk units.

## 3. Wiring

Work breadboard first, solder later. Bridge stopped. Power off the
Pi while wiring, or at minimum keep the 5V rail disconnected until
each channel is checked. LEDs are never powered from a GPIO pin;
the 5V rail comes from Pi pins 2 and 4.

### 3.1 Buttons and kill switch (inputs, active low, internal pull-up)

| Control | GPIO | Physical pin | Ground |
| --- | --- | --- | --- |
| Green button, approve | GPIO17 | 11 | Pi pin 14 |
| Red button, reject | GPIO27 | 13 | Pi pin 20 |
| Kill switch, NC latching | GPIO22 | 15 | common GND bus |
| Push to talk | GPIO23 | 16 | common GND bus |
| EN/ZH toggle | GPIO24 | 18 | common GND bus |

- What to do: wire green to GPIO17, red to GPIO27, kill to
  GPIO22. The kill switch must use its NC (normally closed)
  contacts and must latch. PTT (GPIO23) and the language toggle
  (GPIO24) are OPTIONAL in the trimmed build: they are wired only
  when `SI_PTT_ENABLED=1` / `SI_LANG_TOGGLE_ENABLED=1` in
  `code/.env` (both are 0 by default). If they are not wired,
  leave them out; `bringup.sh` and `gpio_test` skip them instead
  of waiting for presses that can never come. If they are wired,
  wire PTT to GPIO23 and the toggle to GPIO24, each to the common
  GND bus, and set the matching flag to 1 before the GPIO smoke
  test in step 5.
  The common GND bus is fed from Pi GND pins 6, 9 and 14.
- Expected output: continuity from each button to its GPIO pin and
  to ground, checked with a multimeter before power-on. Kill
  closed at rest (continuity through the NC contacts), open when
  latched.
- If this fails, do this: if the kill reads open at rest, you are
  on the NO contacts; move to the NC pair. If a button shows no
  continuity, check the crimp and the ground pin before suspecting
  the Pi.

Kill logic, read this before testing: NC means LOW is normal and
HIGH is frozen. In gpiozero with pull-up, `is_pressed` is True
when normal, so `is_frozen` is NOT `is_pressed`. A broken wire
also reads HIGH, which is fail-safe. Confirm with a multimeter
before trusting code.

### 3.2 LEDs and MOSFETs (outputs)

| LED | GPIO | Physical pin | MOSFET channel | LED resistor |
| --- | --- | --- | --- | --- |
| COORD, green | GPIO5 | 29 | Ch1 | 150 ohm |
| AGENT 1, white | GPIO6 | 31 | Ch2 | 100 ohm |
| AGENT 2, blue | GPIO13 | 33 | Ch3 | 100 ohm |
| GUARD, yellow | GPIO19 | 35 | Ch4 | 220 ohm |
| Green button LED | GPIO20 | 38 | Ch5 | built into the button, no extra resistor |
| Red button LED | GPIO21 | 40 | Ch6 | built into the button, no extra resistor |

- What to do: one IRLZ44N logic-level N-channel MOSFET per LED.
  Per channel: GPIO pin, 220 ohm series resistor, MOSFET gate;
  10k ohm resistor from the gate to GND; MOSFET source to the
  GND bus; MOSFET drain to the LED cathode. Status LED path: 5V
  rail, LED resistor, LED anode (long leg), LED cathode (short
  leg), MOSFET drain, MOSFET source, GND bus. Button LED path:
  5V rail, button LED with its built-in resistor, MOSFET drain.
  See docs/GPIO_PIN_MAP.md, "Gate pull-downs", for why both
  resistors are there. GPIO HIGH turns the LED on. Four of the six
  MOSFET gates (GPIO13, 19, 20, 21) are in the GPIO 9-27 range
  that starts pull-down at boot; COORD (GPIO5) and AGENT 1 (GPIO6)
  are in the GPIO 0-8 range that starts pull-up, so their 10k
  pull-downs are what keep those two LEDs off at boot, not the
  boot pull direction.
- Expected output: each LED lights only when its GPIO is driven
  HIGH (checked in step 5). No MOSFET warm to the touch. Measured
  status LED current 5 to 20 mA each (expected about 18.7 mA
  green, 18.0 mA white and blue, 13.2 mA yellow; all forward
  voltages assumed until measured).
- If this fails, do this: if a MOSFET is warm, stop and power off:
  a warm MOSFET means it is wired wrong or shorted. Check gate
  to GPIO, source to GND, drain to LED cathode, never drain to
  5V. If an LED stays dark, check the resistor, the LED direction,
  the MOSFET wiring, and the 5V rail, in that order. If an LED is
  dim, check the resistor value and that the MOSFET source is on
  GND and the drain is on the LED cathode. If an LED lights at
  boot before any software runs, check the 10k ohm gate pull-down
  is actually fitted; a floating gate is the first suspect. This
  matters most for COORD (GPIO5) and AGENT 1 (GPIO6): GPIO 0-8
  start pull-up at boot, so those two gates are pulled UP, not
  down, until the 10k pull-down holds them low. Only GPIO13, 19,
  20 and 21 of the six LED gates are in the GPIO 9-27 range that
  starts pull-down. Do not trust the boot pull direction to keep
  any LED off; the 10k pull-down is what does that.

### 3.3 Grounds

- What to do: kill, PTT and EN/ZH grounds to the common GND bus;
  each MOSFET source to the same bus; green button ground to Pi
  pin 14, red button ground to Pi pin 20.
- Expected output: one continuous GND bus, fed from Pi GND pins 6,
  9 and 14, with no floating MOSFET source.
- If this fails, do this: a floating source is a wiring fault, not
  a software fault; recheck the bus feed before powering the LEDs.

## 4. Audio

Voice is deferred, not cancelled: the demo runs on typed intake.
Do this block after the blocks-demo checks pass, and only then.

### 4.1 List the devices

- What to do: run `arecord -l`, `aplay -l`, `lsusb` and
  `wpctl status`. The USB mic and the USB soundbar are two separate
  devices; setting one default does not set the other.
- Expected output: `arecord -l` lists the USB mic, `aplay -l`
  lists the USB soundbar, both after the Pi 5 HDMI cards 0 and 1.
  (UNVERIFIED for these exact mic and soundbar models; check
  `lsusb` and `aplay -l` on the bench.)
- If this fails, do this: if a device is missing, reseat its USB
  cable, try another USB port, and rerun `lsusb`. If it never
  appears, it is not USB Audio Class compliant or it is faulty;
  use the fallback mic and move on, voice is not on the demo path.

### 4.2 Set sink and source separately

- What to do: as the desktop user (PipeWire runs per user), run
  `wpctl set-default` for the sink (soundbar) and separately for
  the source (mic). Address devices by card short name, not by
  number; numbers change when USB devices are plugged in.
  Set volumes with `wpctl set-volume @DEFAULT_AUDIO_SINK@ 80%`
  and the source to 70-100%.
- Expected output: `wpctl status` shows the USB soundbar as the
  default sink and the USB mic as the default source.
- If this fails, do this: if `wpctl` shows HDMI as the default
  after a replug, set the defaults again; WirePlumber saves the
  choice in `~/.local/state/wireplumber/default-nodes` and it
  should survive reboot, but an unplug falls back to HDMI. Do not
  use raspi-config audio on Desktop; it is blocked while PipeWire
  is in use.

### 4.3 3 second record and playback test

- What to do: record 3 seconds at 16 kHz mono with
  `arecord -D default -f S16_LE -r 16000 -c 1 -d 3 test.wav`
  (the same device `bringup.sh` uses; `default` is the PipeWire
  source default once step 4.2 is done), then play it back with
  `aplay test.wav`. If `default` records silence or HDMI audio,
  use the USB mic card from step 4.1 instead
  (`arecord -D plughw:1,0 ...`, card number from `arecord -l`).
  (Or `pw-record` 3 seconds and `pw-play` it back.)
- Expected output: `test.wav` is about 96 kB, and playback is your
  own voice, clear, from the soundbar, not from HDMI.
- If this fails, do this: if playback comes from HDMI, the sink
  default is wrong; redo step 4.2. If the recording is silent,
  check the source default and the capture volume (`alsamixer`,
  F6 card, F4 capture). If an ALSA-direct app plays on HDMI
  (card 0) while PipeWire apps work, install `pipewire-alsa`,
  reboot, and repeat.

## 5. GPIO smoke

- What to do: with the bridge stopped, run
  `bash code/deploy/bringup.sh` from the repo root (the folder
  that holds `code/`; do not run it from inside `code/`). It
  lights each of the 6 LEDs one by one and asks you to confirm
  each, then waits for green, red and kill presses and confirms
  each pin reads right. It waits for PTT and language presses
  only when they are wired and enabled (`SI_PTT_ENABLED=1` /
  `SI_LANG_TOGGLE_ENABLED=1`); otherwise it skips them, it does
  not wait 60 seconds for a button that is not there. Fallback if
  bringup.sh is unavailable: `.venv/bin/python -m
  si_console.gpio_test` from `code/`. It runs LEDs, then buttons, then a 10 second kill poll,
  in order.
  `.venv/bin/python -m si_console.gpio_test presses` runs the
  100-press test (120 s timeout).
- Expected output, LED test: `LED test. Each LED should light for
  1 second.` then one line per LED, in order COORD GPIO5, AGENT 1
  GPIO6, AGENT 2 GPIO13, GUARD GPIO19, green button GPIO20, red
  button GPIO21, each printed as `<name> GPIO<pin> on` while that
  LED lights for 1 second, then `LED test done. All LEDs off.`
- Expected output, button test: `green pressed: True (expect True)`
  after one green press, `red pressed: True (expect True)` after
  one red press, `kill frozen (HIGH): False (expect False when
  normal)` with the kill unlatched. PTT and language toggle print
  as skipped; they are not wired in this build.
- Expected output, kill poll: `start frozen: False (expect False)`,
  then `kill changed to frozen: True` when you latch the kill and
  `kill changed to frozen: False` when you release it, every change
  printed inside the 10 seconds. When kill is active, all 4 status
  LEDs are off and the red button LED is solid on.
- Expected output, 100-press test: `100 press test done. Count: 100
  (expect 100).`
- If this fails, do this: if an LED stays dark, follow step 3.2.
  If one press counts twice in the 100-press test, raise
  `bounce_time` from 0.05 s to 0.1 s and test again. If the kill
  poll misses a change, check the kill wiring and the multimeter
  reading from step 3.1 before suspecting the poll; a missed edge
  must not miss a kill. If `lgpio` fails to import, the bridge
  will restart-loop the first time it touches a pin; fix the venv
  (`python3 -m venv --system-site-packages`, gpiozero
  >= 2.0.1.post3, `GPIOZERO_PIN_FACTORY=lgpio`) before going on.

## 6. STT

### 6.1 Install and pre-download the model

- What to do: faster-whisper is NOT in `requirements.txt` on
  purpose. Install it in the venv after the bench test picks the
  model: `bash code/deploy/install_pi.sh --stt` (it pip-installs
  faster-whisper into `code/.venv` and checks it imports). Do not
  run bare `pip install`: on Bookworm that is the system pip and
  it refuses to install outside a venv. Pre-download the
  base model before the demo so the first press is not a download:
  `python -c "from faster_whisper import WhisperModel;
  WhisperModel('base', device='cpu', compute_type='int8')"`.
  The base model is about 140 MB; the code refuses the download
  with under 500 MB free and reports VOICE OFF.
- Expected output: the model loads with no download error and no
  out-of-memory error.
- If this fails, do this: if the disk is under 500 MB free, free
  space before retrying; do not demo on a full card. If the
  download fails, check the network and retry once; typed intake
  still works without STT.

### 6.2 5 second English and Mandarin clips

- What to do: record a 5 second English clip and a 5 second
  Mandarin clip with the real mic in the real room, reading a
  known script (PTT is not wired, so record with `arecord` as in
  step 4.3 with `-d 5`). Transcribe each with faster-whisper base,
  int8, CPU, `beam_size=1`, language `en` then `zh`. The code path
  is `transcribe_file(path, lang)` in `code/si_console/stt.py`,
  which loads `WhisperModel("base", device="cpu",
  compute_type="int8")`. Use `base`, not `base.en`; `.en` cannot
  do Mandarin. Fallback if base is unusable: whisper.cpp
  `base-q5_1` (60 MB, `whisper-cli -m models/ggml-base-q5_1.bin
  -f clip.wav -l en --output-txt`).
- Expected output: each transcription returns plain stripped text
  (a string, no JSON, no timestamps), matching the script by eye.
  Reported accuracy for base is about 8.9% WER English and 34.1%
  CER Mandarin on FLEURS; on short Seeed Pi 5 clips Mandarin base
  was 57% CER, so expect Mandarin to disappoint.
  (UNVERIFIED: no Pi 5 latency for faster-whisper base on a 5-10 s
  clip; only tiny 10 s at 2-3 s and base short-command at 1-2 s
  were reported. No Pi 5 latency found for SenseVoice Small.)
- If this fails, do this: if Mandarin is unusable, bench
  SenseVoice Small in parallel and Whisper small as an upgrade
  (small is 3-6 s for a short command, too slow for a snappy demo
  alongside Chromium, so measure before choosing it). If English
  also fails, the mic or the recording is the suspect, not the
  model; redo step 4.3 first. If STT is unusable, demo on typed
  intake; do not fake a voice result.

## 7. Services and demo

### 7.1 Start the services

- What to do: run `bash code/deploy/install_pi.sh --enable`, then
  `bash code/deploy/install_pi.sh --kiosk --enable` to install and
  start the kiosk units. (If the kiosk units are already installed,
  plain `--enable` also starts them.)
- Expected output: `systemctl --no-pager status bridge.service
  coordinator.service` shows both active. The mini screen shows
  the status screen, the monitor shows the dashboard, both from
  the bridge on port 8001. `kiosk.sh` waits up to 60 seconds for
  the bridge before opening Chromium.
- If this fails, do this: if a service is failed, read
  `sudo systemctl status bridge.service` (or coordinator) for the
  error and see docs/FAILURE_MODES.md. If the kiosk never appears
  but the bridge answers, check Chromium is installed
  (`command -v chromium`) and restart kiosk-mini and
  kiosk-monitor. If the bridge never answers, the kiosk refuses to
  start instead of painting a connection error; fix the bridge
  first.

### 7.2 Health endpoints

- What to do: run `curl -fsS http://127.0.0.1:8001/api/health`
  and `curl -fsS http://127.0.0.1:8001/api/ui/health`. Also check
  `http://127.0.0.1:8001/` (mini root page) and
  `http://127.0.0.1:8001/ui/monitor.html` (monitor page) return 200.
- Expected output: both health endpoints return
  `{"status": "ok", ...}`. Also check the parts table at
  `http://127.0.0.1:8001/health/parts`: one row per part, PASS,
  FAIL or SKIPPED, with a reason and a fix per failure. Mini shows
  ready with no fault banner.
  Monitor shows cost $0.00 of the $5.00 daily cap and no pending
  approval.
- If this fails, do this: if health returns anything else, restart
  the bridge (`sudo systemctl restart bridge.service`) and recheck.
  If the pages load but show a fault banner, read the banner and
  see docs/FAILURE_MODES.md; do not clear it by hand and hope.

### 7.3 Full replay demo pass

- Offline safety net: if the venue wifi is dead or there is no
  model key, run the demo with `SI_OFFLINE_DEMO=1` (or
  `python -m si_console.replay 2020 --offline`): the replay runs
  the full demo from committed price data with no network and no
  model calls. The console still starts and the screens still
  show the demo; the state records offline_demo True.
- What to do: run the demo in docs/DEMO_DEC9.md end to end on the
  real console, no laptop: typed intake `buy XLK` (Ctrl+K on the
  mini), then a physical green-button press to approve the tool
  call, then a second task rejected with a physical red-button
  press, then latch the kill switch and confirm the freeze, then
  resume, then one weekly sector rotation checkpoint (paper only,
  no real money) approved or rejected with the physical buttons.
  End the pass with a physical green-button approval.
- Expected output: the tool runs once after green, the note goes
  to done, the monitor shows the result and the judge numbers; the
  red task is blocked with HUMAN_REJECT and the tool never runs;
  kill freezes within a second (every LED off except the red button
  LED solid on, both screens show frozen, the coordinator stops
  before any further model call); the sim checkpoint shows its
  date, proposed move, confidence and entropy.
- If this fails, do this: go to docs/FAILURE_MODES.md for the
  matching failure; do not improvise a fix on the bench, and do
  not demo a step that failed the pass. If the model is
  unreachable, say so and run the sim demo, which needs no model.

## Still unproven until it runs on the real Pi

- Dual-screen Chromium placement: no verified two-Chromium-on-labwc
  recipe exists; the X11 `--window-position` route is reported
  working, not verified on this Pi with these screens.
- Whether the exact 7 inch panel needs `video=` in cmdline.txt,
  and the exact MSI monitor resolution and EDID.
- gpiozero factory and venv behaviour on Pi 5 Bookworm Python 3.11
  (pins were verified on 3.12.3 on a laptop), including the NC kill
  logic (`is_pressed` True when normal) and the boot pull
  direction on GPIO 9-27.
- LED forward voltages and measured currents; all Vf values are
  assumed until measured on the bench.
- USB mic and soundbar models, USB Audio Class compliance, and
  PipeWire sink/source defaults surviving reboot and replug.
- STT: faster-whisper base latency and Mandarin accuracy on a 5-10 s
  clip from the real mic, and any SenseVoice Small Pi 5 latency.
- The external-agent claim flow with a real agent, and the daily
  scheduler job firing on the Pi.
- Thermal behaviour under Chromium plus transcription load, and SD
  card behaviour on hard power cuts; keep a spare imaged card.

## 8. Part failure log

- What it is: every failed part check is appended as one JSON line
  (timestamp, part id, reason, fix) to the part failure log, by
  `si_console.parts.log_part_failure`. Read it after a bring-up run
  to see what failed and what the fix was, without re-running the
  checks.
- Default path: `<vault>/log/part_failures.log`, where `<vault>` is
  `SI_VAULT_PATH` (default `code/vault/si-console`, so the log is
  `code/vault/si-console/log/part_failures.log` on the Pi). Override
  it with `SI_PART_FAILURES_LOG` in `code/.env`; never hardcode a
  laptop path.
- What to do: after `bash code/deploy/bringup.sh`, read the log
  with `tail -n 20 <vault>/log/part_failures.log`, or run
  `python -m si_console.parts --table` for the same failures with
  their fixes. The Parts panel (`/ui/parts.html`, linked from the
  debug view) shows the same table as tiles: green is pass, red is
  fail, grey/amber is skipped. A skipped part was not testable here,
  never a pass.
- If this fails, do this: if the log file does not exist, no part
  check has failed yet. If it exists but is empty, same. Do not
  delete it mid-bring-up: it is the record of what already failed.
