#!/usr/bin/env bash
# SI Console Pi installer. Run on the Pi, from anywhere, as your normal
# user (not root). It uses sudo only for apt and systemd.
#   bash code/deploy/install_pi.sh            install, check, do not start
#   bash code/deploy/install_pi.sh --enable   also enable and start services
#   bash code/deploy/install_pi.sh --kiosk    also install the Chromium
#       kiosk units for the mini screen and the monitor (needs a desktop;
#       confirm the window positions on the real Pi)
#   bash code/deploy/install_pi.sh --kiosk --enable   install and start the kiosk too
# Steps: system packages, venv (with system site packages, so gpiozero
# can use the Pi 5's python3-lgpio), Python deps, vault folders, .env
# check (exists, LF line endings, chmod 600), clock check, systemd units
# rendered for this user and path, then the free smoke check. It never
# prints a key and never sends a paid API call; run the live check
# yourself: .venv/bin/python -m si_console.smoke --live
set -euo pipefail

ENABLE=0
KIOSK=0
for arg in "$@"; do
  [[ "$arg" == "--enable" ]] && ENABLE=1
  [[ "$arg" == "--kiosk" ]] && KIOSK=1
done

CODE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="$(id -un)"
say() { printf '\n== %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ "$RUN_USER" != "root" ]] || die "run as your normal user, not root (sudo is used where needed)"
[[ -d "$CODE_DIR/si_console" ]] || die "cannot find si_console/ under $CODE_DIR"

say "System packages"
sudo apt-get update -qq
sudo apt-get install -y -qq python3-venv python3-pip python3-lgpio git-lfs >/dev/null
git -C "$CODE_DIR/.." lfs install --local >/dev/null 2>&1 || true

say "Python venv in $CODE_DIR/.venv"
if [[ ! -x "$CODE_DIR/.venv/bin/python" ]]; then
  python3 -m venv --system-site-packages "$CODE_DIR/.venv"
fi
"$CODE_DIR/.venv/bin/pip" install -q --upgrade pip
"$CODE_DIR/.venv/bin/pip" install -q -r "$CODE_DIR/requirements.txt"
"$CODE_DIR/.venv/bin/python" -c "import lgpio" 2>/dev/null \
  || echo "WARN: lgpio not importable in the venv; GPIO will not work (apt python3-lgpio)"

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
for unit in bridge coordinator; do
  sed -e "s|@USER@|$RUN_USER|g" -e "s|@CODE_DIR@|$CODE_DIR|g" \
    "$CODE_DIR/systemd/$unit.service" | sudo tee "/etc/systemd/system/$unit.service" >/dev/null
done
sudo systemctl daemon-reload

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
SMOKE_OK=1
(cd "$CODE_DIR" && .venv/bin/python -m si_console.smoke) || SMOKE_OK=0

if [[ $ENABLE == 1 ]]; then
  [[ $SMOKE_OK == 1 ]] || die "smoke check failed; fix it before enabling the services"
  say "Enabling services"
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
