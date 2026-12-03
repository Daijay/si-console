# SI Console code

Python code for the SI Console. It is tested on a laptop with the model
APIs mocked. Nothing here has been run on the Raspberry Pi yet.

## What is built

- Coordinator (`si_console/coordinator.py`): picks up queued task notes, calls
  the model, validates tool calls against a fixed menu, runs GUARD, stops at
  3 rounds and writes an escalation note. A NEEDS APPROVAL call writes
  `approval_request.json` and waits for the note: green runs it, red or 120 s
  (HUMAN_TIMEOUT) never does. It then runs the tool body in
  `tool_runtime.py`: after validation, GUARD and green, vault reads and
  writes use the path guard, shell runs one allow-listed command, scripts
  are called in process, and the rules engine ranks sectors from the
  committed price CSVs in `data/market/`.
- Guard (`si_console/guard.py`): kill switch, role, approval and risk checks,
  plus the shell command allow list.
- Router (`si_console/router.py`, `models.py`, `chat_client.py`,
  `deepseek_client.py`): rules-only tier routing with a judge tie-break, and
  model tiers with fallback. The coordinator loop calls the router's
  worker dispatch through the fixed menu action `dispatch_worker`,
  gated by validation, GUARD and a green press.
- Judge (`si_console/judge.py`): typed choice decisions from Jev, direct from
  TypeSafe (`api.typesafe.ai/v1/systemone`); OpenRouter is the alternate route.
  If Jev does not respond in 5 s, a small Qwen model on the Bailian HK key
  (`QWEN_JUDGE_MODEL`) answers instead.
- GLM runs 5.3 Flash (`glm-5.3-flash`) until the GLM 5.4 API is out.
- Smoke check (`si_console/smoke.py`): free key and model-id checks, and opt-in
  one-call-per-model live checks. `deploy/sync_env.py` updates an old `.env`.
- Telemetry (`si_console/telemetry.py`): SQLite log of routes, judge calls and
  model calls. The daily cost cap (`DEEPSEEK_DAILY_CAP_USD`, default $5)
  is enforced in `models.complete`: when today's spend reaches the cap,
  the call raises COST_CAP_HIT before any slot runs, and the coordinator
  escalates at once instead of retrying.
- Bridge (`si_console/bridge.py`): token-protected HTTP API for external
  agents, plus the logic for green, red, kill switch and approval requests.
  It polls `approval_request.json` every 150 ms and owns the 120 s expiry.
  `gpio_layer.py` connects the buttons and LEDs to it when `SI_GPIO_ENABLED=1`
  on the Pi; the logic is tested with FakeGPIO but the wiring still needs the
  bench check. Its vault watcher is started by the bridge lifespan: it
  polls the vault every second and syncs task state to `state.json`,
  so the LEDs and screens follow the vault.
- Voice intent matcher (`si_console/voice_intents.py`): maps text to a fixed
  English and Chinese vocabulary. It takes text as input and does not listen
  to audio.
- Tests (`tests/`): run without a Pi and without API keys.

Supporting files:

- `si_console/`: also has config, errors, task note storage (`vault.py`),
  context compression, tool registry, price-only rules engine, slide
  maker, web search (`websearch.py`: Zhipu on the GLM key), scheduler, state store, GPIO pin map and a GPIO test
  script for the Pi. (The vault search module was deleted in loop 4: its
  only callers were gone and nothing imported it.)
- `systemd/`: bridge and coordinator service units.
- `dashboard/`: `strings.json` (prewritten English and Chinese sentences),
  `theme.css` (colour tokens), and `mockups/` which the bridge serves at `/ui/`.
  The mini and monitor pages poll `/api/ui/state` through `js/live.js`; the
  frozen `states/` pages are review fixtures and keep using `fixtures.js`.
  Regenerate `js/strings.js` and the state pages with
  `python dashboard/mockups/tools/build.py` after editing strings.
- `requirements.txt`, `config.yaml.example`, `.env.example`: pinned versions
  and setting names. No secrets belong in this folder.

## Planned for the build phase

- Status screen UI for the 7 inch 1024x600 mini screen.
- Monitor dashboard.

Speech-to-text is built (see "Push to talk" below), but the model is
still unpicked: the bench test has not run yet, and faster-whisper's
base model is only the default starting point, not a tested choice.

The gaps between the architecture spec and this code are listed under
"Implementation gaps" in `../docs/ARCHITECTURE.md`.

## How to run the tests

From this folder (`code/`):

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python3 -m pytest tests/ -v
```

On Windows use `.venv\Scripts\python`. `gpiozero` is only needed on the Pi and
`python-pptx` only for slides.

`pytest.ini` limits a plain `pytest` run to `tests/`. The hardware check in
`si_console/gpio_test.py` needs a real Pi with the buttons and LEDs wired, so run
it on the Pi on its own: `.venv/bin/python -m si_console.gpio_test`
with the bridge service stopped.

## Trimmed booth build

The build uses green, red and kill buttons plus six IRLZ44N logic-level
MOSFETs driving the LEDs, not a ULN2003. The Pi and PSU come from the
RasTech Amazon kit and the status screen is a 7 inch 1024x600 HDMI panel;
neither needs a code change. Both switch the LED low side and
GPIO HIGH still turns it on, so no software change was needed. PTT, the
language toggle and voice are off by default (`SI_PTT_ENABLED`,
`SI_LANG_TOGGLE_ENABLED`, `SI_VOICE_ENABLED`); typed intake is the input path.
The STT code is kept, not deleted: set `SI_PTT_ENABLED=1` to bind the PTT
button and use the push-to-talk pipeline (see "Push to talk" below). Run
`python -m si_console.smoke --minimal` for a pre-booth check with no
network or model calls. See `bom/BOM_MINIMAL.csv` for the parts actually used.

## Start a live task by typing

From `code/`: `python -m si_console.intake "buy XLK"` (or `"买入 XLK"`). It
queues one signal task with the same fixed vocabulary as voice. It is refused
while the console is frozen or busy. It never approves anything.

## Push to talk

Hold the PTT button to record, release to transcribe and submit. The
recording goes through `arecord` on the USB mic (`SI_STT_MIC`, find it
with `arecord -l` on the Pi), the transcription through
`si_console/stt.py` (faster-whisper by lazy import, `SI_STT_PROVIDER`
and `SI_STT_MODEL`), and the text through the same `intake.submit` as
a typed command. Voice proposes only: it never runs a tool and never
approves anything. When STT is unavailable (faster-whisper not
installed, a bad model id, or arecord missing) the screen says VOICE
OFF and the visitor types the command instead. The heard text is saved
to `state.json` as `last_voice_text`, and the snapshot shows it: the
screen word is VOICE OFF when STT is down and the console is idle, and
the monitor's transcript shows what was heard. A press and release
are guarded by a lock and a state machine (idle, starting, recording,
transcribing), so a release that lands while the recorder is still
starting is remembered and submits, never dropped: a dropped release
would leave arecord running to its 30 s cap and the next hold would
submit stale audio. A kill between press and release stops the
transcription, not just the task. The model is unpicked: the default
is faster-whisper's base model, a starting point, NOT a bench result.
SenseVoice Small is the first model to bench. The real mic and the
real model are the Pi bench check: nothing here has run on a Pi or a
live model yet.

## Stress and soak checks

From `code/`: `python tools/booth_soak.py 200` runs 200 approval cycles
(approve, reject, expire, kill) with fake pins and no model, and checks that
`state.json`, the vault and the request file stay in sync.

Last run 2026-12-03 after merge: 488 passed (13 platform skips on Windows).

## Run the offline replay

From `code/`: `python -m si_console.replay 2020` or `... 2022`. It computes the
ranking from the committed CSVs, writes a recorded sequence to `state.json`,
and the screens show a "recorded run" banner. No API key or network is needed.
The replay is a deterministic script, not playback of a saved recording.

## Run the sector rotation simulation

Paper simulation only, not trading advice and not live trading. From `code/`:

```
python -m si_console.sim 2023
```

It steps through the weekly checkpoints of a year on the bundled price
CSVs in `data/market/` (2019-2023, price only), computes the sector
rotation target for each checkpoint (12-month return, enter top 3,
exit below rank 5, equal weight, one portfolio vol target), and runs
each move through the same coordinator, fixed menu, GUARD and approval
gate as a live task, with a deterministic stand-in model. Each move
waits for a real green press on the console: green runs it once, red
rejects it, kill freezes the run, and a timeout never runs it. The
screens show the checkpoint, the proposed move, the stand-in
confidence and entropy, and the approval state. Each run is recorded
to the JSONL recorder and the paper ledger goes to `sim_ledger.jsonl`
next to it, so it can be replayed with `replay.run_recording()`.

The strategy target comes from `si_console/sector_rules.py`, which
implements the fund config (12-month return, no month skipped,
absolute filter against the T-bill return from the bundled DTB3
series, enter 3 / exit 5, equal weight, 12 percent portfolio vol
target). When that module is missing or its result fails the shape
check, the fallback in `sim.py` runs the same rules and says so in
the proposal. Fills happen at the next trading day close, because no
open prices are bundled (the fund fills at the next open); the
proposal says so. Checkpoints are weekly: the console task governs
cadence, and the fund's month-end decision is the one place the
console differs on purpose. Worker-tier dispatch (`dispatch_worker`)
is not exercised by this sim: it routes through the live router and
model tiers, which the offline sim does not run. It is covered by
the existing tests in `tests/test_loop3.py` only. Use
`--start YYYY-MM-DD --end YYYY-MM-DD` for a different window, and
`--live` only when a real model path and the daily cost cap are
wanted. No data before 1999 is ever used.

What the sim actually returns, on the bundled 2019-2023 prices
(full calendar years, weekly checkpoints, every move green-pressed
in tests): 2022 strategy -6.1% vs SPY -16.5% vs equal weight -9.8%;
2023 strategy +11.1% vs SPY +24.4% vs equal weight +14.6%. It beats
both baselines in the bear year and loses badly in the rally year.
That is the honest result, not a claim of an edge: the overnight
research found no sector rotation rule worth building yet, and this
sim is the console running the agreed ruleset end to end, not proof
that the ruleset wins.

## Refresh the replay prices

The CSVs are committed so the booth needs no network. To refresh them on a
machine that has internet: `python -m tools.fetch_market_data` (from `code/`).
It fetches adjusted closes for SPY and the 11 sector ETFs, 2019 to 2023, into
`data/market/`. Re-run the tests after a refresh: the lookahead test reads
those files.

## Deploy to the Pi
1. On the Pi: `git clone` the repo (then `git lfs pull` if you need the CAD files).
2. Copy your filled `.env` from the laptop (it is not in git):
   `scp code/.env <you>@<pi>:~/si-console/code/.env`
   (an `.env` made from an older template is updated by `deploy/sync_env.py`,
   which the installer runs; your values are kept, the old file is backed up)
3. `bash ~/si-console/code/deploy/install_pi.sh` installs packages and the venv,
   makes the vault folders, locks `.env` (chmod 600, LF endings), checks the
   clock, writes the systemd units for your user and path, then runs the free
   smoke check. It sends no paid API call.
4. `cd ~/si-console/code && .venv/bin/python -m si_console.smoke --live` sends one
   tiny call per model (cost shown first, asks before sending).
5. `bash ~/si-console/code/deploy/install_pi.sh --enable` starts the services
   (refuses if the smoke check fails). It also starts the kiosk units
   when they are installed, even without `--kiosk` on this run.
6. Kiosk (screen autostart): `bash ~/si-console/code/deploy/install_pi.sh --kiosk`
   installs two Chromium kiosk units, `kiosk-mini` (the 7 inch screen, the
   bridge root page) and `kiosk-monitor` (the 15.6 inch monitor,
   `/ui/monitor.html`). They start after the bridge and restart on failure.
   `--kiosk --enable` also starts them (and refuses when no Chromium is
   installed). Each unit gets its own Chromium profile, so the second
   launch opens its own window instead of handing the URL to the first
   instance. The script waits up to 60 s for the bridge and refuses to
   start when it never answers, so the unit restarts instead of painting
   a connection error. The display and window positions live in one env
   file per screen, `/etc/default/si-kiosk-mini` and
   `/etc/default/si-kiosk-monitor` (created only when missing, so a hand
   edit is never clobbered). The window positions are defaults that must
   be confirmed on the real Pi: the two HDMI outputs are arranged by the
   Pi's display settings. The units assume X11 (`DISPLAY=:0`); the Pi 5
   Bookworm default is Wayland, so for a Wayland session set
   `SI_KIOSK_OZONE_PLATFORM=wayland` and `WAYLAND_DISPLAY` in the
   screen's env file, or switch the Pi to X11. Confirm the session and
   the window placement on the real Pi: neither is verified here.
Run the smoke check again in Shenzhen before the booth opens.



