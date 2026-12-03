# SI Console test plan

What the test suite proves, how to run it, and what it cannot prove
without the physical parts. Last full run: 2026-12-03, loop 4,
598 passed, 2 warnings, Python 3.12.3, laptop, no Pi, no live model.

## Run it on a laptop

From `code/`:

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
```

Expect 598 passed. `pytest.ini` limits a plain `pytest` run to
`tests/`. On Windows use `.venv\Scripts\python`. `gpiozero` is only
needed on the Pi and `python-pptx` only for slides.

## Other checks, same gate

From `code/`:

```
python tools/check_ui_ids.py      # 100 string ids, none missing
python -m si_console.smoke --minimal   # pre-booth check, no network, no model calls
python tools/booth_soak.py 200    # 200 approval cycles on fake pins, no model
```

From the repo root:

```
python pcb/check_nets.py          # 25 nets on the HAT PCB
```

The HAT PCB is not the booth build (perfboard and MOSFETs are), so
the nets check validates the PCB files, not the demo wiring.

## What the suite covers

44 test files in `code/tests/`, all simulated: no Pi, no live model,
no network except mocked HTTP.

Approval, guard, kill switch:

- `test_approval_gate.py`, `test_guard.py`, `test_safety_guards.py`,
  `test_stress_freeze.py`, `test_watchdog_loop.py`

Coordinator, routing, dispatch:

- `test_coordinator_loop.py`, `test_coordinator_validation.py`,
  `test_loop3.py`, `test_worker_dispatch.py`, `test_live_flow.py`,
  `test_router.py`, `test_judge_backup.py`

Vault and task notes:

- `test_vault_write.py`, `test_vault_bootstrap.py`,
  `test_regression_bugpass.py`, `test_regression_r3.py`,
  `test_review_fixes.py`, `test_policy_and_replay.py`

Tool bodies and validation:

- `test_tool_runtime.py`, `test_signal_status.py`, `test_redact.py`,
  `test_config_env.py`, `test_sync_env.py`

Models, search, smoke:

- `test_deepseek_client.py`, `test_provider_lists.py`,
  `test_websearch.py`, `test_dec9_software.py`, `test_smoke.py`

Sector rotation sim and replay:

- `test_sector_rules.py`, `test_sim.py`, `test_replay.py`

GPIO and hardware, all on FakeGPIO or simulated pins:

- `test_gpio_map.py`, `test_gpio_layer.py`,
  `test_gpio_real_backend.py`, `test_gpio_safe_state.py`,
  `test_minimal_build.py`

UI, kiosk, telemetry, voice:

- `test_ui_bridge.py`, `test_ui_dec9.py`, `test_ui_reason_strings.py`,
  `test_kiosk.py`, `test_boot_to_demo.py`,
  `test_telemetry_completeness.py`, `test_telemetry_entropy.py`,
  `test_stt.py`

## Pi-only checks (not in this suite)

Run these on the Pi on Dec 8, with the bridge stopped where noted.
See `docs/DEC8_BENCH_CHECKS.md` for the pin list and
`docs/BOOT_CHECKLIST.md` for the order.

1. `bash code/deploy/install_pi.sh --enable` (gated on smoke
   `--minimal`, not the full smoke).
2. `.venv/bin/python -m si_console.smoke --live` sends one tiny call
   per model. Cost is shown first, and it asks before sending.
3. `.venv/bin/python -m si_console.gpio_test` with the bridge
   stopped. Press each button when asked. Confirm every LED lights.
4. `arecord -l`, set `SI_STT_MIC` to the USB mic card.
5. Confirm the session: Wayland (set `SI_KIOSK_OZONE_PLATFORM` and
   `WAYLAND_DISPLAY` in the kiosk env files) or X11 via
   `raspi-config`. Confirm both windows appear on the right screens,
   mini at 0,0 and monitor at 1024,0.
6. Run one Zhipu search and one Bocha search. Use whichever works.
7. Power cycle. Confirm both screens come up with no laptop and no
   manual step. Press green, red and kill once each.

## What this plan does not cover

- No live model call is tested here. DeepSeek, the judge, and the
  Bailian backup are unproven without keys.
- No live pin, button, LED, or kiosk window is tested here. All of
  that is simulated or FakeGPIO.
- The STT model is unpicked. Faster-whisper base is a default, not
  a bench result. The first PTT press downloads the model.
- Bocha is wired but unproven without a real key in China.
- The external-agent claim flow has not been tried with a real agent.
- Wayland vs X11 and monitor placement are unverified until the Pi
  bench check.
- Python on the Pi is 3.11; the suite here runs on 3.12.3.
- The sim fills at the next trading day close, because no open
  prices are bundled. The fund fills at the next open.

## When to re-run

- After any code change: the full `pytest -q` run.
- After editing `dashboard/strings.json`: regenerate with
  `python dashboard/mockups/tools/build.py`, then
  `python tools/check_ui_ids.py`.
- After refreshing `data/market/` CSVs: re-run the tests; the
  lookahead test reads those files.
- On the Pi after install: smoke `--minimal`, then the Dec 8 checks
  above. Run the smoke check again in Shenzhen before the booth opens.
