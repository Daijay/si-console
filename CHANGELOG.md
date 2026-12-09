# Changelog

Dated log of decisions and revisions. Newest first.

## 2026-12-06, LEDs not fitted — LED driver dropped
- The LEDs and their driver were not supplied. They are optional, so they were dropped rather than substituted at the last minute. The six IRLZ44N MOSFETs (and the ULN2003AN before them) only existed to light the LEDs; with no LEDs there is nothing to drive. LED GPIO pins are left unconnected.
- Added `SI_LEDS_ENABLED` (default 0). With LEDs off, the GPIO layer does not build LED objects or run the LED render thread; `render_leds` is a no-op. Buttons, kill watchdog and screens are unchanged. Set `SI_LEDS_ENABLED=1` if LEDs are fitted later, with the existing pin map and no other code change.
- State — approval, working, queued, blocked, done and kill/frozen — is shown on the screens and in `state.json` (the source of truth). Green approve, red reject and the latching kill switch still carry the full gate.
- Updated `BOM_MINIMAL.csv` (driver, LEDs and LED resistors marked `0 / NOT FITTED`), `bom/BOM_NOTES.md`, `docs/GPIO_PIN_MAP.md` and `docs/SI_Console_Detailed.md`. Added smoke tests for the LEDs-on and LEDs-off startup paths.

## 2026-12-06, orchestrator decides its own subagents
- Removed the hardcoded BUILDER/UI/QA sequence. The orchestrator now returns a plan of arbitrary workers: role, prompt and whether each runs before or after the app is built. It can deploy more, fewer or different agents.
- Worker tiers are no longer chosen by a fixed skill mapping. Each worker prompt goes through the router with no skill vote, so the rules and decision model choose the tier. Quadrant labels show the model that actually ran.
- Quadrants are dynamic: the orchestrator quadrant is always present and a new quadrant is created for each worker role it deploys. Roles such as "Frontend Architect", "UI/UX Designer" and "QA & Accessibility Reviewer" appear as separate quadrants.
- QA is no longer forced to run after the app. The orchestrator chooses `before_app` or `after_app`; after-app workers receive the real file summary.
- QA output is captured from any role containing QA or Review and written to `qa.json`, so the pane summary reports real QA findings instead of "pending".

## 2026-12-06, subagent quadrants, model labels and QA
- Each orchestrator now deploys three real subagents through `dispatch_worker`: BUILDER, UI and QA. The orchestrator itself is a T0 model call, with a fallback to the unpinned T0 chain if a pane pin fails.
- Each orchestrator column is split into four visible quadrants: ORCHESTRATOR, BUILDER, QA and UI. No tabs and no hidden pane.
- Every quadrant label shows the model that produced it, for example ORCHESTRATOR · deepseek/deepseek-flash, BUILDER · qwen4-max, UI · deepseek-flash, QA · qwen4-max.
- QA now inspects the real generated files after the UI worker runs. Its checks and fixes are written to `qa.json` and shown in the QA quadrant and the pane summary. QA no longer runs before the app exists.
- Fixed a crash where a non-ASCII provider error killed the orchestrator process before the subagents ran. Subprocess output is decoded as UTF-8 and worker events are written even when a worker fails.
- The agent log area is capped at 300 px; the remaining height goes to the live build previews.

## 2026-12-05, fit-to-screen window and redesigned app styles
- The native window now sizes itself to the actual screen instead of forcing 1920x1080. The three log columns and three live previews all fit without clipping.
- Rebuilt the three calculator concepts: soft/minimal glass card, phosphor terminal with scanlines and glow, and high-contrast kiosk. Type, spacing, contrast and button sizes were compacted to fit the preview.
- Live previews now show the complete app including the last button row and usage line.

## 2026-12-05, live build previews in the bottom half
- The bottom half of the native window now shows three live visual previews, one per orchestrator. Each is a screenshot of the actual generated app, refreshed whenever the orchestrator changes the theme or files.
- The engine compiles the app on every theme change during a run, not only at the end, so the preview updates while the agents work.
- The top half remains the three orchestrator detail columns. The previews are rendered inside the native window; no browser tab is used for the control UI.

## 2026-12-05, demo window fixed to three live orchestrator columns
- The native window now has three columns side by side, one for Pane A, B and C. Each column streams only that orchestrator's real work: model calls, GUARD checks, tool writes, file sizes and final status. No tabs, no hidden pane and no browser control panel.
- Removed the browser demo server entirely. `tools/demo_window.py` is the only control UI.
- Fixed an event feedback loop: terminal lines were being written back into the pane event files, which re-read themselves forever and hung the run on Pane A. Events now come only from the coordinator and tool.
- A per-pane failure no longer stops the other two; results are written even for a partial run. The demo prompt is now applied to every rerun.
- The documented three-part monitor layout (transcript / handoff + event log / approval + cost + judge) is available per pane from the snapshot used by the window.

## 2026-12-03, sector rotation sim: dispatch and fills labelled
- Worker-tier dispatch is not exercised by the sim, stated plainly
  in `sim.py` and `code/README.md`: `dispatch_worker` routes
  through the live router and model tiers, which the offline
  deterministic sim does not run. It stays covered by the existing
  tests in `tests/test_loop3.py` only.
- The fill deviation is now in the proposal itself, not just the
  docs: every sim task note says the fill is at the next trading
  day close while the fund fills at the next open
  (`tests/test_sim.py` proves the wording is there).
- `code/README.md` now reports the real sim numbers, good and bad:
  2022 strategy -6.1% vs SPY -16.5% vs equal weight -9.8%; 2023
  strategy +11.1% vs SPY +24.4% vs equal weight +14.6%. No claim
  of an edge: the overnight research found no rule worth building
  yet, and this sim runs the agreed ruleset end to end.
- No changes to `coordinator.py`, `bridge.py`, `guard.py` or
  `router.py`.

## 2026-12-03, sector rotation sim: one ranking, fund vol target
- The signal step and the proposal now use one ranking: the stand-in
  calls `run_python` with the new `sector_rules` script (added to the
  fixed menu in `tools.py`), which runs the same
  `sector_rules.target_holdings` as the proposal, with the same
  checkpoint and current holdings. The 60-day `rules_engine` ranking
  is no longer part of the sim; it stays for the replay scenarios.
  `tests/test_tool_runtime.py` (+2) proves the two paths agree.
- The fallback vol target is now the fund's: 12 percent annualised,
  max of 21-day and 126-day trailing vol, 0.0 with no estimate (fail
  safe to cash). The 10 percent / 60-day version is gone.
  `tests/test_sim.py` (+3) covers the stand-in call and the vol scale.
- No changes to `coordinator.py`, `bridge.py`, `guard.py` or
  `router.py`. The `tools.py` menu change is one enum entry.

## 2026-12-03, sector rotation sim wired to the real rules
- `si_console/sector_rules.py` now exposes `target_holdings()`, the
  seam `sim.py` was designed for: it calls `decide()`, applies the
  risk layer (`apply_vol_target`, 12 percent vol target), and
  reshapes the result. The sim runs the real rules module now; the
  fallback in `sim.py` is a labelled last resort only, and a test
  proves the integrated run uses `sector_rules` at every checkpoint.
  The T-bill hurdle in both paths comes from the bundled DTB3 series
  (the 0 percent fallback hurdle is gone). `tests/test_sector_rules.py`
  (+5 seam tests) and `tests/test_sim.py` (seam test rewritten for the
  installed module, +1 integration test).
- Checkpoints are weekly: the console task governs cadence, and the
  fund's month-end decision is the one deliberate difference, stated
  in `sector_rules.py`, `sim.py` and `code/README.md`. No changes to
  `coordinator.py`, `bridge.py`, `guard.py` or `router.py`.

## 2026-12-03, sector rotation simulation (paper only)
- New `si_console/sim.py`: weekly paper simulation of the sector
  rotation strategy through the real coordinator, fixed menu, GUARD
  and approval gate, with a deterministic stand-in model and no live
  model or network by default. Each checkpoint proposes a sector move
  and waits for a real green press; red rejects, kill freezes, and a
  timeout never runs the tool. The paper ledger goes to
  `sim_ledger.jsonl`, and the coordinator's JSONL recorder keeps the
  tool calls for replay. Paper simulation only, not trading advice
  and not live trading. `tests/test_sim.py` (11).
- The strategy target comes from the `sector_rules.target_holdings`
  seam when that module exists, and falls back to the fund.yaml
  rules in `sim.py` (12-month return, skip 0, enter top 3, exit
  below rank 5, equal weight, 10 percent portfolio vol target). The
  fallback uses a 0 percent T-bill hurdle and next-close fills,
  because no T-bill series and no open prices are bundled; the
  proposal says so. No data before 1999 is ever used; the loader
  refuses it.
- No changes to `coordinator.py`, `bridge.py`, `guard.py` or
  `router.py`. No new approve/reject/kill routes. The screens show
  the checkpoint, proposed move, stand-in confidence and entropy,
  and approval state through the existing UI snapshot fields.

## 2026-12-03, remaining architecture gaps closed
- `state_machine.py` owns IDLE / RUNNING / AWAITING_APPROVAL / KILLED with legal transitions; kill wins and only RESET leaves KILLED. `ui_snapshot` emits `machine_state`.
- Default deny is on: `config.READ_ONLY_TOOLS` is the only set of tools allowed to run without a green press. A new SAFE tool is blocked until deliberately added.
- `taint.py` records hashes of text from `vault_read`, `read_portfolio`, `web_search` and `fetch_url`; `validate_tool_call` rejects a tainted string used as a tool argument with `TAINTED_INPUT`. Source text itself is unchanged.
- `shell_run` now runs in its own process group (`start_new_session` / `CREATE_NEW_PROCESS_GROUP`), caps at 60 s, and refuses non-zero exit, empty output or more than 200 output lines. Timeout still kills the leader only; group kill is documented as open.
- `recorder.py` appends one JSONL line per validated tool call; `replay.run_recording()` replays them through the same validation, GUARD and approval path. A recorded risky call still needs a green press.
- New read-only endpoints `/api/ui/telemetry` and `/api/ui/worker`, a `/ui/worker.html` worker screen, and a Ctrl+K intake box in `live.js` posting only to `POST /api/ui/intake`. No approve/reject/kill route was added.
- New `tools/arena.py --dry` compares worker tiers with no model calls.
- 488 tests pass after merging Jayden's simulated-test pass (13 platform skips on Windows). `escalate_to_human` as a named fixed-menu action and a historical telemetry chart remain open.

## 2026-12-03, simulated-test pass: config, vault bootstrap, review fixes
- 484 tests pass (was 385 on Dec 2; 441 before this pass). No live model
  or Pi was used: laptop only, mocked providers, fake GPIO.
- Config no longer crashes on a typo in .env: every numeric setting
  (`SI_ROUND_LIMIT`, `SI_BRIDGE_PORT`, `SI_DEEPSEEK_DAILY_CAP_USD`, ...)
  falls back to its default with a stderr warning instead of raising
  ValueError at import and stopping the bridge, coordinator and smoke
  check from starting. `tests/test_config_env.py` (3).
- Fresh-checkout demo paths work: `python -m si_console.replay 2020`
  and `python -m si_console.intake "buy XLK"` used to crash with a
  VaultError traceback when the vault folder (or its tasks/ subfolder)
  did not exist. `vault.ensure_vault()` now creates the folders for
  those two entry points, `write_note` creates a missing tasks/ folder,
  and both CLIs print a plain error and exit 2 on any remaining vault
  failure instead of a traceback. The coordinator, bridge and library
  writes still fail loudly on a missing vault root.
  `tests/test_vault_bootstrap.py` (7).
- Review fixes, `tests/test_review_fixes.py` (33): a poisoned note
  (bad amount, list status, string depends_on) no longer crashes
  `list_tasks` and the kill sweep; `ClaimStore` claims are serialised
  by a lock, so concurrent claims yield exactly one winner;
  `write_note` now enforces the conflict check its docstring always
  promised (a stale copy can no longer resurrect a kill-blocked task);
  the router never returns a tier the pane forbids and skips the paid
  judge call once the cost cap is hit; the cost cap reads spend
  strictly, so a broken telemetry database refuses paid calls
  (TELEMETRY_ERROR) instead of reporting $0 and failing open, and an
  unpriced slot raises in `estimate_cost` instead of costing $0;
  malformed model tool calls are rejected as BAD_JSON, not TypeError;
  the bridge rate limit is per token (as documented) and locked; claim
  failures after the claim roll the claim back; a green press that
  loses a race reports it instead of staying pending; research/report
  reject non-string JSON with 400 and reports to a blocked task with
  409; a corrupt approval timestamp cannot 500 the snapshot; the
  scheduler is idempotent and now actually starts from the bridge
  lifespan, so the daily summary runs.
- `cad/build.py --no-render` used to delete the committed render PNGs
  (the output folder is wiped, then renders were skipped). It now
  stashes and restores them. CAD build verified on Python 3.12 with
  cadquery 2.8.0: all 7 checks pass. Regenerated CAD outputs were not
  committed (the STEP files are Git LFS pointers).
- `.env.example` now documents 11 config names it was missing
  (SI_REPLAY_*, SI_STRINGS_PATH, SI_APPROVAL_PATH, SI_OUTBOX_PATH,
  SI_ZHIPU_SEARCH_TIMEOUT_SECONDS, BAILIAN_DECISION_URL, SI_ENV_FILE).
- Not fixed in this pass (needs a decision, not a patch): a valid
  fixed-menu JSON reply from the model is validated and then discarded,
  burning a round each time; judge calls made outside the router
  (`smoke --live` only) have no cap check.

## 2026-12-03, pivot the parts list away from PiShop
- The PiShop order arrives Dec 9 (travel day), so it is no longer a source. `BOM_MINIMAL.csv` now lists the RasTech Pi 5 8GB starter kit from Amazon for the board, 27W PSU, active cooler, case and two micro-HDMI cables, plus the Waveshare 7inch HDMI LCD (H) 1024x600 as the status screen.
- No software change was needed: any standard HDMI monitor renders the existing pages. The 7 inch panel needs an open frame rather than the case cut for a 5 inch screen.
- The GaN supply must be checked at boot with `vcgencmd get_throttled`; it must return `0x0`. If it undervolts, use the official PSU from the late PiShop order as a spare.
- Platform gates added to Linux-only tests: kiosk bash tests, the Vancouver-timezone test (`time.tzset`) and the directory-symlink guard test now skip on Windows. 428 passed, 13 skipped on Windows; nothing was hidden on the Pi.

## 2026-12-02, loop 3: cost cap, vault watcher, worker escalation (Step 11)
- The daily cost cap is now enforced, not just displayed. `models.complete`
  raises COST_CAP_HIT before any slot call when today's spend (the same
  total the screen shows, `telemetry.daily_cost_usd`) reaches
  `DEEPSEEK_DAILY_CAP_USD` (default $5). The narration tier costs
  nothing and is checked before the cap, so a prewritten sentence is
  never blocked by a spend limit. The coordinator escalates at once
  with COST_CAP_HIT: no retry, no 5 s sleep, no second model call.
  A transient model error still gets its one retry, then API_TIMEOUT
  as before. `dispatch_worker` catches a cap error and returns a
  distinct "cap" status, so the coordinator escalates it with
  COST_CAP_HIT instead of WORKER_ESCALATE.
- The vault watcher now runs. `VaultWatcher.start` spawns a daemon
  poll thread (1 s, idempotent); the bridge lifespan starts it after
  the approval loop and stops it on shutdown. When task notes change,
  the watcher calls `sync_task_state`, so the LEDs and screens follow
  the vault without anyone asking. A scan or sync failure is logged
  and the loop continues; it never kills the bridge.
- A worker escalation is now visible. When `dispatch_worker` returns
  escalate or zero_path, the coordinator blocks the task at once with
  WORKER_ESCALATE or WORKER_ZERO_PATH and writes an escalation note,
  instead of burning the remaining rounds on a worker that already
  refused. The model is called once. Three new reason codes
  (COST_CAP_HIT, WORKER_ESCALATE, WORKER_ZERO_PATH) are added to
  `vault.REASON_CODES` and to `strings.json` (EN and ZH), so the
  screens can render them.
- New tests: `tests/test_loop3.py` (14): daily cost sums today only,
  daily cost counts an evening call stamped the next UTC day, daily
  cost counts past 500 rows, complete raises COST_CAP_HIT over the cap,
  complete below the cap calls the slot, narration ignores the cap,
  coordinator escalates on the cap without retry, coordinator still
  retries other model errors, watcher start and stop, watcher scan
  syncs a task to state.json, dispatch_worker escalate blocks the task
  with WORKER_ESCALATE, dispatch_worker zero_path blocks with
  WORKER_ZERO_PATH, dispatch_worker cap hit escalates with
  COST_CAP_HIT, another tool returning status "escalate" as data does
  not block the task.
  `tools/demo_loop.py` gains steps 10 (cost cap) and 11 (watcher).
  Demo loop is now 11 steps.
- 385 tests pass (was 371 after loop 2). The push for loops 1, 2 and 3
  is still pending Jayden's approval; nothing has been pushed.
- Hostile review of the loop-3 diff found 3 blockers, all fixed and
  verified with the reviewer's own repro scripts: (1) the cap was
  blind after 16:00 local, because record() stamps ts in UTC but
  daily_cost_usd matched a local date prefix; fixed with a UTC window
  for the local day and one SQL aggregate (telemetry.daily_spend),
  which the screen now reads too, so the screen and the enforcement
  can never disagree; (2) the cap undercounted past 500 rows, because
  daily_cost_usd summed rows(limit=500) and the screen rows(limit=200);
  fixed by the same SQL aggregate, no row limit; (3) a worker cap hit
  was laundered into WORKER_ESCALATE; dispatch_worker now returns a
  distinct "cap" status and the coordinator escalates it with
  COST_CAP_HIT. Also fixed: the watcher test no longer touches the
  real code/state.json (temp state store in the fixture); the cap
  tests and demo step 10 stamp UTC and include an 18:00 local evening
  row; the worker-escalation check is gated on dispatch_worker only
  (another tool returning status "escalate" as data cannot block a
  task); a cap of 0 is documented as "spend nothing" in config.py and
  .env.example; VaultWatcher.stop only clears _thread when the join
  succeeded, so a stuck thread cannot be orphaned and doubled; the
  watcher settle is now a real one-poll deferral (the 200 ms check
  could never fire on a 1 s poll); demo Env.close restores
  TELEMETRY_PATH and the cap. The reviewer also noted the cap is a
  "stop starting new calls" gate, not a hard spend ceiling, and the
  config comment now says so.

## 2026-12-02, loop 2: push to talk, screen autostart (Step 10)
- New `si_console/stt.py`: hold the PTT button to record (arecord on
  the USB mic), release to transcribe and submit through the same
  `intake.submit` as a typed command. The transcriber is provider
  neutral; faster-whisper is the only backend, by lazy import, so a
  missing install reports STT unavailable instead of crashing. The
  model is cached after the first load, so a second press does not
  reload it. The heard text is saved to `state.json` as
  `last_voice_text`. When STT is unavailable the screen says VOICE
  OFF (the `ui_w_novoice` sentence) and the visitor types the command
  instead. A press while frozen does nothing, and a press during
  transcription is dropped instead of starting a second recording.
  The model is unpicked: the default is faster-whisper's base model,
  a starting point, NOT a bench result. SenseVoice Small is the first
  model to bench. The real mic and the real model are the Pi bench
  check: nothing here has run on a Pi or a live model yet.
- `gpio_layer.py` now binds the PTT release as well as the press, and
  takes an injectable recorder for tests. The press edge is recorded
  in `state.json` before the recording starts, so a failed record
  still leaves the edge.
- New screen autostart: `deploy/kiosk.sh` (picks the Chromium binary,
  waits up to 60 s for the bridge to answer, opens the mini page or
  `/ui/monitor.html` in kiosk mode) and two systemd units,
  `systemd/kiosk-mini.service` and `systemd/kiosk-monitor.service`.
  Both start after the bridge and restart on failure. `install_pi.sh`
  gains `--kiosk` (install the units and write one env file per
  screen, `/etc/default/si-kiosk-mini` and
  `/etc/default/si-kiosk-monitor`, with the display defaults, only
  when the file is missing) and `--kiosk --enable` (also start them).
  The window positions are defaults that must be confirmed on the
  real Pi: the two HDMI outputs are arranged by the Pi's display
  settings, and the monitor default assumes the mini screen is the
  leftmost display (800 px wide). The two-screen placement is
  UNVERIFIED.
- New tests: `tests/test_stt.py` (24): transcribe joins segments,
  zh language, empty text, unknown provider, missing faster-whisper,
  record command from config, recorder round trip, double start,
  missing arecord, empty file deleted, submit queues a task, STT
  unavailable shows VOICE OFF, nothing heard, no recording, unmatched
  text refused, PTT press and release through FakeGPIO, press while
  killed does nothing, release during start is not dropped (threaded),
  kill before release does not transcribe, backend error is STT
  unavailable, backend error shows VOICE OFF, outbox failure still
  sets last_error, restart after a natural exit deletes the stale wav,
  stop survives a stubborn process. `tests/test_kiosk.py` (11): both
  units pass `systemd-analyze verify`, wait for the bridge, use the
  wrapper with the right URL per screen, the script rejects a bad
  screen and fails loudly with no Chromium, both shell scripts parse,
  install_pi.sh has the kiosk flag, the script refuses a dead bridge,
  the screens use separate profiles, the units have separate env
  files. The demo loop gains step 9 (push to talk with a fake mic
  and transcriber): 9 steps, all pass.
- 371 tests pass (was 357 after loop 2 round 1, 332 after loop 1).
- Round 2 (hostile review fixes): a release that lands while the
  recorder is starting is remembered and submits, never dropped
  (a lock plus a state machine replaces the shared boolean, which two
  threads could both read as free); the screen word is VOICE OFF when
  STT is down and the console is idle, the heard text is in the
  snapshot's `said`, and the monitor's transcript shows it (the
  outbox id alone reached no screen); each kiosk screen gets its own
  Chromium profile, so the monitor opens its own window instead of
  handing the URL to the mini instance and exiting 0 unsupervised;
  kiosk.sh refuses to start when the bridge never answers; a kill
  between press and release stops the transcription; backend errors
  (bad model, failed download, corrupt wav) are STT unavailable, not
  a crash; the state write for VOICE OFF happens before the outbox
  publish, so a failing outbox cannot swallow it; a re-press after
  arecord exits on its own deletes the stale wav, and stop() survives
  a process that will not die; each unit sources its own env file
  (`/etc/default/si-kiosk-mini`, `/etc/default/si-kiosk-monitor`), not
  one shared file that cannot hold a per-screen position; `--enable`
  starts installed kiosk units even without `--kiosk`, and `--kiosk
  --enable` refuses when no Chromium is installed; the STT env names
  are read by `config.py`, so the `.env.example` header is true again.
  The Wayland question is not solved: the units assume X11
  (`DISPLAY=:0`), the Pi 5 Bookworm default is Wayland, and
  `SI_KIOSK_OZONE_PLATFORM` plus `WAYLAND_DISPLAY` are the escape
  hatch. Confirm the session and the window placement on the real Pi.
- Rebased onto the trimmed booth build (commit f858726, Dec 2):
  Christopher cut PTT, the language toggle and voice to remove
  delivery risk (`SI_PTT_ENABLED`, `SI_LANG_TOGGLE_ENABLED`,
  `SI_VOICE_ENABLED`, all off by default) and switched the LED driver
  from a ULN2003AN to six IRLZ44N MOSFETs (GPIO HIGH still turns the
  LED on, no pin change). The STT code from this loop is kept, not
  deleted: the GPIO layer binds the PTT button only when
  `SI_PTT_ENABLED=1`, `speak_sentence` returns `voice_disabled` when
  voice is off, and the bridge drains stale speech events. The tests
  and the demo enable the PTT and toggle flags explicitly. The loop-1
  approval hardening and the loop-2 STT/kiosk work are unchanged by
  the rebase; the only new code from the trimmed build is the enable
  flags, the MOSFET driver label, `smoke --minimal`, and
  `bom/BOM_MINIMAL.csv`.
- Limit: software under fake pins, a fake mic and a fake transcriber.
  The Pi bench check (real mic, real faster-whisper model, real
  Chromium on both screens) is still required. Cost cap enforcement
  and the vault watcher start are still open (loop 3).

## 2026-12-02, trimmed parts list and MOSFET LED driver
- The ULN2003AN was replaced by six IRLZ44N logic-level N-channel MOSFETs, one per LED. Both switch the LED low side and GPIO HIGH still turns it on, so no GPIO or pin change was needed. `config.LED_DRIVER` labels the driver for the smoke check only; no code branches on it.
- PTT, the language toggle and voice hardware were cut to remove delivery risk. `PTT_ENABLED`, `LANG_TOGGLE_ENABLED` and `VOICE_ENABLED` are off by default: the GPIO layer binds only green, red and kill, `speak_sentence` returns `voice_disabled` without queueing, and the bridge drains stale speech events without writing them to state. Typed intake remains the input path.
- Added `python -m si_console.smoke --minimal`: checks replay CSVs, GPIO config and strings with no network and no model calls.
- Added `bom/BOM_MINIMAL.csv` for the parts actually being built; `BOM.csv` stays unchanged as the funding record. Voice parts are deferred until an STT model is chosen, not cancelled.
- Updated the pin map and README for the MOSFET wiring. 364 tests pass (was 356).

## 2026-12-02, loop 1: signal can finish, watchdog runs, demo loop (Step 9)
- **Real bug fixed:** `tool_runtime.update_task_status` returned the
  `TaskNote` object in its result dict, and the coordinator logs every
  tool result with `json.dumps`. The loop crashed with TypeError, so no
  task could ever be marked done through the coordinator: serve_forever
  caught it as a generic failure and blocked the task instead. The body
  now returns plain strings (new_status, reason). Found by the new
  end-to-end script, not by inspection.
- Signal role may now call `update_task_status` (`tools.py`). Without it
  a signal agent could never mark its own task done and escalated at the
  round limit. Done on an order task still needs a green press for every
  role (tag_for_status), and signal still may not run shell commands or
  make slides.
- `serve_forever` now calls `stuck_watchdog` every 30 s. The watchdog
  existed and was tested directly, but the service loop never invoked
  it, so a task stuck in working stayed working forever. A watchdog
  failure is logged, never fatal to the loop. It is skipped while
  killed: the bridge already blocks every working task when the kill
  flips, and a watchdog write mid-freeze would race it for the reason
  code. The watchdog also re-checks kill state before each write, so
  a kill landing mid-sweep wins deterministically.
- **Hostile review fixes, round 2 (2 blockers):** an approval is now
  bound to the exact action it was granted for, not just the task.
  `GuardState` carries approved_tool and approved_args, set by
  `_await_approval` when a press resolves the request and checked by
  the fast path. `_await_approval` only accepts an approval when its
  own request file is gone, so a press for an earlier tool that then
  failed cannot satisfy a later request. A failed tool does not spend
  the approval, so the same call may be retried, but no other call
  may use it. `vault_write` to a task note is refused outright, own
  or foreign: the resolved path is checked, so a symlink, ./, .. or
  backslash spelling cannot smuggle it past the guard. Task notes are
  changed only through `update_task_status` and `create_task_note`.
  Creating a child task is allowed, acting for it is not.
- **Hostile review fixes, round 2 (should-fix):** blocked and done
  stay terminal, and a same-status write no longer rewrites the
  reason code (first reason wins: a kill stays KILL_SWITCH).
  `_escalate` returns early on a done task and skips the status
  write on an already-blocked one. The bridge claim-release only
  re-queues a working task and only swallows bad_status; other vault
  errors surface. The coordinator re-checks kill state and the note
  status right before running a NEEDS APPROVAL tool. A failed spend
  write retries the log record once, so a retry can see the tool
  already ran (round 5 changes what it raises: see below).
  A non-plain tool result is flagged in the log instead of silently
  stringified. Replay deletes its old note and recreates it, so a
  second run in the same vault re-runs the script instead of leaving
  the first run's done note in place, and the broad except around its
  status steps is gone.
- **Hostile review fixes, round 3 (2 blockers):** the bridge poll no
  longer treats any approval as granted: it only reports approved
  when approved_at is after the request's requested_at, so a stale
  approval predating the new request leaves it pending and does not
  clear it. And `_await_approval` clears any stale approval and
  re-reads the note fresh before publishing a new request, so a
  press for an earlier tool that then failed can never satisfy a
  later request. The claim-release endpoint re-queues through
  update_status first and only then re-reads and appends the
  CLAIM_RELEASED log, so it never writes back a stale copy that
  would clobber a kill block that landed while the claim was being
  released.
- **Hostile review fixes, round 3 (should-fix):** the kill check now
  runs before every tool call, not only NEEDS APPROVAL ones, so a
  kill landing mid-round stops SAFE tools that create tasks or
  publish messages too. `_killed_in_store` now fails closed on a
  corrupt state.json: StateStore gained read_strict, which raises on
  corrupt JSON (a missing file is still not killed, first boot).
  VaultError can no longer escape run_task: the three unguarded
  sites (the except handler's write, the post-round re-read,
  _escalate's re-read) are wrapped, and a VaultError fails fast with
  VAULT_ERROR instead of burning rounds on a broken vault.
  `_escalate` returns done True for a done task and the note's own
  reason for an already-blocked one. A failed spend write now
  retries the log record once, so a retry can see the tool already
  ran; dispatch_worker is the one non-idempotent tool and a retry
  after a spend failure could still double-spend, flagged for
  Christopher. A same-status reason drop is now visible in the note
  log. Replay deletes the old note only on a duplicate, after the
  new note is built, so a failed replacement cannot lose the old
  one. Non-plain tool results catch ValueError as well as TypeError
  and the warning goes into the note log too.
- **Hostile review fixes, round 4 (1 blocker):** the claim-release
  endpoint now holds `button_lock` across the whole handler, from
  the claim release through the final log write. `on_kill` takes
  the same lock, so a kill cannot land between the re-queue and
  the log write and be clobbered back to queued by the stale copy.
  The re-read before the log write alone was still a window.
- **Hostile review fixes, round 4 (should-fix):** `_await_approval`
  now publishes the request first, then re-reads and clears a stale
  approval only when approved_at is older than the just-written
  requested_at. A press that lands after the request has an
  approved_at newer than requested_at and is kept. A shared helper,
  `approval.approved_timestamp`, parses the press time: it accepts
  an ISO string or a datetime object and rejects naive, unparseable
  or wrong-typed values as stale, which fails closed. The spend
  retry now clears approved_by and approved_at too, so a tool that
  already ran does not leave a live approval behind. A failed spend
  write now raises VaultError, not ToolError, so run_task fails fast
  with VAULT_ERROR instead of burning the remaining rounds (and
  model calls) on a vault that will fail the same way every round.
  The VaultError return path first re-reads the note and reports
  the note's own blocked or done reason when present, not
  VAULT_ERROR. `read_strict` raises ValueError with a clear message
  for a non-dict state file, and `_killed_in_store` logs the
  corrupt-file exception with its path once. `_escalate` wraps its
  update_status: a bad_status (the bridge blocked the task between
  the read and the update) falls through to the escalation note
  with the note's own reason. A circular tool result no longer
  re-raises from the fallback: it falls back to repr. The
  dropped-reason log line says "kept reason none" when the old
  reason is empty. Not done: binding the approval to a unique
  request id instead of comparing wall-clock timestamps. That needs
  a new note field recorded by the bridge on green press, a schema
  change across vault, bridge and coordinator that Christopher owns.
  The timestamp comparison stays the stale-approval defense; the
  risk is a backward clock step making a stale approval look fresh,
  which on one Pi with NTP would need to be minutes long.
- New tests: `tests/test_signal_status.py` (3), `tests/test_watchdog_loop.py` (2),
  `tests/test_safety_guards.py` (18): foreign task id, foreign dispatch,
  foreign and own task-note write, path spellings and symlink, terminal
  blocked/done, first reason wins, second risky call needs a second
  press, stale approval authorises nothing, note approval without a
  binding authorises nothing, stale approval with the live bridge
  poll, stale approval cleared on publish, press after the request
  kept, approved timestamp rejects untrusted values, bridge poll
  ignores a stale approval, fast path earned through _await_approval
  and no new request written for the retries, blocked-task release
  stays blocked with the CLAIM_RELEASED log line, release after a
  real kill returns not released, watchdog skipped while killed,
  watchdog stops mid-sweep when the kill lands. Plus a replay-twice
  test in `tests/test_replay.py`.
  Three approval-gate tests were updated for the deliberate behaviour
  changes, not weakened: the green-press simulations now clear the
  request file the way a real press does, and the already-approved
  test sets the state binding the fast path now requires. The timeout
  test writes to a log path instead of a foreign task note, which the
  guard now rejects before any wait. The second-press and
  stale-approval hooks now approve exactly one request each (once
  flag).
- Corrected stale claims: `code/README.md` said the coordinator loop
  did not call worker dispatch yet; it has since Dec 1. The Dec 1
  CHANGELOG line said 356 tests pass; a fresh run on main as fetched
  collects 308, and the 48-test gap did not reproduce after probing
  38 candidate test filenames (only `tests/test_websearch.py` was
  missing from the fetch). 332 tests pass after this loop.
- Limit: software under fake pins and a mocked model. The Pi bench
  check and the real-loop run with a stand-in model are still required
  before `SI_GPIO_ENABLED=1`. Speech to text, screen autostart, cost
  cap enforcement and the vault watcher start are still open.

## 2026-12-01, stress and freeze pass (Step 8)
- **Real bug fixed:** `on_green_press` had no lock. Eight simultaneous presses all returned "approved" and would each have released the same task. `button_lock` now serializes green, red, kill and `poll_approval`, so one press has exactly one effect whether it comes from GPIO, the poll loop or the API.
- New `code/tests/test_stress_freeze.py` (19 tests): kill mid-approval-wait, kill blocks every working task, claim release, reset-plus-green resume, green at exactly 120 s, both button orders, eight concurrent greens, 100 repeated presses, bridge restart with a stale request, corrupt request, done-task request, rapid kill toggling, round limit, and cost-cap reporting.
- New `tools/booth_soak.py`: 200 cycles of approve/reject/expire/kill with no state or vault drift. Run from `code/`: `python tools/booth_soak.py 200`.
- 356 tests pass locally after merge (was 337).
- Limit: this is software under fake pins and a mocked model. The Pi bench check and the real-loop run with a stand-in model are still required before `SI_GPIO_ENABLED=1`.

## 2026-11-30, GPIO fixes found on simulated pins
- `gpio_layer.py` crashed at start on gpiozero (`when_pressed` is a property). The kill switch was never read, and its polarity was inverted. Buttons could be garbage collected. All fixed.
- The language now follows the toggle position (open EN, closed ZH). A latched or remembered kill is replayed at start so green can resume.
- `gpio_test.py` kill readout polarity and button prompts fixed. `bridge.service` turns LEDs off in `ExecStopPost`. `SI_GPIO_ENABLED` added to `.env.example`.
- New `code/tests/test_gpio_real_backend.py` (gpiozero mock pins). Not yet run on a Pi.

## 2026-11-30, live demo path
- New `si_console/intake.py`: a typed buy or sell command queues a task.
- The bridge copies the live task into `state.json`, so LEDs and screens follow the coordinator. State updates are locked across threads.
- LEDs: working solid, queued slow blink, blocked fast blink, done off.
- Coordinator: a failed tool call no longer writes an old copy of the note over a green press or a kill block.
- `create_task_note` no longer crashes, so one agent can hand a task to the next.
- `run_python` rules_engine accepts the scenario name (2020, 2022) as its default date.
- 325 tests pass. The approve, reject and kill loop was run on mock pins with a stand-in model, not on a Pi or a live model.

## 2026-12-01, worker dispatch (next software step)
- Added `dispatch_worker` to both the fixed menu and the tool registry, tagged NEEDS APPROVAL and restricted to the coordinator. It accepts only a tier (`t1`/`t2`/`t3`), a scoped prompt, a skill from `router.SKILL_TIERS`, and a target task id. No model name or key can be passed.
- `tool_runtime.dispatch_worker` calls `router.dispatch()` only after validation, GUARD and a green press, then writes a worker note to the vault. Escalation and zero-path replies are returned as results; an empty reply is a failure, not a success. The target task must exist.
- New `code/tests/test_worker_dispatch.py` (12 tests) covers the allow lists, key leakage, worker note, empty/escalate/zero-path outcomes, and that a timeout never reaches the router. 315 tests pass locally (was 303).
- Spec change: the fixed menu grew by one action. The worker dispatch path now exists; the arena contest runner and dedicated worker screen do not.

## 2026-12-01, offline replay (Step 7)
- New `si_console/replay.py`: `python -m si_console.replay 2020|2022` runs a fixed script against the committed CSVs. Rankings are computed by `rules_engine.rank_sectors` at the scenario date (2020-03-16 or 2022-06-15), so the same files always give the same proposal. No DeepSeek, no network, no Pi.
- Replay writes the same artifacts as the live path (task note, `state.json`, outbox) so the screens need no replay-specific code. It never writes an approval request and never sets `approved_by` in the vault: a recorded "approved" word cannot be mistaken for a green press.
- `ui_snapshot` honours `replay_word` when in replay mode and emits `banner: ui_f_replay`; kill still wins. `live.js` maps `banner`, `sub`, `subParams` and `dots` through to the renderers.
- New `code/tests/test_replay.py` (9 tests) plus a third Node render pass for the replay banner. 303 tests pass (was 294). The Node test now covers approval, judge entropy and replay on the real screen renderers.
- Still undefined: a recorder/player file format. This is a deterministic generated run, not playback of a saved recording.

## 2026-11-30, full-repo audit fixes
- Fixed a syntax error in `monitor.js:103` introduced by the entropy commit: the `stats()` template literal was closed early, so the entire monitor page failed to parse and rendered nothing. Found by extending the Node render test to cover the monitor with a judge object.
- `ui_snapshot` emits `ui_reason_<CODE>` for every task reason, but `strings.json` had only 3 of the 27 valid codes. 24 states would have painted a raw key on the kiosk. Added EN/ZH screen text for all 27 codes and a test that checks every emitted id resolves in both languages.
- Strengthened `tools/check_ui_ids.py`: it now derives the dynamic reason ids from `vault.REASON_CODES` instead of regexing an f-string prefix, and scans the JS renderers too. It had been passing while 24 ids were missing.
- Corrected stale README claims: GPIO is connected via `gpio_layer.py` when enabled, and `/ui/` is now served by the bridge.
- 294 tests pass (was 292). The Node render test now covers both screens.

## 2026-11-30, GPIO layer (Step 4)
- New `gpio_layer.py`: the only module that touches pins. Buttons call the existing `bridge.on_green_press`, `on_red_press` and `on_kill`; LEDs render from `state.json`; kill is polled at 100 ms with 0.02 s debounce, not edge triggered. One press is one call, with a re-entrancy guard on top of gpiozero debounce.
- Gated by `SI_GPIO_ENABLED=1`, off by default, so a laptop or the mockup server never touches GPIO. `gpiozero` is imported lazily; a FakeGPIO backend makes the whole layer testable on Windows.
- PTT records an edge to `state.json` for the STT step; the language toggle flips `config.LANG` and the snapshot. Kill overrides all LEDs: status off, red button LED on, green approval LED off.
- Pin numbers remain only in `gpio_map.py`. No approval, reject or kill policy was moved into the GPIO layer.
- New `code/tests/test_gpio_layer.py` (8 tests), including 100 presses with no double execution and the real kill loop. 275 tests pass (was 267).
- Not done: bench check with `python -m si_console.gpio_test`, ULN2003 at 3.3 V, resistor and Vf measurement. Code is ready; hardware is not verified.

## 2026-11-29, Shannon entropy for judge decisions (Jayden)
- `telemetry.sqlite` gains `judge_entropy_bits`, `judge_entropy_norm` and `judge_probability_count`, alongside the confidence column. `telemetry.probability_metrics()` computes normalized Shannon entropy from the decision model's returned option probabilities and refuses incomplete or invalid distributions. The migration now adds every missing column in one pass, so an old Pi database keeps its rows.
- `judge.ask()` records the metrics. `ui_snapshot._judge()` now shows nothing when the newest judge call failed, instead of falling back to an older score, and validates that the score is in 0..1.
- The monitor shows choice uncertainty in EN and ZH, with a separate "unavailable" line when a backend returns no probability map. Diagnostic only: entropy does not affect routing, GUARD or approval.
- 2026-11-30 reconciliation: `dashboard/mockups/js/strings.js` was regenerated from `strings.json`. It had not been regenerated in the entropy commit, so the static pages would have painted the raw id `ui_p_judge_entropy` instead of the sentence. 292 tests pass.

## 2026-11-29, telemetry completeness (Step 6)
- Added a `confidence` column to telemetry, with a lazy `ALTER TABLE` migration on connect so an existing Pi database keeps its rows. `judge.ask()` now records the decision model's self-reported confidence at the single choke point every backend goes through.
- `ui_snapshot` returns `judge{score, tier}` from the newest judge row instead of `null`. `faults.models` now comes from the newest model call plus `state.json`'s `last_error`; a single old failure does not leave the screen stuck, and a later success clears it.
- `faults.net` and `faults.mic` remain false: no probe exists yet, and inventing a fault is worse than admitting none. `faults.cost_cap` and `cost` are computed from real telemetry rows.
- New `code/tests/test_telemetry_completeness.py` (6 tests), including migration of a pre-column database. 267 tests pass (was 261).

## 2026-11-28, live UI bridge (Step 3, software only)
- `GET /api/ui/state` serves the documented snapshot from real `state.json`, the vault, `approval_request.json` and telemetry. Loopback only, no token, no rate limit, read only. No approve, reject or kill endpoint was added.
- Static mount `/ui/` serves the existing mockup pages; `/` opens the mini screen. `js/live.js` maps the live snapshot into the fixture shape and polls once a second. Three missed polls show api-down; a malformed snapshot shows offline, never a stale screen.
- The approval screen now renders `approval.command` verbatim (HTML escaped) on both mini and monitor. Two real bugs found while wiring this: `ui_w_working` was missing from strings.json, and the adapter passed a nested `{id, params}` object where the renderer expects a string id. Both fixed; `tools/check_ui_ids.py` guards the first.
- Added `ui_w_working` to EN/ZH strings, regenerated `strings.js` and the state pages via `build.py`; live.js is included only in the two live pages, never the frozen review pages.
- New tests: `test_ui_bridge.py` (8) plus a Node render test (`js/test-live.js`) that feeds a live snapshot through the adapter and the real `mini.js` renderer. 261 tests pass (was 253).

## 2026-11-28, real tool bodies and replay data (Step 2, software only)
- All 13 tools in the fixed menu now have bodies, called by the coordinator only after validation + GUARD + green. Bodies never re-check policy: vault paths go through the vault guard, shell uses config.ALLOWED_SHELL_COMMANDS via GUARD (no shell process, no second allow list), run_python calls functions in process instead of exec'ing model text, and screen/speech tools only accept ids from strings.json.
- Replay numbers live once in `config.py` (weekly, max 3 sectors, 10% cash, 0 cost, 60 day lookback, env overrides). `rules_engine.py` reads them at call time, so the ranking and the `rules` block it returns cannot drift.
- Committed 12 price CSVs in `code/data/market/` (SPY + 11 sector ETFs, 2019-01-02 to 2023-12-29, 1258 rows each, adjusted close). One-time fetcher at `code/tools/fetch_market_data.py`; no network at booth time. Sample: 2022-06-15 proposes XLE/XLU/XLP at 30% each, 2020-03-16 proposes XLP/XLV/XLK.
- Coordinator writes screen/speech events as ids to `outbox.json`; bridge drains it into `state.json`. The bridge remains the only writer of state.json, so the two services no longer race.
- Failures stay honest: a missing note returns `missing`, not a crash; an unreadable task note logs and runs nothing; an unknown message id is an error, not a raw id on screen.
- New `code/tests/test_tool_runtime.py` (15 tests). 253 tests pass (was 238).

## 2026-11-28, approval gate wired end to end (Step 1)
- The coordinator no longer logs a pause and moves on. On a NEEDS APPROVAL call it writes `approval_request.json` (atomic, coordinator-owned) and polls the task note every 150 ms. Green sets `approved_by: human`; red sets `blocked`/`HUMAN_REJECT`; 120 s sets `blocked`/`HUMAN_TIMEOUT`. Only green runs the tool. Every other exit clears the request and runs nothing.
- The bridge polls the request every 150 ms, owns the 120 s expiry, restores a pending approval after a restart, and clears the request on green, red and kill. `HUMAN_TIMEOUT` added to the reason codes.
- Fail closed: a dead bridge hits the coordinator's 125 s safety deadline; kill mid-wait aborts; a stale pre-kill request can't be approved; a corrupt request reads as no request; a request for a blocked/done task is discarded.
- Decisions: timeout = block, never execute, no revive; one green press approves one task (a later risky call on the same approved task runs without a second press); the bridge owns the clock, the coordinator keeps a later safety deadline.
- New `code/tests/test_approval_gate.py` (15 tests). 238 tests pass (was 223). Two existing tests updated: the pause is now a real wait, and the unapproved order-done case expires instead of raising GUARD.
- Not done yet: GPIO layer (Step 2), demo tool bodies, screen endpoints and UI.

## 2026-11-26, Hy4 on TokenHub, Bailian decision model, live provider test
- First live run with the team's keys: Qwen4 Max and Jev answer; DeepSeek, GLM (and Zhipu search) and MiMo are out of credit; the Hunyuan key is rejected. Smoke check fixes from that run: UTF-8 output on Windows, out-of-credit reported as billing (Zhipu sends it as 429), partly masked keys redacted from provider errors.
- Hunyuan: Tencent moved API keys to TokenHub. Default `HUNYUAN_BASE_URL` is now `https://tokenhub.tencentcloudmaas.com/v1` (Guangzhou; Singapore is `tokenhub-intl`). Keys come from console.cloud.tencent.com/tokenhub/apikey.
- Judge chain is now Jev -> Bailian decision model (`decision-model`, same System One API, Hong Kong, needs `BAILIAN_WORKSPACE_ID`) -> small Qwen chat model (`qwen3.8-flash`, picked by a live probe) -> T2 default.
- Bailian keys and model ids are checked for free through its native `/api/v1/models` list.
- 223 tests pass.

## 2026-11-26, API credits and search provider
- BOM: API credits are now DeepSeek, Zhipu and Qwen, USD 50.00. BC tax 77.00 (12% of 641.67). Fundable total USD 718.67 including tax (was 694.01).
- Removed the second web search provider and its settings. `websearch.py` uses Zhipu only and now also holds `fetch_url`.

## 2026-11-26, BOM in USD
- `bom/BOM.csv` converted from CAD to USD at 1.4296 (Custom PCB 10.84) to match the Fallen submission.
- Fundable rows now carry a one-line purpose note; new BC tax row (74.36, 12% of 619.65).
- Fundable total USD 694.01 including tax. README and BOM notes updated.

## 2026-11-26, Web search on Zhipu (Z.ai)
- Research search now uses Zhipu's Web Search API on the GLM key (`code/si_console/websearch.py`): `POST {GLM_BASE_URL}/web_search`, engine `search_std` (~0.01 CNY per call, `ZHIPU_SEARCH_ENGINE` to change), queries clipped to 70 characters on the mainland endpoint, `search-prime` on a Z.ai key. Results map to the same shape as before (title, url, snippet, date). One retry on a network error; a failure is an error, never an empty result, and never blocks the task.
- Smoke check: shows the search setup and, in `--live`, runs one real search (a failure is a warning).
- Not changed: the BOM line for API credits (needs a source), and the ARCHITECTURE.md PROVIDERS text (owners).
- 207 tests pass (was 195).

## 2026-11-26, Judge backup on Bailian, GLM 5.3 Flash
- Judge chain: Jev (TypeSafe) first; if Jev does not respond in 5 s (timeout, network or HTTP error, unreadable reply), a small Qwen model on the Bailian HK key answers (`QWEN_JUDGE_MODEL`, `SI_QWEN_JUDGE_TIMEOUT_SECONDS=5`). A Jev answer, even low-confidence or a refusal, is final. Both backends only pick offered options; each attempt is logged to telemetry. The smoke check tests each judge on its own; one working judge is enough.
- GLM slot runs GLM 5.3 Flash (`glm-5.3-flash`, $0.15/$0.50 per M) because the GLM 5.4 API is not out yet. Router-owner decision, recorded in `docs/MODEL_TIERS.md`; old `glm-5.4` pins and allowlists map to it.
- 195 tests pass (was 179).

## 2026-11-25, screen UI design and mockups
- Research, direction choice and full screen spec: `docs/UI_RESEARCH.md`, `docs/UI_SPEC.md`.
- Static mockups with fake data for 33 states on both screens in EN and ZH: `code/dashboard/mockups/`; screenshots in `docs/images/ui/`.
- `code/dashboard/strings.json`: added `ui_` screen strings; spoken sentences unchanged. Chinese not reviewed by a native speaker.
- UI skill files added for the screen design workflow.
- Not wired to the console; no change under `code/si_console/`. Missing bridge work is listed in `docs/UI_SPEC.md` section 7.

## 2026-11-25, custom PCB
- Added `pcb/` (SI Console HAT, KiCad 9). Perfboard is the fallback.
- BOM adds 34.68 CAD; fundable total 885.81 CAD before tax.

## 2026-11-25, .env sync, DeepSeek pro removed
- `code/deploy/sync_env.py`: rebuilds an existing `.env` from the current `.env.example`, keeping filled values; removes `DEEPSEEK_MODEL_PRO`; moves a non-OpenRouter key from `OPENROUTER_API_KEY` to `TYPESAFE_API_KEY`; sets `JEV_MODEL=jev-1.14.0` on the TypeSafe route; backs up the old file; never prints key values. `install_pi.sh` runs it.
- `DEEPSEEK_MODEL_PRO` removed from config and `.env.example`: not in the accepted roster (T1 is Qwen4 Max). `.env.example` pre-fills `DEEPSEEK_MODEL=deepseek-flash` (verified 2026-11-23).
- 179 tests pass (was 174).

## 2026-11-24, Provider smoke check, Pi installer, TypeSafe and Hong Kong endpoints
- `si_console/smoke.py`: `python -m si_console.smoke` checks config, panes, DNS, clock skew, and each key and model id through the providers' free `/models` (and TypeSafe `/v1/models`) endpoints. No paid call. `--live` sends one tiny call per model and thinking setting, with tool calling for T0 models, using the same request the router sends. It shows a cost ceiling and asks first. Keys are redacted from all output. Exit 1 if T0 or T2 has no working model.
- Provider errors now include the provider's own message, with keys redacted, so a rejected field or model id is visible.
- Jev goes direct to TypeSafe by default: `TYPESAFE_API_KEY`, `POST https://api.typesafe.ai/v1/systemone`, `JEV_MODEL=jev-1.14.0` (docs.typesafe.ai). OpenRouter remains an alternate route.
- Qwen4 Max defaults to the Hong Kong endpoint (`https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1`), matching the team's Hong Kong region key.
- `code/deploy/install_pi.sh`: apt packages (incl. python3-lgpio), a venv with system site packages, the vault folders, `.env` locked (chmod 600, CRLF/BOM stripped), NTP, and systemd units rendered for the real user and `code/` path. It then runs the free smoke check; `--enable` starts the services only if it passes. The systemd files are now templates; the old ones pointed at the wrong folder and assumed a `pi` user.
- `.gitattributes`: `*.sh`, `*.service` and `.env.example` keep LF endings.
- 174 tests pass (was 163).

## 2026-11-24, BOM: soundbar, spare card, API credits
- Restored the USB soundbar (25.99) and the spare microSD 32GB (27.99); added model and search API credits (40.00).
- Fundable total 851.13 CAD before tax (was 757.15; the printed wedge removal had taken it from 767.15 to 757.15), 953.27 with tax. Over the 800 CAD team limit by 51.13.
- The soundbar is not in the R5 CAD or wiring diagram yet.

## 2026-11-24, resistor, pin and ground reconciliation
- Final values everywhere: COORD green 150 ohm, AGENT 1 white 100 ohm, AGENT 2 blue 100 ohm, GUARD yellow 220 ohm; button LEDs on 5V through built-in resistors.
- `gpio_map.py`, `gpio_test.py`, tests, `GPIO_PIN_MAP.md` (rewritten around one table), Detailed, Overview, Onshape notes, ARCHITECTURE gap rows, BOM notes and the R5 wiring diagram now agree.
- Kill switch, push to talk and EN/ZH toggle grounds go to the perfboard GND bus, fed from Pi pins 6, 9 and 14.
- Closes the gpio_map mismatch noted in the code bug pass.

## 2026-11-24, R5 submission assets
- New R5 wiring diagram `blueprints/R5/wiring_diagram_R5.svg` and `.png` (generator `cad/wiring_diagram.py`).
- R5 hero, front, top and exploded renders copied to `docs/images/`.
- R3 2D drawings in `blueprints/2d/` marked superseded by R5.
- `cad/build.py` no longer deletes other files in `blueprints/R5/` when it copies finals.

## 2026-11-24, Accepted model roster implemented in code
`code/` no longer routes to DeepSeek only. Implements `docs/MODEL_TIERS.md` (requested by Christopher, router owner). 163 tests pass (was 134); every provider is mocked, and no live call has been made yet.
- `chat_client.py`: one OpenAI-compatible client for DeepSeek, Tencent Hunyuan (Hy4), Zhipu GLM 5.4, Alibaba Bailian/DashScope (Qwen4 Max, Singapore endpoint) and Xiaomi MiMo. Per-provider thinking fields; GLM effort capped at `high`. `deepseek_client.py` is now a wrapper over it.
- `models.py`: T0 DeepSeek -> Hy4 -> GLM; T1 Qwen4 Max -> escalate_to_human; T2 Hy4 -> DeepSeek -> GLM; T3 MiMo -> $0 paths. Unconfigured slots are skipped and failures fall back. Arena panes A/B/C: pin or auto, `_FALLBACK`, T2 allowlists (`none` sends work to T1 or $0), `_T1=off`. Old tier names are aliases.
- `router.py`: rules-only routing by skill, keywords and length. Jev breaks ties only between the pane's allowed tiers, with a T2 default. `dispatch()` returns escalation or the $0 path as a result instead of raising.
- `judge.py`: Jev 1.14 through the OpenRouter Decisions API (`POST /api/alpha/decisions`, `choice` questions). A choice outside the offered options, a refusal, or low confidence is rejected.
- `telemetry.py`: SQLite rows for every chat attempt, judge call and route (pane, tier, slot, model, tokens, latency, cost). No prompt text and no keys.
- Coordinator calls T0 through its pane (`SI_COORDINATOR_PANE`). New keys and pane settings are in `code/.env.example`. `telemetry.sqlite`, `state.json` and `claims.json` are gitignored.
- Open: one live call per provider from Shenzhen; Qwen thinking (T1 runs with thinking off until tested); a worker-dispatch action in the fixed menu (needs a spec change); arena contest runner and UI; ARCHITECTURE.md PROVIDERS text still says DeepSeek only (owners to update).

## 2026-11-24, Code bug pass (fail-closed holes)
Review of `code/`. 45 regression tests in `code/tests/test_regression_bugpass.py`; 134 pass (was 89).
- GUARD shell allow list: a prefix match let `ls; rm -rf ~`, `df && curl … | sh`, pipes, redirects and `$(…)` through. Shell control characters are now refused.
- Approval tags: `tag_for_status` existed but the coordinator used the static SAFE tag, so an agent could mark an **order** task done with no green press. New `tools.effective_tag()` reads the target task (fails closed if unreadable). `tag_for_write` now fails closed for paths like `tasks/x.md`.
- `validate_tool_call` claimed to check enums but did not: enums, types, min/max, unknown fields, bool/NaN/inf amounts and `slides/../..` traversal are now rejected.
- Kill/resume (ARCHITECTURE.md state machine: exit KILLED only by switch reset + one green press): releasing the switch auto-resumed the coordinator, and the in-memory pending approval survived a kill so green could approve a stale pre-kill proposal. Added a `resume_required` latch in the bridge and `state.json`; kill clears pending approvals; `request_approval` refuses while frozen; green ignores a still-latched switch and never revives a blocked or done task.
- Coordinator re-reads kill state before every round (a kill mid-task used to wait for the next task) and `serve_forever` survives an unexpected task error (blocks that task, ESCALATE) instead of crash-looping under systemd.
- DeepSeek and web search: httpx transport errors other than connect and timeout now become ModelError or an error dict instead of crashing the loop.
- `fetch_url` SSRF: the substring blocklist missed 169.254.169.254, 172.16/12, IPv6 loopback, 0.0.0.0, hosts resolving to private IPs and redirects, and wrongly blocked public URLs containing `10.`. Every hop is now resolved and must be a global address.
- Voice intents: negations were case-sensitive, so STT text "Don't buy XLK" or "Never buy XLE" became a buy proposal. Reject phrases ("do not approve", "不要这个") were unreachable behind the negation check.
- Rules engine: a sector with no price file got momentum 0 and was proposed in any falling market. No history now means no signal; no SPY history means hold cash.
- Vault: a UTF-8 BOM made a note vanish from `list_tasks`; `depends_on` ids and research `task_id` are validated against the id rule.
- Not changed: `gpio_map.py` still lists AGENT 1 as 220 ohm (R2), while `docs/GPIO_PIN_MAP.md` R4.1 says white, 100 ohm. ARCHITECTURE.md leaves this to Jayden + Christopher to reconcile.
- `.env.example` was documented but never committed (`.gitignore` `.env.*` swallowed it); added with names only. Empty path variables in `.env` no longer resolve to the working directory.
- Removed a duplicate `tier_config` in `models.py`.
- Known, not fixed: no real wait for green inside the coordinator (skeleton logs the pause), DNS rebinding between the `fetch_url` check and connect, `SI_DEEPSEEK_DAILY_CAP_USD` is read but not enforced, claims.json has no file lock.

## 2026-11-25, Model tiers accepted and architecture synced
- `docs/MODEL_TIERS.md`: final roster ACCEPTED. T0 DeepSeek V4.1 Flash -> Hy4 -> GLM 5.4; T1 Qwen4 Max -> escalate_to_human; T2 Hy4 -> DeepSeek V4.1 Flash -> GLM 5.4; T3 MiMo 2.6 Flash -> $0 paths; Jev 1.14 as judge ($0.042/M in, output free). Kimi K3.1 Pro, GLM 5.3 Flash, Agnes, Gemini 4 Neon, Qwen 3.8 27B and Inkling 2 Small culled. GLM 5.4 / 5.3 interim note CLOSED (5.4 benchmarked on KingBench 4: 33.2, 7/19, top open model).
- Added configurable model selection: per-orchestrator pinning (any T0 model or auto) and per-pane T2 worker allowlists. Added booth arena design (3 orchestrator columns, 2 main subagent panes + tab chips, touchpad, isolated sandbox) and cost model (~$0.21–0.39/contest; ~$43–77 for 200 contests over two days; cheapest pinned config ~$5–6).
- Synced `docs/ARCHITECTURE.md` and `docs/ARCHITECTURE_DIAGRAMS.md`: removed stale Kimi/Agnes/GLM 5.3 references, updated all four tier chains and Mermaid diagrams, added Jev judge role. No runtime code changed.

## 2026-11-24, Model tier research (proposed)
- `docs/MODEL_TIERS.md` added as PROPOSED with benchmark data (Artificial Analysis Intelligence Index v5, Arena Agent Arena, KingBench 4) and cull reasoning. Pointer added to `docs/ARCHITECTURE.md`. Superseded by the 2026-11-25 accepted roster.

## 2026-11-23, R5 (open frame)
- Redesign: open-frame cyberdeck, no enclosure. Base plate 330 x 220 mm with the Pi 5, perfboard with ULN2003 and the GPIO breakout exposed on standoffs; separate 300 x 70 mm control strip at a 20 degree slope on two laser-cut brackets; mini screen on a small angled laser-cut stand; monitor behind on its own kickstand. No fan, side walls, lid or back panel.
- Wires modelled as colour-coded tubes following the wiring table; cable-tie slot pairs in the base along the routes.
- Parametric CadQuery rebuilt in `cad/` (same `params.py` / `build.py` / checks setup). Checks: no collisions, holes with 5 mm margins, every part fits a 305 x 406 mm sheet, tabs and slots mate, 50 mm and 75 mm clearances against the base, wire and cable lengths, 15 mm margins on the base. All pass.
- Outputs in `blueprints/R5/`: STEP per part and `si_console_assembly_R5.step`, DXF per laser part and 2 nested sheets, dimensioned drawings (SVG, PDF), renders (hero, front, top, exploded).
- BOM: 5V case fan removed, acrylic buy cut from 6 sheets to a 4-pack (2 needed, 2 spare). Fundable total 767.15 CAD (was 791.33; current total 851.13, see 2026-11-24).
- R4.2 (boxed case) moved to `research/R4.2-boxed/` with its source; git tag `r4.2-boxed`. `blueprints/R4.2/` removed from `blueprints/`.

## 2026-11-23, Architecture visualizations
- `docs/ARCHITECTURE_DIAGRAMS.md`: 9 Mermaid diagrams covering the whole merged v1 architecture (big picture, state machine, end-to-end flow, safety stack, memory/state, providers, offline fallback, external agents, ownership). Each has a per-part DONE/PARTIAL/GAP legend. Indexed in README, llms.txt, INDEX.json. Spec remains authoritative.

## 2026-11-23, Agent architecture v1 (Jayden + Christopher)
- `docs/ARCHITECTURE.md`: authoritative merged v1 agent runtime spec (state machine, flow, safety, memory, providers, offline, external agents, ownership) plus a DRAFT implementation-gap table reconciling it with `code/`. Indexed in `README.md`, `llms.txt`, `INDEX.json`. No runtime code changed by this entry.

## 2026-11-23, R4.2
- Fan grille rule: vent holes are exempt from the 5 mm hole to hole spacing (they still keep 5 mm from the fan screw holes and from panel edges). Tried 4 mm holes with 1.5 mm webs in a staggered pattern across the 37 mm area: 30 holes, 377 mm2, which is 50% of the plain 31 mm opening (755 mm2), under the 60% threshold. Reverted to the single 31 mm opening. The grille is kept as code in `cad/panels.py` and switches in automatically if it reaches 60%.
- All checks pass. Finals now in `blueprints/R4.2/` with `_R4.2` file names; `blueprints/R4.1/` removed.

## 2026-11-23, R4.1
- Back panel: second micro-HDMI cutout removed; new 16 x 10 mm (ASSUMED) cable hole for the mini screen USB power cable from an outside charger. Screen HDMI stays inside the case.
- AGENT 1 white LED resistor set to 100 ohm. `docs/GPIO_PIN_MAP.md` (dated R4.1 section) and the schematic and wiring SVG updated. Closes OPEN 4.
- Fan: 31 mm opening replaced by a grid of 3 mm holes across the 37 mm fan area, 5 mm clear of the screw holes.
- CAD rebuilt: all checks pass. Finals now in `blueprints/R4.1/` with `_R4.1` file names; `blueprints/R4/` removed.

## 2026-11-23, R3 bug fixes (code review)
- Coordinator: `__main__` block moved to end of file (the service crash-looped with `NameError` on `pick_next_task`); `timezone` imported at module level (the stuck watchdog crashed on first run).
- Coordinator: `serve_forever` refreshes kill state from `state.json` each iteration and fails closed when it cannot be read, so a kill reaches the loop.
- Bridge: `on_kill(False)` now writes `kill_active=False` (the screens showed KILL ACTIVE forever after release).
- Vault: `create_task` takes an `initial_status` (default `queued`, validated against `STATUSES`); escalation notes are created `blocked`, so the queue no longer re-runs them and burns API credit.
- Tests: 79 → 89 passed. New `code/tests/test_regression_r3.py` covers all five fixes.

## 2026-11-23, R4 (parametric CAD)
- New `cad/`: CadQuery model driven by one `params.py` (each value tagged VERIFIED, ASSUMED or DESIGN). `python build.py` regenerates everything.
- Outputs in `cad/output/` and copied to `blueprints/R4/`: 26 STEP files plus `si_console_assembly_R4.step`, STL for printed parts, DXF per panel with kerf applied, nested layout on 4 sheets of 12 x 16 inch, dimensioned drawings (SVG and PDF), 6 labelled renders, `CHECKS.md`, `ASSUMED.md`.
- Design changes from R3: window cut to the visible display only with the module mounted under the panel (bezel kept as a switch), no soundbar and no grille, Pi 5 rotated 180 degrees so power and HDMI face the back, AGENT 1 LED white, 40 mm exhaust fan on the back, intake vents low on the sides, 4 rubber feet.
- All 6 required checks pass (collisions, holes, sheet fit, finger joints, button clearances, Pi cable reach). Many dimensions are ASSUMED and must be measured before cutting.
- Official Raspberry Pi 5 STEP downloaded and used only to cross-check the envelope (77 MB, not stored). The Pi model is built from the official mechanical drawing.
- `docs/decisions.md`: OPEN 1, 2, 3 marked R4 decided, OPEN 4 partly, OPEN 5 has a candidate DXF pending review.
- R3 files stay in `blueprints/2d` and `blueprints/3d` as reference.

## 2026-11-23, R3 review (repo created)
- R3 drawings (case panels, schematic, wiring, power, connection) and renders are superseded. The laser cut file must come from Hasan's Fusion model.
- BOM Rev R2.1 finalised with both cuts: no spare microSD, no USB soundbar (monitor speakers over HDMI). Fundable total 791.33 CAD before tax (superseded; current total 851.13).
- R3 review notes logged as OPEN items in `docs/decisions.md`.
- Second drop added: 24 STEP, 6 STL, render, 5 R3 SVGs, code with tests (79 passed), Overview, Detailed, ONSHAPE_IMPORT.

## 2026-11-23, R2.1
- Spare microSD changed from 128GB to 32GB, speaker out of stock so replaced by a soundbar, 5V case fan added, travel adapter moved to REF ONLY.

## 2026-11-22, R2
- New lines: GPIO breakout, M2.5 standoff kit. Microphone link fixed. GPIO map extracted from ARCHITECTURE.md.

## 2026-11-20, R1
- First blueprint, log, open questions and parts list from research round 1 (see `research/`).
