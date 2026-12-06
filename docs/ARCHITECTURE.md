# SI CONSOLE AGENT ARCHITECTURE, MERGED v1 (Jayden + Christopher)

Status: AUTHORITATIVE. Single source of truth for agent runtime design.
Date: 2026-11-23. Owners: Jayden (vault, bridge, GPIO, offline fallback, integration),
Christopher (router, policy, injection guard, telemetry, state machine code).

The text in the sections below is the merged v1 spec as agreed by Jayden and
Christopher. Section "Implementation gaps" at the end is a provisional reconciliation
with the current `code/` skeleton, added by the code review on 2026-11-23. It
does not change the spec. It lists what the skeleton does not do yet.

## STATE MACHINE (from Christopher, authoritative)

IDLE -> RUNNING -> AWAITING_APPROVAL -> RUNNING|IDLE; any state -> KILLED on hardware kill (GPIO22 NC open). KILLED exits only via kill switch reset + one green press, then new coordinator task; never resume half-finished actions. AWAITING_APPROVAL exits on green (execute), red (reject, back to coordinator), or 120s timeout (treated as reject). LEDs and mini screen render state from this machine only.

## FLOW

user input (push-to-talk STT or Ctrl+K text) -> intake (rejects if KILLED or busy) -> ROUTER (rules-only in v1: skill, keywords, length -> tier) -> COORDINATOR (deepseek flash, fixed JSON action menu, max 3 rounds, then escalate_to_human) -> task prompt handed back to ROUTER (rules-only) -> WORKER selected by tier (see MODEL TIERS below) -> TOOL CALL -> POLICY CHECK (default deny; allowlisted read-only tools run immediately; everything else -> AWAITING_APPROVAL with the exact command shown on screen) -> EXECUTE (own process group, timeout) -> VERIFY RESULT (errors, empty output, step limit) -> back to coordinator.

The ROUTER is the only component that selects a model, and it runs twice: once
at intake to pick the orchestrator, and again per task to pick the worker tier
and model. The COORDINATOR never selects models — it decomposes the job, writes
worker prompts, picks from the fixed 12-action JSON menu, and synthesizes
results. The hard thinking is delegated to workers.

### MODEL TIERS (accepted 2026-11-25 — see `docs/MODEL_TIERS.md`)

The authoritative v1 flow above names two tiers (FAST|THINK). The four-tier
roster in `docs/MODEL_TIERS.md` is **ACCEPTED** as of 2026-11-25. It records
model selection for the runtime and the booth arena. Implemented in `code/` on 2026-11-24 (mocked tests only, no live call yet):
`config.py` tier chains and pane settings, `chat_client.py`, `models.py`,
`router.py`, `judge.py`, `telemetry.py`. The PROVIDERS text below still says
DeepSeek only; updating it is the owners' call.

| Tier | Job | Call volume | Quality need | Latency | Cost tolerance |
|---|---|---|---|---|---|
| T0 Orchestrator | plan, write worker prompts, 12-action menu | highest (up to 3 rounds/task) | tool-call discipline, JSON reliability | strict (human at button) | low — cheapest reliable model wins |
| T1 Heavy workers | hard reasoning, escalations | low | frontier | loose | high — rare calls justify $1.50–4.50/M |
| T2 Medium workers | synthesis, slide drafts, multi-step chains | medium | solid reasoning + tool use | moderate | mid — $0.09–2.50/M |
| T3 Small tasks | summaries, formatting, voice hints, search queries | high | minimal | fast | rock bottom, or $0 |

Accepted placement (fallback chains, in order) — all China-reachable:

```
T0 orchestrator : DeepSeek V4.1 Flash -> Hy4 -> GLM 5.4
T1 heavy        : Qwen4 Max -> escalate_to_human
T2 medium       : Hy4 -> DeepSeek V4.1 Flash -> GLM 5.4
T3 small        : MiMo 2.6 Flash -> $0 code paths (voice_intents.py + prewritten narration)
Judge           : Jev 1.14 (typed decisions; ~100ms; not a worker)
```

Each tier's primary is a different provider (DeepSeek / Qwen4 Max / Hy4 / MiMo),
so no single API outage kills two primaries. Dual-role models (Hy4 T0/T2,
DeepSeek T0/T2, GLM 5.4 T0/T2) appear only as backups or secondaries. GLM 5.4 is
benchmarked (KingBench 4: 33.2, 7/19, top open model); the earlier interim note
is CLOSED and GLM 5.3 Flash is permanently culled. Operators can pin any T0
model per orchestrator pane and restrict each pane's T2 worker pool — see
`docs/MODEL_TIERS.md` §"Configurable model selection". All placements are
implemented in `code/si_console/models.py` and `router.py` (2026-11-24).

## SAFETY (merged)

default-deny policy (Christopher) replaces safe-list. Injection guard taints any web or file content and blocks tainted text from becoming tool arguments without approval (Christopher). GUARD is deterministic code, never an LLM. Hardware kill overrides everything at 100ms poll.

No live order-execution path exists in this build: trading is paper only, through the sector sim and the replay engine, and no code path writes executed_at. guard.check_order_execution (approved-by-human, kill off, not already filled, risk not failed) is tested and ready, but nothing calls it in production. The day a real execution path is added, it must call that check before filling, or the double-fill protection is only a story.

## MEMORY AND STATE (from Jayden)

Obsidian-compatible markdown vault is the source of truth for tasks (one note per task, strict YAML frontmatter, depends_on as [[wikilinks]]); state.json is a cache rebuilt from the vault on restart. Telemetry (Christopher) goes to SQLite: route decisions, model, tokens, latency, cost. Vault = what happened; SQLite = how it ran.

## PROVIDERS

v1 runtime is DeepSeek only (flash + pro) plus web search. Claude is NOT on
the critical path and is never called from the booth build. Booth assumes no
Claude access and possibly no internet. The accepted 2026-11-25 roster adds
Qwen4 Max, GLM 5.4, Hy4, MiMo 2.6 Flash as planned workers and Jev 1.14 as a
judge (typed decisions, ~100ms — winner pick, tab promotion, ambiguous routing;
GUARD retains final authority over physical actions). Jev is not a worker and
never bypasses GUARD; the old optional home-only 0.8s shadow-advisor idea is
superseded. The booth has internet; offline replay is only the failure net.

The accepted multi-provider tier assignments (T0 orchestrator / T1 heavy /
T2 medium / T3 small), benchmark data, final culls, per-orchestrator model
pinning, T2 worker allowlists, and the booth arena cost model are recorded in
`docs/MODEL_TIERS.md`. That document is ACCEPTED as of 2026-11-25 for model
selection; it does not change this v1 spec's runtime.

## OFFLINE (from Jayden)

every live run is recorded to the vault. If DeepSeek or network fails, the console switches automatically to recorded runs for the demo scenarios. No feature may require internet at the booth without this fallback.

## EXTERNAL AGENTS (from Jayden)

token-protected bridge API, home LAN only, off in booth. External agents (Hermes first) may claim tasks and write reports or research notes only; they can never approve, execute, propose trades or edit code.

## OWNERSHIP

Christopher owns router, policy, injection guard, telemetry, state machine code. Jayden owns vault, bridge, GPIO, offline fallback, integration. Pin map is `docs/GPIO_PIN_MAP.md` only.

---

## Implementation gaps (provisional, code review 2026-11-23)

The code in `code/` does not yet implement all of the
above. This list is for planning. It does not change the authoritative spec.

| Spec requirement | Current skeleton | Gap |
|---|---|---|
| Explicit IDLE/RUNNING/AWAITING_APPROVAL/KILLED state machine | 2026-12-03: `state_machine.py` owns the four states and legal transitions; kill wins and only RESET leaves KILLED. `ui_snapshot` emits `machine_state`. | LEDs still render from `state.json` fields, not by calling `transition()`. Owner: Christopher. |
| 120 s approval timeout treated as reject | 2026-11-28: the coordinator writes `approval_request.json` and polls the note; the bridge owns the 120 s clock and blocks `HUMAN_TIMEOUT`; green runs, red/timeout/kill never run | None for the gate. GPIO wiring is Step 2. Owner: Jayden. |
| Hardware kill poll at 100 ms | 2026-11-30: `gpio_layer.py` polls the NC kill switch at 100 ms with 0.02 s debounce and calls `bridge.on_kill` only on a transition | Bench check still needed on the Pi. Owner: Jayden. |
| Ctrl+K text intake | 2026-12-03: `intake.py` plus Ctrl+K box in `live.js`, posting only to `POST /api/ui/intake`. No approve/reject/kill route exists on the screens. | On-screen box is plain text, no rich editing. Owner: Jayden. |
| Voice and language toggle hardware | 2026-12-02: off by default (`SI_PTT_ENABLED`, `SI_LANG_TOGGLE_ENABLED`, `SI_VOICE_ENABLED`); GPIO binds green, red and kill only | Deferred until an STT model is chosen on the bench. Not cancelled. |
| Rules-only ROUTER -> tier (v1 FAST/THINK; accepted T0/T1/T2/T3 2026-11-25) | 2026-12-01: `router.py` rules with Jev tie-break and T0-T3 chains; `dispatch_worker` is in the fixed menu and `TOOLS`, tagged NEEDS APPROVAL, coordinator only. `tool_runtime.dispatch_worker` calls `router.dispatch()` after validation and green, and writes a worker note. Skill and tier are allowlisted; no model name or key can be passed. | Escalation and zero-path replies come back as results, not crashes; the coordinator treats them as a rejected round and escalates at the round limit. 2026-12-03: `tools/arena.py --dry` compares worker tiers without model calls and `/ui/worker.html` is a read-only worker screen. Owner: Christopher. |
| Default-deny policy, allowlisted read-only tools auto-run | 2026-12-03: `DEFAULT_DENY=True` and `config.READ_ONLY_TOOLS`. A SAFE tool runs only if on the read-only allow list; a new tool is blocked until added deliberately. NEEDS APPROVAL still uses the gate. | Owner: Christopher. |
| Injection guard tainting web/file content | 2026-12-03: `taint.py` registers hashes of text returned by `vault_read`, `read_portfolio`, `web_search` and `fetch_url`; `validate_tool_call` refuses tainted strings as tool arguments with `TAINTED_INPUT`. | Taint is per-process and exact-string; a paraphrase is not tracked. Owner: Christopher. |
| Exact command shown on screen at approval time | 2026-11-28: request file carries `command`; both screens render it verbatim and HTML escaped (`ap-command`, `command-line`) | Done. Owner: Christopher. |
| EXECUTE in own process group with timeout, VERIFY RESULT | 2026-12-03: `shell_run` uses `start_new_session` / `CREATE_NEW_PROCESS_GROUP`, a 60 s cap, and refuses non-zero exit, empty output and output over 200 lines. | No kill of the whole process group on timeout yet: `subprocess.run` kills the leader. Owner: Christopher. |
| `escalate_to_human` action name | `_escalate()` writes a `*-escalate` note with status `blocked`; reason code `ROUND_LIMIT` | Fixed menu has no `escalate_to_human` action; escalation is internal only. Owner: Christopher. |
| One escalation on worker failure (v1: pro; accepted: T1 Qwen4 Max -> escalate_to_human) | 2026-11-24: T1 = Qwen4 Max; exhausted or denied T1 raises `EscalationNeeded`, `router.dispatch` returns `escalate=True` | Screen and vault note for ESCALATE TO HUMAN from a worker not wired. Owner: Christopher. |
| Telemetry to SQLite (route, model, tokens, latency, cost) | 2026-12-03: `GET /api/ui/telemetry` exposes today's cost, call count and newest judge metrics; `/api/ui/worker` drives the worker screen | No historical chart view. Owner: Christopher. |
| Every live run recorded; automatic offline replay | 2026-12-03: `recorder.py` appends one JSONL line per validated tool call; `replay.run_recording()` feeds them through the same validation/GUARD/approval path. The generated 2020/2022 replay remains. | Recording starts after validation, so rejected calls are not captured. No automatic switch on network loss. Owner: Jayden. |
| External agents off in booth, claim research/narration only | Bridge API has `_check_home_mode()`, 10/min rate limit, `CLAIMABLE_TYPES = {research, narration}` | Already aligned. Claim TTL/heartbeat present in `state_store.py`. Owner: Jayden. |
| Pin map has one source | Reconciled 2026-11-24: `docs/GPIO_PIN_MAP.md`, `code/si_console/gpio_map.py` and the R5 wiring diagram agree (AGENT 1 white, 100 ohm; grounds on the perfboard bus). | None. Owner decision: Jayden. |

Cross-reference: `CONTRIBUTING.md` (repo rules and sources of truth) and
`docs/decisions.md` (open decisions). `INTEGRATION.md`, which some documents
mention, is not in the repo.
