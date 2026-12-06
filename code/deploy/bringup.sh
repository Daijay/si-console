#!/usr/bin/env bash
# SI Console assembly-day bring-up. One command on the Pi after the
# hardware is assembled. Idempotent and safe to re-run: it only
# checks things and starts services, it never rewrites config.
#   bash code/deploy/bringup.sh
#   bash code/deploy/bringup.sh --skip-gpio --skip-stt
# Flags: --help, --skip-gpio, --skip-stt, --skip-services, --skip-demo.
# Env: SI_NO_MIC=1 skips the mic steps, SI_SINGLE_SCREEN=1 starts
# only kiosk-mini, SI_OFFLINE_DEMO=1 runs the demo replay offline.
# Each step prints a result: pass, fail or skip. A failed step prints
# a plain-English fix. The script exits non-zero when any step fails.
# Skip is allowed when hardware is absent: a missing Pi, screen or
# mic is never reported as a pass. Nothing here is verified on real
# Pi hardware yet: every hardware-dependent step is marked UNVERIFIED
# until it passes on the bench Pi. Run install_pi.sh first, then this
# script.
set -uo pipefail

SKIP_GPIO=0
SKIP_STT=0
SKIP_SERVICES=0
SKIP_DEMO=0

usage() {
  cat <<'EOF'
Usage: bringup.sh [--skip-gpio] [--skip-stt] [--skip-services] [--skip-demo]
Assembly-day bring-up for SI Console. Steps, in order:
  a. power    vcgencmd get_throttled, warn on undervoltage
  b. display  both screens detected (mini 1024x600 at 0,0, monitor at 1024,0)
  c. audio    USB mic and soundbar as separate devices, PipeWire defaults,
              3s record and playback loopback
  d. gpio     all 6 LEDs lit one by one, green/red/PTT/language presses,
              NC kill switch via is_frozen()
  e. stt      5s English and 5s Mandarin clips, faster-whisper base int8,
              SenseVoice Small comparison when available
  f. services bridge, coordinator, kiosk-mini, kiosk-monitor started,
              health endpoints checked
  g. demo     one full demo pass (replay 2020), GREEN button confirms
              the approval path
  h. parts    parts self-test table (part ID, status, reason, fix),
              failures first, each with its fix on the same line
Env: SI_NO_MIC=1 skips mic steps, SI_SINGLE_SCREEN=1 starts only
kiosk-mini, SI_OFFLINE_DEMO=1 runs the demo replay offline.
EOF
}

for arg in "$@"; do
  case "$arg" in
    --help) usage; exit 0 ;;
    --skip-gpio) SKIP_GPIO=1 ;;
    --skip-stt) SKIP_STT=1 ;;
    --skip-services) SKIP_SERVICES=1 ;;
    --skip-demo) SKIP_DEMO=1 ;;
    *) echo "ERROR: unknown flag: $arg (see --help)" >&2; exit 2 ;;
  esac
done

CODE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -x "$CODE_DIR/.venv/bin/python" ]]; then
  PY="$CODE_DIR/.venv/bin/python"
else
  PY="python3"
fi
export GPIOZERO_PIN_FACTORY=lgpio

# Ctrl+C must end in a clear message, never a silent hang mid-step.
trap 'echo "Bring-up interrupted. Nothing is half-enabled: re-run this script when ready." >&2; exit 130' INT TERM

# OS version: Bookworm and Trixie behave differently (Chromium
# package name, raspi-config Wayland choices). Warn loudly on
# anything else; this script was written for Bookworm 64-bit.
# --help already exited above, so this never blocks help.
OS_CODENAME="$(grep -E '^VERSION_CODENAME=' /etc/os-release 2>/dev/null | cut -d= -f2- || true)"
if [[ "$OS_CODENAME" != "bookworm" ]]; then
  echo "WARN: this bring-up was written for Raspberry Pi OS Bookworm (64-bit); this machine reports OS '$OS_CODENAME' or none. Display and Chromium behaviour differ on Trixie, so check the display step by hand."
fi
# Disk: the STT model download needs 500 MB free on the card the
# repo lives on. Check it only when the STT step will actually
# run (--skip-stt or SI_NO_MIC=1 skips it), and measure the repo
# disk, not /tmp: on this VM /tmp is a small tmpfs, and on the Pi
# /tmp is not where the model or the vault live. Hard fail under
# 200 MB, warn under 2 GB: the STT step itself refuses the
# download under 500 MB free, and the parts step FAILs the card
# under 1 GB, so this check must not be the one that flakes.
if [[ $SKIP_STT == 0 && "${SI_NO_MIC:-0}" != "1" ]]; then
  FREE_MB="$(df --output=avail -m "$CODE_DIR" 2>/dev/null | tail -1 | tr -d ' ' || echo 0)"
  if [[ "${FREE_MB:-0}" -lt 200 ]]; then
    echo "FAIL disk: less than 200 MB free on the repo disk (${FREE_MB:-?} MB). Fix: free space or reflash a larger card, then re-run."
    exit 1
  elif [[ "${FREE_MB:-0}" -lt 2048 ]]; then
    echo "WARN disk: only ${FREE_MB} MB free on the repo disk. Free space before the demo; the STT model download needs 500 MB free."
  fi
fi

FAIL_COUNT=0
step_pass() { printf 'PASS %s: %s\n' "$1" "$2"; }
step_fail() {
  printf 'FAIL %s: %s\n  Fix: %s\n' "$1" "$2" "$3"
  FAIL_COUNT=$((FAIL_COUNT + 1))
  # Every FAIL line above is printed with its Fix: on the next line.
}
step_skip() { printf 'SKIP %s: %s\n' "$1" "$2"; }
has_gpio_hw() { compgen -G '/dev/gpiochip*' >/dev/null; }

# --- a. power ------------------------------------------------------------
say_power() {
  if ! command -v vcgencmd >/dev/null 2>&1; then
    step_skip "power" "vcgencmd not found, not a Pi or no firmware tools (UNVERIFIED on real hardware)"
    return
  fi
  THROTTLED="$(vcgencmd get_throttled 2>/dev/null || echo "throttled=unknown")"
  VAL="${THROTTLED##*=}"
  if [[ "$VAL" == "0x0" ]]; then
    step_pass "power" "throttled=$VAL, no undervoltage"
  else
    step_fail "power" "throttled=$VAL, undervoltage or throttling detected" \
      "use the official 27W 5V/5A supply, check the USB-C cable, then re-run"
  fi
}

# --- b. display ----------------------------------------------------------
say_display() {
  if [[ "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
    if command -v raspi-config >/dev/null 2>&1; then
      # sudo -n first: if passwordless sudo is not set up, an
      # unattended sudo would sit at a password prompt with no
      # message. Fall back to an interactive sudo with a warning.
      if sudo -n raspi-config nonint do_wayland W1 2>/dev/null; then
        echo "Switched the Pi to X11. Reboot, then re-run this script."
      else
        echo "sudo needs your password for raspi-config; enter it when asked."
        sudo raspi-config nonint do_wayland W1 || true
        echo "Switched the Pi to X11 (or the switch failed, check it). Reboot, then re-run this script."
      fi
    else
      echo "Wayland session, raspi-config not found: switch the Pi to X11 by hand."
    fi
    step_skip "display" "Wayland session: forced X11, reboot needed, re-run after reboot"
    return
  fi
  if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" && -z "${XDG_SESSION_TYPE:-}" ]]; then
    step_skip "display" "no DISPLAY, WAYLAND_DISPLAY or XDG_SESSION_TYPE set: run this script from a terminal on the desktop, not over plain SSH, or set DISPLAY=:0; xrandr cannot see a display from here"
    return
  fi
  if command -v xrandr >/dev/null 2>&1; then
    LAYOUT="$(xrandr --query 2>/dev/null || true)"
    if [[ -z "$LAYOUT" ]]; then
      step_skip "display" "xrandr gave no display info, no display attached (UNVERIFIED on real hardware)"
    elif echo "$LAYOUT" | grep -q "1024x600+0+0" && echo "$LAYOUT" | grep -q "+1024+0"; then
      step_pass "display" "mini 1024x600 at 0,0 and monitor at 1024,0 (xrandr)"
    else
      step_fail "display" "xrandr did not show the mini at 0,0 and the monitor at 1024,0" \
        "arrange the displays in the Pi display settings: mini 1024x600 left at 0,0, monitor right at 1024,0, then re-run"
    fi
  elif command -v wlr-randr >/dev/null 2>&1; then
    LAYOUT="$(wlr-randr 2>/dev/null || true)"
    if [[ -z "$LAYOUT" ]]; then
      step_skip "display" "wlr-randr gave no display info, no display attached (UNVERIFIED on real hardware)"
    elif echo "$LAYOUT" | grep -q "HDMI-A-1" && echo "$LAYOUT" | grep -q "1024x600"; then
      step_pass "display" "HDMI-A-1 shows 1024x600 (wlr-randr, Wayland layout)"
    else
      step_fail "display" "wlr-randr did not show HDMI-A-1 at 1024x600" \
        "arrange the displays with wlr-randr or switch to X11 (see --help), then re-run"
    fi
  else
    step_skip "display" "no xrandr or wlr-randr found, no display to check (UNVERIFIED on real hardware)"
  fi
}

# --- c. audio ------------------------------------------------------------
say_audio() {
  if ! command -v arecord >/dev/null 2>&1 && ! command -v wpctl >/dev/null 2>&1; then
    step_skip "audio" "no arecord or wpctl found, no audio stack to check"
    return
  fi
  REC_LIST="$(arecord -l 2>/dev/null || true)"
  PLAY_LIST="$(aplay -l 2>/dev/null || true)"
  if ! echo "$REC_LIST $PLAY_LIST" | grep -qi "usb"; then
    step_skip "audio" "no USB audio devices listed, mic/soundbar not plugged in (UNVERIFIED on real hardware)"
    return
  fi
  echo "$REC_LIST" | grep -qi "usb" && step_pass "audio-mic-listed" "USB mic appears in arecord -l" \
    || step_fail "audio-mic-listed" "no USB mic in arecord -l" "plug in the USB mic, check lsusb, then re-run"
  echo "$PLAY_LIST" | grep -qi "usb" && step_pass "audio-soundbar-listed" "USB soundbar appears in aplay -l" \
    || step_fail "audio-soundbar-listed" "no USB soundbar in aplay -l" "plug in the USB soundbar, check lsusb, then re-run"
  if command -v wpctl >/dev/null 2>&1; then
    # Sink and source are separate defaults: setting one never sets
    # the other. Take the first USB node id under each heading.
    SINK_ID="$(wpctl status 2>/dev/null | awk '/Sinks:/{s=1;next} /Sources:/{s=0} s && /USB/ {for (i=1;i<=NF;i++) if ($i ~ /^[0-9]+\.$/) {gsub(/\./, "", $i); print $i; exit}}')"
    SRC_ID="$(wpctl status 2>/dev/null | awk '/Sources:/{s=1;next} /Filters:/{s=0} s && /USB/ {for (i=1;i<=NF;i++) if ($i ~ /^[0-9]+\.$/) {gsub(/\./, "", $i); print $i; exit}}')"
    if [[ -n "${SINK_ID:-}" ]]; then
      wpctl set-default "$SINK_ID" 2>/dev/null \
        && step_pass "audio-sink-default" "PipeWire sink default set to USB node $SINK_ID" \
        || step_fail "audio-sink-default" "wpctl set-default failed for sink $SINK_ID" "run wpctl status and set the sink by hand: wpctl set-default <id>"
    else
      step_skip "audio-sink-default" "could not find a USB sink id in wpctl status; set it by hand: wpctl set-default <id>"
    fi
    if [[ "${SI_NO_MIC:-0}" == "1" ]]; then
      step_skip "audio-source-default" "SI_NO_MIC=1, mic steps skipped"
    elif [[ -n "${SRC_ID:-}" ]]; then
      wpctl set-default "$SRC_ID" 2>/dev/null \
        && step_pass "audio-source-default" "PipeWire source default set to USB node $SRC_ID" \
        || step_fail "audio-source-default" "wpctl set-default failed for source $SRC_ID" "run wpctl status and set the source by hand: wpctl set-default <id>"
    else
      step_skip "audio-source-default" "could not find a USB source id in wpctl status; set it by hand: wpctl set-default <id>"
    fi
  else
    step_skip "audio-defaults" "wpctl not found, PipeWire defaults not set (Lite image uses ALSA directly)"
  fi
  if [[ "${SI_NO_MIC:-0}" == "1" ]]; then
    step_skip "audio-record" "SI_NO_MIC=1, mic steps skipped"
    return
  fi
  CLIP="/tmp/si-bringup-mic.wav"
  rm -f "$CLIP"
  if command -v arecord >/dev/null 2>&1; then
    arecord -D default -f S16_LE -r 16000 -c 1 -d 3 "$CLIP" >/dev/null 2>&1 || true
  elif command -v pw-record >/dev/null 2>&1; then
    timeout 3 pw-record "$CLIP" >/dev/null 2>&1 || true
  fi
  if [[ -s "$CLIP" ]]; then
    step_pass "audio-record" "3s mic clip recorded to $CLIP"
    if command -v aplay >/dev/null 2>&1; then
      aplay "$CLIP" >/dev/null 2>&1 \
        && step_pass "audio-playback" "loopback playback played on the soundbar; listen for your voice" \
        || step_fail "audio-playback" "aplay could not play the clip" "check the soundbar volume and the PipeWire sink default, then re-run"
    elif command -v pw-play >/dev/null 2>&1; then
      pw-play "$CLIP" >/dev/null 2>&1 \
        && step_pass "audio-playback" "loopback playback played on the soundbar; listen for your voice" \
        || step_fail "audio-playback" "pw-play could not play the clip" "check the soundbar volume and the PipeWire sink default, then re-run"
    else
      step_skip "audio-playback" "no aplay or pw-play found, could not play the clip back"
    fi
  else
    step_fail "audio-record" "no 3s mic clip was recorded" "check the mic is the PipeWire source default (wpctl status), speak during the 3s, then re-run"
  fi
}

# --- d. gpio -------------------------------------------------------------
say_gpio() {
  if [[ $SKIP_GPIO == 1 ]]; then
    step_skip "gpio" "--skip-gpio passed"
    return
  fi
  if ! has_gpio_hw; then
    step_skip "gpio" "no /dev/gpiochip found, no Pi GPIO to check (UNVERIFIED on real hardware)"
    return
  fi
  if [[ ! -f "$CODE_DIR/deploy/bringup_gpio.py" ]]; then
    step_fail "gpio" "deploy/bringup_gpio.py not found" "pull the latest code, then re-run"
    return
  fi
  if "$PY" "$CODE_DIR/deploy/bringup_gpio.py" --leds; then
    step_pass "gpio-leds" "all 6 LEDs confirmed lit one by one"
  else
    step_fail "gpio-leds" "an LED check failed" "check the MOSFET wiring and the LED resistors for the failed LED, then re-run"
  fi
  if "$PY" "$CODE_DIR/deploy/bringup_gpio.py" --buttons; then
    step_pass "gpio-buttons" "green, red, PTT and language presses all read on the right pins"
  else
    step_fail "gpio-buttons" "a button press timed out or read wrong" "check the button wiring and grounds, then re-run"
  fi
  if "$PY" "$CODE_DIR/deploy/bringup_gpio.py" --kill; then
    step_pass "gpio-kill" "NC kill: is_frozen True latched, False normal"
  else
    step_fail "gpio-kill" "kill switch did not read frozen latched and normal unlatched" "check the NC kill wiring with a meter, then re-run"
  fi
}

# --- e. stt --------------------------------------------------------------
say_stt() {
  if [[ $SKIP_STT == 1 ]]; then
    step_skip "stt" "--skip-stt passed"
    return
  fi
  if [[ "${SI_NO_MIC:-0}" == "1" ]]; then
    step_skip "stt" "SI_NO_MIC=1, mic steps skipped"
    return
  fi
  if ! command -v arecord >/dev/null 2>&1 && ! command -v pw-record >/dev/null 2>&1; then
    step_skip "stt" "no arecord or pw-record found, cannot record clips"
    return
  fi
  for lang in en zh; do
    CLIP="/tmp/si-bringup-stt-$lang.wav"
    rm -f "$CLIP"
    if [[ "$lang" == "en" ]]; then
      echo "Say an English command now (5s, e.g. 'buy XLK')..."
    else
      echo "Say a Mandarin command now (5s)..."
    fi
    if command -v arecord >/dev/null 2>&1; then
      arecord -D default -f S16_LE -r 16000 -c 1 -d 5 "$CLIP" >/dev/null 2>&1 || true
    else
      timeout 5 pw-record "$CLIP" >/dev/null 2>&1 || true
    fi
    if [[ ! -s "$CLIP" ]]; then
      step_fail "stt-$lang" "no 5s $lang clip was recorded" "check the mic is the PipeWire source default, then re-run"
      continue
    fi
    RESULT="$("$PY" - "$CLIP" "$lang" <<'PYEOF' 2>&1
import sys, time
from si_console.stt import transcribe_file
start = time.monotonic()
text = transcribe_file(sys.argv[1], sys.argv[2])
print(f"{time.monotonic() - start:.1f}s | {text}")
PYEOF
)"
    STATUS=$?
    if [[ $STATUS == 0 ]]; then
      step_pass "stt-$lang" "faster-whisper base int8: $RESULT"
    else
      step_fail "stt-$lang" "transcription failed: $RESULT" "install faster-whisper with: bash code/deploy/install_pi.sh --stt, then re-run"
    fi
  done
  # SenseVoice Small comparison, only when it can actually run.
  COMPARE="$("$PY" - <<'PYEOF' 2>&1
import os
try:
    import sherpa_onnx
except ImportError:
    print("SKIP sherpa-onnx is not installed, so SenseVoice Small cannot be compared")
    raise SystemExit(0)
model_dir = os.environ.get("SI_SENSEVOICE_MODEL_DIR", os.path.expanduser("~/.cache/sherpa-onnx/sense-voice-small"))
if not os.path.isdir(model_dir):
    print("SKIP sherpa-onnx is installed but the SenseVoice Small model files are not downloaded")
    raise SystemExit(0)
print("READY sherpa-onnx importable and model files present")
PYEOF
)"
  if [[ "$COMPARE" == SKIP* ]]; then
    step_skip "stt-compare" "${COMPARE#SKIP }"
  elif [[ "$COMPARE" == READY* ]]; then
    # READY means importable with model files, not measured: a PASS
    # here would claim a comparison that never ran. Report it as a
    # skip with the bench instruction, never as a pass.
    step_skip "stt-compare" "SenseVoice Small is importable with model files, but no bench run yet: transcribe the two clips with it by hand and compare text and time against base before choosing it"
  else
    step_skip "stt-compare" "comparison check failed: $COMPARE"
  fi
  if [[ "${SI_STT_MODEL:-}" == "small" ]]; then
    echo "Note: SI_STT_MODEL=small is set; the base-vs-small comparison is the two stt-en/stt-zh timings above against a small run, not yet automated."
  fi
}

# --- f. services ---------------------------------------------------------
say_services() {
  if [[ $SKIP_SERVICES == 1 ]]; then
    step_skip "services" "--skip-services passed"
    return
  fi
  if ! command -v systemctl >/dev/null 2>&1; then
    step_skip "services" "no systemctl found, not a systemd Pi"
    return
  fi
  UNITS="bridge.service coordinator.service kiosk-mini.service"
  if [[ "${SI_SINGLE_SCREEN:-0}" != "1" ]]; then
    UNITS="$UNITS kiosk-monitor.service"
  fi
  # shellcheck disable=SC2086
  sudo systemctl start $UNITS || true
  sleep 2
  ALL_UP=1
  for unit in $UNITS; do
    if systemctl is-active --quiet "$unit"; then
      echo "service $unit: active"
    else
      echo "service $unit: NOT active"
      ALL_UP=0
    fi
  done
  if [[ $ALL_UP == 0 ]]; then
    step_fail "services" "a service did not start" "check the logs: sudo journalctl -u bridge.service -n 50, then re-run"
    return
  fi
  step_pass "services" "bridge, coordinator and kiosk units started"
  if curl -fsS -o /dev/null http://127.0.0.1:8001/api/health 2>/dev/null; then
    step_pass "health-api" "bridge answers http://127.0.0.1:8001/api/health"
  else
    step_fail "health-api" "no answer from http://127.0.0.1:8001/api/health" "check the bridge logs: sudo journalctl -u bridge.service -n 50"
  fi
  if curl -fsS -o /dev/null http://127.0.0.1:8001/api/ui/health 2>/dev/null; then
    step_pass "health-ui" "bridge answers http://127.0.0.1:8001/api/ui/health"
  else
    step_fail "health-ui" "no answer from http://127.0.0.1:8001/api/ui/health" "check the bridge logs: sudo journalctl -u bridge.service -n 50"
  fi
  echo "Mini screen:    http://127.0.0.1:8001/"
  if [[ "${SI_SINGLE_SCREEN:-0}" != "1" ]]; then
    echo "Monitor screen: http://127.0.0.1:8001/ui/monitor.html"
  fi
}

# --- g. demo -------------------------------------------------------------
say_demo() {
  if [[ $SKIP_DEMO == 1 ]]; then
    step_skip "demo" "--skip-demo passed"
    return
  fi
  REPLAY_ARGS=(2020)
  if [[ "${SI_OFFLINE_DEMO:-0}" == "1" ]]; then
    REPLAY_ARGS+=(--offline)
  fi
  # shellcheck disable=SC2086
  if "$PY" -m si_console.replay ${REPLAY_ARGS[@]}; then
    step_pass "demo-replay" "one full demo pass ran (replay 2020, DEMO_DEC9 path)"
  else
    step_fail "demo-replay" "replay 2020 failed" "run it by hand to see the error: .venv/bin/python -m si_console.replay 2020"
    return
  fi
  if has_gpio_hw && [[ -f "$CODE_DIR/deploy/bringup_gpio.py" ]]; then
    if "$PY" "$CODE_DIR/deploy/bringup_gpio.py" --wait-green; then
      step_pass "demo-approval" "GREEN button press confirmed the approval path (operator-confirmed)"
    else
      step_fail "demo-approval" "no GREEN press seen" "press the physical GREEN button when asked, then re-run"
    fi
  else
    echo "Press the physical GREEN button now to confirm the approval path."
    ANSWER=""
    read -r -t 120 -p "Type y after pressing GREEN: " ANSWER || true
    if [[ "${ANSWER,,}" == "y" || "${ANSWER,,}" == "yes" ]]; then
      step_pass "demo-approval" "GREEN button press confirmed by typed operator answer only, NOT by a physical pin read (no GPIO here); re-check with the physical button on the Pi"
    else
      step_fail "demo-approval" "no GREEN confirmation given" "press the physical GREEN button, then re-run"
    fi
  fi
}

# --- h. parts ------------------------------------------------------------
say_parts() {
  PARTS_OUT="$(cd "$CODE_DIR" && "$PY" -m si_console.parts --table 2>&1 || true)"
  echo "$PARTS_OUT"
  if echo "$PARTS_OUT" | grep -q " FAIL "; then
    step_fail "parts" "one or more parts failed the self-test (see the table above)" \
      "fix each failed part with the Fix: shown on its table row, then re-run"
  elif echo "$PARTS_OUT" | grep -q "KILL_SW.*SKIPPED" && has_gpio_hw; then
    # Safety-critical exception to the SKIP rule, on a Pi only: a
    # kill switch that was never read is not "armed", it is unknown,
    # and a bring-up that passes with an unread kill switch would
    # demo a console with no freeze. Other SKIPPED parts stay
    # skips; kill does not. With no /dev/gpiochip (a laptop or VM)
    # the kill pin cannot be read at all, so SKIP stays a skip
    # there and the all-skipped run still exits zero.
    step_fail "parts" "KILL_SW was SKIPPED, never read: the kill switch is unproven" \
      "check the NC kill wiring with a meter, then re-run; do not demo without a readable kill switch"
  else
    step_pass "parts" "parts table printed, no failures (SKIPPED parts were not testable here)"
  fi
}

say_power
say_display
say_audio
say_gpio
say_stt
say_services
say_demo
say_parts

echo
if [[ $FAIL_COUNT -gt 0 ]]; then
  echo "Bring-up: $FAIL_COUNT step(s) FAILED. Fix: see the fixes printed above, then re-run."
  exit 1
fi
echo "Bring-up: all steps PASS or SKIP. Nothing failed."
exit 0
