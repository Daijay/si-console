# Boot checklist (Dec 8 assembly, Dec 9 demo)

Work top to bottom. A check fails means stop and fix it there; do
not skip ahead and hope the demo covers it.

## Dec 8: assembly and bench checks

See docs/DEC8_BENCH_CHECKS.md for the pin-by-pin bench checks
(buttons, LEDs, MOSFETs, monitor placement, mic, Chromium, Wayland
vs X11, lgpio). This checklist is the software half.

1. Clone or copy the repo to the Pi. Check out branch
   `feat/dec9-readiness`.
2. Copy `.env.example` to `.env` and fill in the keys (DeepSeek,
   GLM, Bailian, Bocha if Zhipu is unreachable). No key, no model:
   the console still boots and the sim still runs.
3. Run the installer: `bash code/deploy/install_pi.sh --enable`.
   It installs alsa-utils, curl and chromium, builds the venv, and
   gates the enable on `smoke --minimal`. If it dies, read the error;
   it names the missing piece.
4. Run the full smoke check: `.venv/bin/python -m si_console.smoke`.
   With keys missing it exits 1 on the model tiers; that is expected
   and does not block the demo. `smoke --minimal` must pass.
5. Run the tests on the Pi: `.venv/bin/python -m pytest -q`.
   Expect 588 passed. A failure here is a real bug, not a Pi quirk.
6. Run the GPIO hardware test with the bridge stopped:
   `.venv/bin/python -m si_console.gpio_test`. Press each button when
   asked. Confirm every LED lights.
7. Check the monitor position: mini at 0,0 (1024x600), monitor at
   1024,0. If the monitor window overlaps the mini by 224 px, the
   units are stale; reinstall them.
8. Check the mic: `arecord -l` must list the USB mic. Set SI_STT_MIC
   to that card, not `default`. PTT is off by default; typed intake
   is the demo path.
9. Check the session: Pi 5 Bookworm defaults to Wayland. Either set
   SI_KIOSK_OZONE_PLATFORM=wayland and WAYLAND_DISPLAY in the kiosk
   env files, or switch the Pi to X11 with raspi-config. Confirm
   both windows appear on the right screens.
10. Search check: run one Zhipu search, then one Bocha search with
    SI_SEARCH_PROVIDER=bocha. Whichever fails in China, use the other
    on demo day. Neither is required for the sim demo.

## Dec 9: power on to demo ready (5 minutes)

1. Power on. Wait 60 seconds for the bridge (kiosk.sh waits up to
   60 seconds for the bridge before opening Chromium).
2. `systemctl --no-pager status bridge.service coordinator.service`
   shows both active. If either is failed, see FAILURE_MODES.md.
3. Mini screen shows the status screen, monitor shows the dashboard.
4. `curl -fsS http://127.0.0.1:8001/api/ui/health` returns
   `{"status": "ok"}`.
5. Mini shows ready with no fault banner. Monitor shows cost $0.00
   of $5.00 and no pending approval.
6. Type `buy XLK` in the intake box. A signal task queues.
7. Press green on a test approval, then red on another, to prove
   both paths before the audience arrives. Clear the test tasks.
8. Press kill, confirm the freeze, then resume. The console is
   demo ready.
