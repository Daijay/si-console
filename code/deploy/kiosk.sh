#!/usr/bin/env bash
# Start one Chromium kiosk window for one SI Console screen.
# Usage: kiosk.sh mini|monitor
# The URL comes from the bridge on port 8001: the root page is the
# mini screen, /ui/monitor.html is the monitor. The script waits for
# the bridge to answer before opening the page, and refuses to start
# when it never does, so the unit restarts instead of painting a
# connection error on a slow boot.
#
# Each screen gets its own Chromium profile (--user-data-dir). Two
# units sharing the default profile hand the second URL to the first
# instance instead of opening a second window, and the second process
# exits 0, which Restart=on-failure never restarts.
#
# Display targeting is the Pi's job, not this script's: the two HDMI
# outputs are arranged by the Pi's display settings. SI_KIOSK_POSITION
# is set per screen by its own systemd unit (mini 0,0, monitor 1024,0:
# the mini is the 7 inch 1024x600 panel, so the monitor starts at x=1024),
# or by that unit's own env file (/etc/default/si-kiosk-mini,
# /etc/default/si-kiosk-monitor). There is no shared position file:
# one shared file cannot hold a per-screen value.
# SI_KIOSK_SIZE sets --window-size when present (the mini unit sets
# 1024,600); the monitor unit leaves it unset and Chromium fills its
# screen. Confirm the session and the window placement on the real Pi.
# SI_KIOSK_CHROMIUM overrides the binary search. SI_KIOSK_URL overrides
# the page (for a test). SI_KIOSK_OZONE_PLATFORM sets Chromium's ozone
# platform: the Pi 5 Bookworm default desktop is Wayland (labwc), and
# DISPLAY=:0 assumes X11. Set SI_KIOSK_OZONE_PLATFORM=wayland and
# WAYLAND_DISPLAY in the unit's env file for a Wayland session, or
# switch the Pi to X11 with raspi-config. Confirm the session and the
# window placement on the real Pi; neither is verified here.
set -euo pipefail

SCREEN="${1:?usage: kiosk.sh mini|monitor}"
case "$SCREEN" in
  mini)    DEFAULT_URL="http://127.0.0.1:8001/" ;;
  monitor) DEFAULT_URL="http://127.0.0.1:8001/ui/monitor.html" ;;
  *) echo "ERROR: unknown screen: $SCREEN (want mini or monitor)" >&2; exit 1 ;;
esac
URL="${SI_KIOSK_URL:-$DEFAULT_URL}"

CHROMIUM="${SI_KIOSK_CHROMIUM:-}"
if [[ -z "$CHROMIUM" ]]; then
  for candidate in chromium chromium-browser google-chrome google-chrome-stable; do
    if command -v "$candidate" >/dev/null 2>&1; then CHROMIUM="$candidate"; break; fi
  done
fi
[[ -n "$CHROMIUM" ]] || { echo "ERROR: no Chromium binary found (chromium, chromium-browser, google-chrome)" >&2; exit 1; }

BRIDGE_UP=0
for _ in $(seq 1 60); do
  if curl -fsS -o /dev/null "$URL" 2>/dev/null; then BRIDGE_UP=1; break; fi
  sleep 1
done
if [[ $BRIDGE_UP == 0 ]]; then
  echo "ERROR: bridge did not answer $URL after 60 s; not starting the kiosk" >&2
  exit 1
fi

OZONE=()
if [[ -n "${SI_KIOSK_OZONE_PLATFORM:-}" ]]; then
  OZONE=(--ozone-platform="$SI_KIOSK_OZONE_PLATFORM")
fi

SIZE=()
if [[ -n "${SI_KIOSK_SIZE:-}" ]]; then
  SIZE=(--window-size="$SI_KIOSK_SIZE")
fi

exec "$CHROMIUM" --kiosk --noerrdialogs --disable-infobars \
  --disable-session-crashed-bubble --disable-features=Translate \
  --no-first-run --disable-sync \
  --user-data-dir="/tmp/si-kiosk-$SCREEN" \
  "${OZONE[@]}" \
  "${SIZE[@]}" \
  --window-position="${SI_KIOSK_POSITION:-0,0}" "$URL"
