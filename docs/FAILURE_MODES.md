# Failure modes and recovery

What breaks, what the console does on its own, and the exact
operator step. Do not improvise; the recovery step is the whole fix.

## Bridge down

- Console: kiosk.sh refuses to open Chromium for 60 seconds, then
  the unit restarts and tries again. Screens stay blank.
- Operator: `sudo systemctl status bridge.service` for the error.
  A bad `.env` number cannot kill the bridge (numeric env reads fall
  back to defaults). A missing key cannot kill it either. Restart it:
  `sudo systemctl restart bridge.service`.

## Coordinator down

- Console: tasks queue but nothing runs. Mini shows the queued task
  with no progress. No model call happens.
- Operator: `sudo systemctl status coordinator.service`, then
  restart it. Queued tasks are still in the vault and will be
  picked up.

## Model unreachable (no network, DeepSeek down, key wrong)

- Console: the model chain tries each slot, then raises
  EscalationNeeded. The coordinator escalates the task with a reason
  and stops; it does not retry in a loop. The sector sim still runs:
  its rules are deterministic and need no model.
- Operator: nothing to fix on stage. Say the network is down and
  run the sim demo, which needs no model. After the demo, check the
  key and the venue network.

## No network in China (Zhipu unreachable)

- Console: search returns an error dict, never raises, never blocks
  the task. Research search is off; everything else runs.
- Operator: set SI_SEARCH_PROVIDER=bocha and BOCHA_API_KEY in .env,
  restart the bridge, and retry one search. If Bocha also fails,
  demo without search.

## Bad .env value

- Console: numeric settings fall back to defaults with a stderr
  warning. A typo like SI_ROUND_LIMIT=three cannot kill startup.
- Operator: fix the value in .env and restart the service.

## Fresh vault (no tasks folder)

- Console: task writes create their parent folders. Intake on a
  fresh vault queues normally.
- Operator: nothing. If intake still fails, run
  `.venv/bin/python -m si_console.intake "buy XLK"` and read the error.

## Kill active at boot

- Console: boots frozen. Intake is refused with KILL ACTIVE. The
  red button LED stays on. Nothing runs until resume.
- Operator: press resume (the documented resume step), then confirm
  the mini shows ready.

## Monitor not detected / wrong position

- Console: the monitor kiosk window opens at 1024,0. If the Pi
  arranges the displays differently, the window can land off screen
  or overlap the mini by 224 px.
- Operator: check the Pi display settings, confirm the mini is the
  leftmost 1024 px display, and restart the kiosk units.

## Chromium missing or kiosk never appears

- Console: kiosk.sh exits 1 with "no Chromium binary found" and the
  unit restarts. The bridge still answers on port 8001.
- Operator: the installer installs chromium. If it is missing, run
  `sudo apt install -y chromium`, then restart kiosk-mini and
  kiosk-monitor.

## PTT mic missing

- Console: PTT is off by default, so a missing mic changes nothing
  on the demo path. If PTT is enabled, the first press fails with a
  clear error and typed intake still works.
- Operator: `arecord -l`, set SI_STT_MIC to the USB mic card, and
  restart the bridge. Or leave PTT off and use typed intake.

## Cost cap hit

- Console: when today's spend reaches the $5 cap, models.complete
  raises COST_CAP_HIT before any model call runs. The coordinator
  escalates at once instead of retrying. The sim still runs.
- Operator: wait until tomorrow, or raise SI_DEEPSEEK_DAILY_CAP_USD
  in .env and restart the bridge. Never demo with a $0 cap.

## Telemetry database unreadable

- Console: the spend check refuses the paid call instead of
  reporting $0 and letting the cap fail open. The task escalates
  with TELEMETRY_ERROR.
- Operator: check telemetry.sqlite exists and is writable, then
  restart the bridge.

## Poisoned vault note (hand-edited frontmatter)

- Console: the bad note is skipped. Task listing, the kill sweep
  and the coordinator all keep working. The note stays in the vault
  for the operator to fix.
- Operator: open the note, fix the frontmatter field (status, agent,
  type, mode, lang, risk_check, amount, price, priority, round or
  depends_on), and the next listing picks it up.

## Bridge stop leaves LEDs wrong

- Console: on stop, the bridge runs deploy/gpio_safe_state.py: all
  LEDs off, except the red button LED solid on when the console was
  frozen. It exits 0 even if GPIO is unavailable.
- Operator: nothing. If the LEDs stay lit after a stop, the script
  did not run; check the unit's ExecStopPost line.
