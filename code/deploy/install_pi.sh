#!/usr/bin/env bash
# SI Console Pi installer. Run on the Pi, from anywhere, as your normal
# user (not root). It uses sudo only for apt and systemd.
#   bash code/deploy/install_pi.sh            install, check, do not start
#   bash code/deploy/install_pi.sh --enable   also enable and start services
#   bash code/deploy/install_pi.sh --kiosk    also install the Chromium
#       kiosk units for the mini screen and the monitor (needs a desktop;
#       confirm the window positions on the real Pi)
#   bash code/deploy/install_pi.sh --kiosk --enable   install and start the kiosk too
#   bash code/deploy/install_pi.sh --stt             also pip-install
#       faster-whisper in the venv (default model base, the bench pick;
#       faster-whisper is NOT in requirements.txt on purpose)
# Idempotent: safe to run twice. The venv is created only when
# missing, systemd units are re-rendered to the same files (never
# duplicated), /etc/default/si-kiosk-* files are created only when
# missing so hand edits on the Pi are never clobbered, and enabling a
# service that is already enabled is a no-op.
# Steps: system packages, venv (with system site packages, so gpiozero
# can use the Pi 5's python3-lgpio), Python deps, vault folders, .env
# check (exists, LF line endings, chmod 600), clock check, systemd units
# rendered for this user and path, then the free smoke check. It never
# prints a key and never sends a paid API call; run the live check
# yourself: .venv/bin/python -m si_console.smoke --live
set -euo pipefail

ENABLE=0
KIOSK=0
STT=0
for arg in "$@"; do
  case "$arg" in
    --enable) ENABLE=1 ;;
    --kiosk) KIOSK=1 ;;
    --stt) STT=1 ;;
    *) echo "ERROR: unknown flag: $arg (want --enable, --kiosk or --stt)" >&2; exit 2 ;;
  esac
done

CODE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="$(id -un)"
say() { printf '\n== %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# Ctrl+C mid-install used to leave the script dead with no message
# and apt possibly locked. Say so plainly, then stop: re-running
# this script is safe, it is idempotent.
trap 'echo "Interrupted. Nothing is half-enabled: re-run this script when ready. If apt says its lock is held, wait a minute and re-run; do not delete the lock file by hand." >&2; exit 130' INT TERM

[[ "$RUN_USER" != "root" ]] || die "run as your normal user, not root (sudo is used where needed)"
[[ -d "$CODE_DIR/si_console" ]] || die "cannot find si_console/ under $CODE_DIR"

# OS version: Bookworm and Trixie behave differently. Bookworm's
# Chromium package is chromium-browser, Trixie's is chromium, and
# raspi-config's Wayland choices differ (W2 Wayfire on Bookworm,
# W3 labwc). Warn loudly on anything else; the rest of the script
# was written and reviewed for Bookworm 64-bit.
OS_CODENAME="$(grep -E '^VERSION_CODENAME=' /etc/os-release 2>/dev/null | cut -d= -f2- || true)"
if [[ "$OS_CODENAME" != "bookworm" ]]; then
  echo "WARN: this installer was written for Raspberry Pi OS Bookworm (64-bit); this Pi reports OS '$OS_CODENAME' or none. Chromium's package name and the Wayland/X11 defaults differ on Trixie, so check the install output and the kiosk units before trusting them."
fi

# Disk: the venv and the vault need room. Fail here with a plain
# message, not halfway through pip with a disk-full error. The
# hard fail is at 200 MB: a higher threshold is flaky, because
# the test sandbox and /tmp are small tmpfs filesystems and the
# STT model download already refuses itself under 500 MB free
# (stt.py, VOICE OFF) with a clear message. Under 2 GB is a
# warning, because a nearly full card will fail on the STT
# download next.
FREE_MB="$(df --output=avail -m "$CODE_DIR" 2>/dev/null | tail -1 | tr -d ' ' || echo 0)"
if [[ "${FREE_MB:-0}" -lt 200 ]]; then
  die "less than 200 MB free on the card (${FREE_MB:-?} MB). Free space or reflash a larger card, then re-run."
elif [[ "${FREE_MB:-0}" -lt 2048 ]]; then
  echo "WARN: only ${FREE_MB} MB free on the card. Free space before the demo; the STT model download needs 500 MB free."
fi

say "System packages"
sudo apt-get update -qq \
  || die "apt update failed: no internet or the wifi dropped. Check the network (ping -c 3 8.8.8.8), then re-run."
sudo apt-get install -y -qq python3-venv python3-pip python3-lgpio git-lfs alsa-utils curl >/dev/null \
  || die "apt install failed for the core packages. Check the network, then re-run."
# Chromium's package name differs by release: chromium-browser on
# Bookworm, chromium on Trixie. Try the Bookworm name first, then
# the Trixie name; installing the wrong one is a hard failure under
# set -e, so this is a guarded fallback, not a silent skip.
if ! sudo apt-get install -y -qq chromium-browser >/dev/null 2>&1; then
  sudo apt-get install -y -qq chromium >/dev/null 2>&1 \
    || echo "WARN: neither chromium-browser nor chromium installed; the kiosk units cannot start until Chromium is installed (sudo apt install chromium-browser on Bookworm)"
fi
# Optional but needed by bringup.sh: xrandr (x11-xserver-utils),
# wlr-randr (Wayland layout), pipewire-alsa (ALSA apps through
# PipeWire instead of straight to HDMI card 0). Each is tried on
# its own so one missing package cannot kill the whole install;
# a missing one is a WARN here and a SKIP in bringup.sh.
for pkg in x11-xserver-utils wlr-randr pipewire-alsa; do
  sudo apt-get install -y -qq "$pkg" >/dev/null 2>&1 \
    || echo "WARN: optional package $pkg did not install; bringup.sh will skip the check that needs it"
done
# alsa-utils provides arecord (PTT mic) and curl is what kiosk.sh
# uses to wait for the bridge; chromium is the kiosk browser. None
# of the three was installed before: a fresh Pi relied on the OS
# image shipping them, and a Lite image does not.
git -C "$CODE_DIR/.." lfs install --local >/dev/null 2>&1 || true

say "Python venv in $CODE_DIR/.venv"
if [[ ! -x "$CODE_DIR/.venv/bin/python" ]]; then
  python3 -m venv --system-site-packages "$CODE_DIR/.venv"
fi
"$CODE_DIR/.venv/bin/pip" install -q --upgrade pip
"$CODE_DIR/.venv/bin/pip" install -q -r "$CODE_DIR/requirements.txt"
if ! "$CODE_DIR/.venv/bin/python" -c "import lgpio" 2>/dev/null; then
  # A warning used to be all this got, and the bridge then crashed
  # in a restart loop the first time it touched a pin. Fail hard
  # when GPIO is actually enabled; warn only when it is off.
  GPIO_ON="$(grep -E '^SI_GPIO_ENABLED=(1|true|yes)' "$CODE_DIR/.env" 2>/dev/null || true)"
  if [[ -n "$GPIO_ON" ]]; then
    die "lgpio not importable in the venv with SI_GPIO_ENABLED=1; GPIO will not work (apt python3-lgpio)"
  fi
  echo "WARN: lgpio not importable in the venv; GPIO will not work until python3-lgpio is installed"
fi

if [[ $STT == 1 ]]; then
  say "STT (optional, after the bench pick: faster-whisper, default model base)"
  # faster-whisper is NOT in requirements.txt on purpose: the bench
  # test picks the STT model first. This flag installs it afterwards.
  "$CODE_DIR/.venv/bin/pip" install -q faster-whisper
  "$CODE_DIR/.venv/bin/python" -c "from faster_whisper import WhisperModel; print('faster-whisper OK')" \
    || die "faster-whisper installed but not importable in the venv"
fi

say "Vault folders"
VAULT="$(grep -E '^SI_VAULT_PATH=' "$CODE_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '\r' || true)"
VAULT="${VAULT:-$CODE_DIR/vault/si-console}"
mkdir -p "$VAULT"/{tasks,research,portfolio,slides,log}
echo "vault: $VAULT"

say ".env"
ENV_FILE="$CODE_DIR/.env"
[[ -f "$ENV_FILE" ]] || die "missing $ENV_FILE - copy it from your laptop: scp <laptop>/code/.env $RUN_USER@<pi>:$ENV_FILE"
# A .env made on Windows has CRLF endings and maybe a BOM. Strip both.
sed -i -e 's/\r$//' -e '1s/^\xEF\xBB\xBF//' "$ENV_FILE"
# Bring it in line with the current .env.example, keeping your values
# (backs up the old file; prints names only, never key values).
python3 "$CODE_DIR/deploy/sync_env.py" --env "$ENV_FILE" --template "$CODE_DIR/.env.example"
chmod 600 "$ENV_FILE"
echo "permissions: $(stat -c '%a %U' "$ENV_FILE")  (keys are not shown)"

say "Clock (HTTPS fails on a wrong clock; the Pi has no RTC battery by default)"
sudo timedatectl set-ntp true || true
timedatectl show -p NTPSynchronized --value 2>/dev/null | grep -q yes \
  && echo "clock synced" || echo "WARN: clock not synced yet; the smoke check will test it"

say "systemd units for user $RUN_USER, code dir $CODE_DIR"
# coordinator-b/c are rendered too (arena panes B and C had no unit
# at all, so only pane A could ever run on the Pi). They are NOT
# enabled here: start them deliberately, they share one vault.
# si-gpio-safe-state is rendered too: it runs gpio_safe_state.py once
# at boot so the LEDs start in a safe state even if the bridge never
# starts (the bridge's ExecStopPost covers the stop path only).
for unit in bridge coordinator coordinator-b coordinator-c si-gpio-safe-state; do
  sed -e "s|@USER@|$RUN_USER|g" -e "s|@CODE_DIR@|$CODE_DIR|g" \
    "$CODE_DIR/systemd/$unit.service" | sudo tee "/etc/systemd/system/$unit.service" >/dev/null
done
sudo systemctl daemon-reload
# Every rendered unit must carry the lgpio pin factory, or gpiozero
# falls back to a backend that does not work on Pi 5. Fail here,
# not at first boot: GPIOZERO_PIN_FACTORY=lgpio is set in each
# systemd template under code/systemd/.
for unit in bridge coordinator coordinator-b coordinator-c si-gpio-safe-state; do
  grep -q "Environment=GPIOZERO_PIN_FACTORY=lgpio" "/etc/systemd/system/$unit.service" \
    || die "rendered $unit.service is missing GPIOZERO_PIN_FACTORY=lgpio; check code/systemd/$unit.service"
done
# Boot-time safe state is always enabled: re-running this script
# re-enables an already enabled unit, which is a no-op.
sudo systemctl enable si-gpio-safe-state.service >/dev/null

if [[ $KIOSK == 1 ]]; then
  say "Kiosk units (Chromium for the mini screen and the monitor)"
  CHROMIUM_FOUND=0
  for candidate in chromium chromium-browser google-chrome google-chrome-stable; do
    command -v "$candidate" >/dev/null 2>&1 && CHROMIUM_FOUND=1 && break
  done
  if [[ $CHROMIUM_FOUND == 0 ]]; then
    echo "WARN: no Chromium binary found; install it on the Pi before enabling the kiosk units (sudo apt install chromium)"
    [[ $ENABLE == 1 ]] && die "cannot enable the kiosk with no Chromium installed"
  fi
  chmod +x "$CODE_DIR/deploy/kiosk.sh"
  for unit in kiosk-mini kiosk-monitor; do
    sed -e "s|@USER@|$RUN_USER|g" -e "s|@CODE_DIR@|$CODE_DIR|g" \
      "$CODE_DIR/systemd/$unit.service" | sudo tee "/etc/systemd/system/$unit.service" >/dev/null
  done
  # Defaults for each screen's display. One file per screen: a shared
  # file cannot hold a per-screen window position. Created only when
  # missing, so a hand edit on the Pi is never clobbered. Confirm the
  # window positions on the real Pi: the two HDMI outputs are arranged
  # by the Pi's display settings, and the monitor's x origin is the
  # mini screen's width to the right when the mini is leftmost.
  # The Pi 5 Bookworm default desktop is Wayland; these units assume
  # X11 (DISPLAY=:0). For Wayland, set SI_KIOSK_OZONE_PLATFORM=wayland
  # and WAYLAND_DISPLAY in the screen's file, or switch the Pi to X11.
  for screen in mini monitor; do
    if [[ ! -f /etc/default/si-kiosk-$screen ]]; then
      sudo tee "/etc/default/si-kiosk-$screen" >/dev/null <<EOF
# SI Console kiosk display for the $screen screen. Sourced by the
# kiosk-$screen unit. Uncomment to override the unit's defaults.
# DISPLAY=:0
# SI_KIOSK_CHROMIUM=chromium
# SI_KIOSK_POSITION=0,0
# SI_KIOSK_OZONE_PLATFORM=wayland
# WAYLAND_DISPLAY=wayland-1
EOF
    fi
  done
  sudo systemctl daemon-reload
fi

say "Free smoke check (no paid calls)"
# The gate used to be the full smoke check, which FAILs t0/t2 with
# no provider keys in .env, so a fresh Pi could never enable the
# services at all, even though the console runs offline (replay,
# typed intake, vault, screens). Gate --enable on --minimal (prices,
# strings, GPIO backend) instead; the full check is advisory here.
SMOKE_OK=1
(cd "$CODE_DIR" && .venv/bin/python -m si_console.smoke --minimal) || SMOKE_OK=0
(cd "$CODE_DIR" && .venv/bin/python -m si_console.smoke) \
  || echo "WARN: full smoke check failed (provider keys / tiers); services can still start offline, fill in keys before the booth"

if [[ $ENABLE == 1 ]]; then
  [[ $SMOKE_OK == 1 ]] || die "minimal smoke check failed; fix it before enabling the services"
  say "Enabling services"
  sudo systemctl enable --now si-gpio-safe-state.service
  sudo systemctl enable --now bridge.service coordinator.service
  systemctl --no-pager --lines=0 status bridge.service coordinator.service || true
  # Start the kiosk too when its units are installed, even when this
  # run did not pass --kiosk: a plain --enable is how services are
  # started (README step 5), and installed kiosk units must not stay
  # dark because the flag was left off this time.
  if [[ -f /etc/systemd/system/kiosk-mini.service && -f /etc/systemd/system/kiosk-monitor.service ]]; then
    say "Enabling kiosk units"
    sudo systemctl enable --now kiosk-mini.service kiosk-monitor.service
    systemctl --no-pager --lines=0 status kiosk-mini.service kiosk-monitor.service || true
  fi
else
  say "Done. Next:"
  echo "  1. one live call per model:  cd $CODE_DIR && .venv/bin/python -m si_console.smoke --live"
  echo "  2. start services:           bash $CODE_DIR/deploy/install_pi.sh --enable"
  if [[ $KIOSK == 1 ]]; then
    echo "  3. start the kiosk:           bash $CODE_DIR/deploy/install_pi.sh --kiosk --enable"
  else
    echo "  3. install the kiosk:          bash $CODE_DIR/deploy/install_pi.sh --kiosk (then --kiosk --enable to start it)"
  fi
fi
