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
  model tiers with fallback. The coordinator loop does not call the router's
  worker dispatch yet.
- Judge (`si_console/judge.py`): typed choice decisions from Jev, direct from
  TypeSafe (`api.typesafe.ai/v1/systemone`); OpenRouter is the alternate route.
  If Jev does not respond in 5 s, a small Qwen model on the Bailian HK key
  (`QWEN_JUDGE_MODEL`) answers instead.
- GLM runs 5.3 Flash (`glm-5.3-flash`) until the GLM 5.4 API is out.
- Smoke check (`si_console/smoke.py`): free key and model-id checks, and opt-in
  one-call-per-model live checks. `deploy/sync_env.py` updates an old `.env`.
- Telemetry (`si_console/telemetry.py`): SQLite log of routes, judge calls and
  model calls.
- Bridge (`si_console/bridge.py`): token-protected HTTP API for external
  agents, plus the logic for green, red, kill switch and approval requests.
  It polls `approval_request.json` every 150 ms and owns the 120 s expiry.
  `gpio_layer.py` connects the buttons and LEDs to it when `SI_GPIO_ENABLED=1`
  on the Pi; the logic is tested with FakeGPIO but the wiring still needs the
  bench check. Its vault watcher is not started by the service.
- Voice intent matcher (`si_console/voice_intents.py`): maps text to a fixed
  English and Chinese vocabulary. It takes text as input and does not listen
  to audio.
- Tests (`tests/`): run without a Pi and without API keys.

Supporting files:

- `si_console/`: also has config, errors, task note storage (`vault.py`),
  search, context compression, tool registry, price-only rules engine, slide
  maker, web search (`websearch.py`: Zhipu on the GLM key), scheduler, state store, GPIO pin map and a GPIO test
  script for the Pi.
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

- Speech-to-text. The model will be picked after a bench test.
- Status screen UI for the 5 inch mini screen.
- Monitor dashboard.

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
MOSFETs driving the LEDs, not a ULN2003. Both switch the LED low side and
GPIO HIGH still turns it on, so no software change was needed. PTT, the
language toggle and voice are off by default (`SI_PTT_ENABLED`,
`SI_LANG_TOGGLE_ENABLED`, `SI_VOICE_ENABLED`); typed intake is the input path.
Run `python -m si_console.smoke --minimal` for a pre-booth check with no
network or model calls. See `bom/BOM_MINIMAL.csv` for the parts actually used.

## Start a live task by typing

From `code/`: `python -m si_console.intake "buy XLK"` (or `"买入 XLK"`). It
queues one signal task with the same fixed vocabulary as voice. It is refused
while the console is frozen or busy. It never approves anything.

## Stress and soak checks

From `code/`: `python tools/booth_soak.py 200` runs 200 approval cycles
(approve, reject, expire, kill) with fake pins and no model, and checks that
`state.json`, the vault and the request file stay in sync.

Last run 2026-12-02: 364 passed.

## Run the offline replay

From `code/`: `python -m si_console.replay 2020` or `... 2022`. It computes the
ranking from the committed CSVs, writes a recorded sequence to `state.json`,
and the screens show a "recorded run" banner. No API key or network is needed.
The replay is a deterministic script, not playback of a saved recording.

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
   (refuses if the smoke check fails).
Run the smoke check again in Shenzhen before the booth opens.



