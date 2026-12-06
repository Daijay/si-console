# Dec 9 demo script

Demo day is Dec 9, 2026, the day after assembly. The console must run
with no laptop and no manual fix. Total run time about 12 minutes.
Each step lists the expected screen state. If a step fails, go to
docs/FAILURE_MODES.md, do not improvise a fix on stage.

## 0. Power on (2 minutes before the audience arrives)

1. Plug in power. The Pi boots, systemd starts bridge, coordinator,
   kiosk-mini and kiosk-monitor.
2. Mini screen (7 inch, 1024x600) shows the status screen. Monitor
   shows the dashboard. Both come from the bridge on port 8001.
3. Check: mini shows ready, no fault banner. Monitor shows cost $0.00
   of the $5.00 daily cap and no pending approval.
4. If either screen is blank after 60 seconds, see FAILURE_MODES.md
   "kiosk never appears".

## 1. Typed intake (1 minute)

1. On the mini, open the intake box (Ctrl+K) and type `buy XLK`.
2. Expected: a signal task queues. Mini shows the task as queued,
   agent signal, status queued. The console has not run any tool yet.
3. Say: "Typed intake only queues. Nothing runs without approval."

## 2. Approval: green runs it, red blocks it (3 minutes)

1. The coordinator calls the model (DeepSeek, mocked here if the
   venue network is down) and proposes a NEEDS APPROVAL tool call.
2. Mini shows the approval screen: the tool name, the exact arguments,
   and the 120 second countdown.
3. Press green. Expected: the tool runs once, the note goes to done,
   the monitor shows the result and the judge numbers.
4. Queue a second task and press red at the approval screen.
5. Expected: the tool never runs, the task is blocked with
   HUMAN_REJECT, the monitor shows the rejection.
6. Say: "Green is the only way a risky tool runs. Red and the 120
   second timeout both mean no."

## 3. Kill switch (1 minute)

1. With a task working, press the kill button.
2. Expected, within a second: every LED off except the red button LED
   solid on, both screens show frozen, the coordinator stops before
   any further model call.
3. Press resume (the documented resume step) to leave the killed state.
4. Say: "Kill overrides everything, including an approval that is
   already pending."

## 4. Sector rotation paper sim (3 minutes)

1. Run one weekly checkpoint of the sector rotation sim (paper only,
   no real money, no live orders).
2. Expected: the monitor shows the checkpoint date, the proposed
   move, confidence and entropy, and the approval state.
3. Press green to run the move, or red to reject it. The ledger
   records executed or HUMAN_REJECT.
4. Say the honest numbers: judging window Jul-Dec 2022, strategy
   +1.0% vs SPY -1.1%; Jul-Dec 2023, +7.3% vs SPY +8.0%. Full year
   2022 -6.1% vs SPY -16.5%; 2023 +11.1% vs SPY +24.4%. It beats SPY
   in the bear year and loses badly in the rally year. No edge claimed.
5. Say: "Fills are next-close, not next-open as the fund does. The
   sim labels that gap in the proposal."

## 5. Telemetry and cost (1 minute)

1. Monitor shows today's spend, call count, routes and the newest
   judge metrics.
2. Say: "The daily cap is $5. When spend reaches it, no paid call
   runs and the coordinator escalates at once. The cap fails closed:
   if spend cannot be read, the call is refused."

## 6. Recovery demo (1 minute)

1. Restart the bridge service (`sudo systemctl restart bridge`).
2. Expected: state comes back from disk, the vault notes are intact,
   the screens show the same task state as before the restart.
3. Say: "The vault is the source of truth. state.json is a cache
   rebuilt from the vault on restart."

## What is NOT in the demo

- No live trading and no real money. The sim is paper only.
- No live model call is required: if DeepSeek is unreachable, the
  coordinator escalates and the sim still runs on its deterministic
  rules. Say so if the network is down.
- No laptop on stage. If anything needs a laptop, the demo has
  already failed; use the recovery steps in FAILURE_MODES.md.
