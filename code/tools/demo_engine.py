# Demo engine behind the terminal UI. Runs the three orchestrators in
# isolated processes, streams their output into a shared log, and writes
# the generated apps. Demo mode only; never imported by the booth build.
"""Background runner for the three live orchestrators."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

import demo_orchestrators as d
import demo_ui

STATE = {
    "running": False,
    "prompt": "",
    "started": "",
    "status": "",
    "logs": [],
    "version": 0,
    "seq": 0,
}
_LOCK = threading.Lock()

DEFAULT_PROMPT = "Three different calculator styles, each with a clear visual focus."


def log(pane: str, kind: str, text: str, model: str = "") -> None:
    """One terminal line. Never writes back to the pane event files:
    the real coordinator and tool write those, and mirroring terminal
    lines into them creates an infinite feedback loop."""
    with _LOCK:
        STATE["seq"] += 1
        line = {"seq": STATE["seq"], "t": time.strftime("%H:%M:%S"),
                "pane": pane, "kind": kind, "text": text, "model": model}
        STATE["logs"].append(line)
        STATE["logs"] = STATE["logs"][-400:]
        STATE["version"] += 1


def start(prompt: str = "") -> tuple[bool, str]:
    """Start a new demo run in a background thread. One at a time."""
    with _LOCK:
        if STATE["running"]:
            return False, "A demo is already running"
        STATE["running"] = True
        STATE["prompt"] = prompt or DEFAULT_PROMPT
        STATE["started"] = time.strftime("%H:%M:%S")
        STATE["status"] = "started"
        STATE["logs"] = []
        STATE["version"] += 1
    threading.Thread(target=_run, args=(STATE["prompt"],), daemon=True).start()
    threading.Thread(target=_stream_events, daemon=True).start()
    return True, "started"


def _stream_events() -> None:
    """Mirror the live event files into the terminal log while a run is active."""
    seen = {}
    while STATE["running"]:
        for pane in d.PANES:
            target = d.DEMO / "apps" / f"pane-{pane.lower()}" / "events.json"
            try:
                events = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(events, list):
                events = events.get("events", [])
            count = len(events)
            if count < seen.get(pane, 0):
                seen[pane] = 0
            for event in events[seen.get(pane, 0):]:
                agent = event.get("agent", "")
                detail = event.get("detail", "")
                model = detail.split()[0] if detail else ""
                if agent not in ("COORD", "GUARD", "EXEC", "APP"):
                    kind = f"worker:{agent}"
                elif agent == "COORD" and "model" in event.get("label", "").lower():
                    kind = "orch"
                else:
                    kind = {"COORD": "model", "GUARD": "guard", "EXEC": "tool",
                            "APP": "done"}.get(agent, "agent")
                log(pane, kind, f"{event.get('label', '')} {detail}".strip(),
                    model=model if kind.startswith("worker:") or kind == "orch" else "")
            seen[pane] = count
        time.sleep(0.2)


def _docs_snapshot(apps: dict, results: dict, pane: str) -> dict:
    """Build the documented UI snapshot from the demo run.

    UI_SPEC.md defines one read-only snapshot: console_state, round,
    agents, approval, outcome, cost, judge, faults and the machine
    state. The console tab renders this, not the calculator internals.
    """
    from si_console import config, ui_snapshot
    from si_console.state_store import StateStore

    vault = d.DEMO / pane.lower() / "vault_path"
    if not vault.is_dir():
        return {}
    config.VAULT_PATH = vault
    config.STATE_PATH = d.DEMO / f"console-{pane.lower()}.json"
    config.APPROVAL_PATH = d.DEMO / f"console-approval-{pane.lower()}.json"
    config.OUTBOX_PATH = d.DEMO / f"console-outbox-{pane.lower()}.json"

    events = apps.get(f"pane-{pane.lower()}", {}).get("events", [])
    last = events[-1] if events else {}
    agent = {"COORD": "coordinator", "GUARD": "risk", "EXEC": "execution",
             "APP": "execution"}.get(last.get("agent", ""), "coordinator")
    state = {
        "current_task_id": f"demo-{pane.lower()}-calculator",
        "current_agent": agent,
        "current_status": "done" if last.get("status") == "done" else "working",
        "approval_pending": last.get("status") == "waiting",
        "kill_active": last.get("status") == "blocked",
        "resume_required": False,
        "mode": "booth",
        "lang": config.LANG,
        "last_message_id": "status_ready",
    }
    StateStore(config.STATE_PATH).update(**state)
    snap = ui_snapshot.build()
    usage = results.get(pane, {})
    snap["cost"] = {"usd": round(float(usage.get("cost_usd") or 0), 6),
                    "cap": config.DEEPSEEK_DAILY_CAP_USD,
                    "calls": int(usage.get("calls") or 0)}
    snap["pane"] = pane
    snap["events"] = events
    return snap


def snapshot(since: int = 0) -> dict:
    with _LOCK:
        logs = STATE["logs"][since:]
        version = STATE["version"]
        running = STATE["running"]
        prompt = STATE["prompt"]
    apps = {}
    for pane, spec in d.PANES.items():
        root = d.DEMO / "apps" / spec["app"]
        events = []
        try:
            events = json.loads((root / "events.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        last = events[-1] if events else {}
        apps[spec["app"]] = {
            "ready": (root / "index.html").is_file(),
            "theme": json.loads((root / "theme.json").read_text(encoding="utf-8"))
            if (root / "theme.json").is_file() else {},
            "usage": json.loads((root / "usage.json").read_text(encoding="utf-8"))
            if (root / "usage.json").is_file() else {},
            "last": last.get("label", ""),
            "events": events,
            "qa": json.loads((root / "qa.json").read_text(encoding="utf-8"))
            if (root / "qa.json").is_file() else {},
            "worker_models": {
                e.get("agent"): e.get("detail", "").split()[0]
                for e in events if e.get("agent") not in ("COORD", "GUARD", "EXEC", "APP")
                and e.get("detail")
            },
            # Explicit machine state, as UI_SPEC.md requires.
            "machine_state": (
                "AWAITING_APPROVAL" if last.get("status") == "waiting"
                else "KILLED" if last.get("status") == "blocked"
                else "IDLE" if last.get("status") == "done" and not running
                else "RUNNING" if running else "IDLE"
            ),
        }
    results = {}
    if (d.DEMO / "results.json").is_file():
        try:
            results = json.loads((d.DEMO / "results.json").read_text(encoding="utf-8"))
        except Exception:
            results = {}
    return {
        "running": running, "prompt": prompt, "started": STATE["started"],
        "status": STATE["status"], "version": version, "logs": logs,
        "total": len(STATE["logs"]), "apps": apps, "results": results,
        "consoles": {p: _docs_snapshot(apps, results, p) for p in d.PANES},
    }


SYSTEM = (
    "You are a demo app builder. The ONLY tool you may call is "
    "write_demo_app. Call it in your FIRST reply with app_id and a "
    "small theme object containing name, background, color, accent, "
    "font, radius and scale. Do not read the vault, do not list "
    "tasks, do not route work, and do not answer in prose."
)


def _watch_theme(app: Path, spec: dict, stop: threading.Event) -> None:
    """Compile the app whenever the orchestrator changes the theme, so
    the preview shows the build as it happens, not only at the end."""
    last = None
    while not stop.is_set():
        theme_file = app / "theme.json"
        if theme_file.is_file():
            stamp = theme_file.stat().st_mtime
            if stamp != last:
                last = stamp
                try:
                    theme = json.loads(theme_file.read_text(encoding="utf-8"))
                    demo_ui.compile_app(spec["app"], theme, app)
                    d._write_usage_bundle(spec["app"], {
                        "calls": 0, "cost_usd": 0, "tokens": 0, "models": [],
                    })
                except Exception:
                    pass
        stop.wait(0.3)


def _run_pane(pane: str, spec: dict, prompt: str, cap: float) -> dict | None:
    """One pane, end to end. A failure here never stops the other two."""
    from si_console import demo_events

    root = d.DEMO / pane.lower()
    app = d.DEMO / "apps" / spec["app"]
    for name in ("theme.json", "usage.json"):
        (app / name).unlink(missing_ok=True)
    for name in ("vault_path", "state_path", "outbox_path", "approval_path",
                 "record_path", "telemetry_path", "claims_path"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
    env = d._base_env(pane, root)
    os.environ.update({k: v for k, v in env.items() if k.startswith("SI_")})
    task_id = d._seed_task(pane, root, extra=prompt)
    demo_events.append(pane, "COORD", "waiting", "Task queued", task_id)
    log(pane, "task", f"queued {task_id} · {spec['style']}")

    # The orchestrator decides the subagents: how many, which roles,
    # what each does, and whether each runs before or after the app is
    # built. The router decides each worker's tier from its prompt.
    snippet = r'''
import sys, json, re, time
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from si_console import config, tool_runtime, models, demo_events
task_id, prompt, style = sys.argv[1], sys.argv[2], sys.argv[3]
pane = config.COORDINATOR_PANE
app_id = "pane-" + pane.lower()
outputs = {}

def call_orchestrator(message):
    try:
        return models.complete(config.T0, message, system="You are the orchestrator. Deploy subagents at will; do not build the app yourself. Return JSON only.", pane=pane)
    except Exception:
        return models.complete(config.T0, message, system="You are the orchestrator. Deploy subagents at will; do not build the app yourself. Return JSON only.", pane=None)

try:
    orch = call_orchestrator(
        "Decide the subagents for this task. Return JSON only: "
        "{\"workers\":[{\"role\":\"...\",\"prompt\":\"...\",\"when\":\"before_app|after_app\"}]}. "
        "Deploy as many or as few as needed, in any order. Roles are free-form. "
        "Task: " + prompt + " Visual direction: " + style
    )
    print("ORCH|%s|%s|%s" % (orch.provider, orch.model, orch.text[:160].replace("\n", " ")))
    plan_text = orch.text
except Exception as exc:
    print("ORCH|none|none|%s" % str(exc).replace("\n", " ")[:160])
    plan_text = ""

plan = {"workers": []}
match = re.search(r"\{.*\}", plan_text, re.S)
if match:
    try:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, dict) and isinstance(parsed.get("workers"), list):
            plan = parsed
    except Exception:
        pass
workers = [w for w in plan.get("workers", []) if isinstance(w, dict) and w.get("prompt")]
before = [w for w in workers if w.get("when", "before_app") != "after_app"]
after = [w for w in workers if w.get("when") == "after_app"]

def run_worker(worker):
    role = str(worker.get("role", "WORKER"))[:24]
    text = str(worker.get("prompt", ""))
    args = {"agent": "", "prompt": text, "skill": "", "task_id": task_id, "role": role}
    try:
        result = tool_runtime.dispatch_worker(args)
    except Exception as exc:
        print("WORKER|%s|error|none|none|%s" % (role, str(exc)[:200]))
        demo_events.append(config.COORDINATOR_PANE, role, "error", f"Worker {role}", str(exc)[:80])
        return {"role": role, "status": "error", "model": "", "text": str(exc)[:200]}
    out = str(result.get("text", ""))
    record = {"role": role, "status": result.get("status", ""), "tier": result.get("tier", ""),
              "model": result.get("model", ""), "text": out}
    outputs[role] = record
    print("WORKER|%s|%s|%s|%s|%s" % (role, record["status"], record["tier"], record["model"], out[:300].replace("\n", " ")))
    return record

for worker in before:
    run_worker(worker)

# The orchestrator chooses the final theme from the worker results.
try:
    theme_reply = call_orchestrator(
        "Choose the final calculator theme from these worker results. Return JSON only: "
        "{\"name\",\"background\",\"color\",\"accent\",\"font\",\"radius\",\"scale\"}. "
        "Visual direction: " + style + ". Worker results: " + json.dumps(outputs)[:2500]
    )
    print("ORCH|%s|%s|%s" % (theme_reply.provider, theme_reply.model, theme_reply.text[:120].replace("\n", " ")))
    theme_text = theme_reply.text
except Exception as exc:
    theme_text = ""
theme = None
match = re.search(r"\{.*\}", theme_text, re.S)
if match:
    try:
        theme = json.loads(match.group(0))
    except Exception:
        theme = None
if not theme:
    theme = {"name": "Fallback", "background": "#f4f6f8", "color": "#15151c", "accent": "#5b6cff", "font": "system-ui, sans-serif", "radius": 18, "scale": 105}
write_result = tool_runtime.write_demo_app({"app_id": app_id, "theme": theme})

app_dir = Path(config.DEMO_APP_DIR) / app_id
for _ in range(24):
    if (app_dir / "index.html").is_file() and (app_dir / "app.js").is_file():
        break
    time.sleep(0.25)
index = (app_dir / "index.html").read_text(encoding="utf-8") if (app_dir / "index.html").is_file() else ""
script = (app_dir / "app.js").read_text(encoding="utf-8") if (app_dir / "app.js").is_file() else ""
app_summary = "buttons=%d display=%s usage=%s zero_guard=%s" % (
    index.count("data-key"), "id=\"display\"" in index, "demo-usage" in index, "ERR" in script
)
for worker in after:
    worker = dict(worker)
    worker["prompt"] = str(worker.get("prompt", "")) + " App files: " + app_summary
    run_worker(worker)

app_dir.joinpath("workers.json").write_text(json.dumps(outputs, indent=2, ensure_ascii=False), encoding="utf-8")
qa_role = next((r for r in outputs if "QA" in r.upper() or "REVIEW" in r.upper()), None)
qa = outputs.get(qa_role, {}).get("text", "") if qa_role else ""
qa = qa.replace("```json", "").replace("```", "")
qa_match = re.search(r"\{.*\}", qa, re.S)
if qa_match:
    try:
        app_dir.joinpath("qa.json").write_text(json.dumps(json.loads(qa_match.group(0)), indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
print("RESULT", "done" if write_result.get("status") == "themed" else "failed", "1")
'''
    stop_watch = threading.Event()
    watcher = threading.Thread(
        target=_watch_theme, args=(app, spec, stop_watch), daemon=True
    )
    watcher.start()
    proc = subprocess.Popen(
        [d.PY, "-c", snippet, task_id, prompt, spec["style"]],
        cwd=str(d.CODE), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace",
    )
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("ORCH|"):
            _, provider, model, text = line.split("|", 3)
            log(pane, "orch", f"{provider}/{model} {text[:160]}",
                model=f"{provider}/{model}")
        elif line.startswith("tier t0"):
            log(pane, "warn", line)
        elif line.startswith("RESULT"):
            log(pane, "result", line)
        else:
            log(pane, "out", line[:300])
    proc.wait(timeout=300)
    stop_watch.set()
    watcher.join(timeout=2)

    theme_file = app / "theme.json"
    usage = d._usage(root, pane, task_id)
    if theme_file.is_file():
        theme = json.loads(theme_file.read_text(encoding="utf-8"))
        demo_ui.compile_app(spec["app"], theme, app)
        d._write_usage_bundle(spec["app"], usage | {"theme": theme.get("name")})
        log(pane, "write", f"compiled {spec['app']} · {theme.get('name')}")
        for name in ("index.html", "styles.css", "app.js"):
            log(pane, "file", f"{name} · {(app / name).stat().st_size} bytes")
        demo_events.append(pane, "APP", "done", "UI ready", f"pane {pane}")
        log(pane, "done", f"pane {pane} ready")
        return usage
    log(pane, "error", "no theme written by orchestrator")
    demo_events.append(pane, "APP", "blocked", "No theme", "orchestrator did not call the tool")
    return None


def _run(prompt: str) -> None:
    try:
        load_dotenv(d.ENV_FILE)
        from si_console import config as live_config
        live_config.DEMO_MODE = True
        live_config.DEMO_APP_DIR = d.DEMO / "apps"
        os.environ["SI_DEMO_MODE"] = "1"
        os.environ["SI_DEMO_APP_DIR"] = str(d.DEMO / "apps")
        cap = float(os.getenv("SI_DEMO_MAX_USD", "2.0"))
        log("SYS", "system", f"new demo started · cap ${cap:.2f}")
        log("SYS", "prompt", prompt)

        launcher = d.DEMO / "index.html"
        saved = launcher.read_text(encoding="utf-8") if launcher.is_file() else ""
        if d.DEMO.exists():
            shutil.rmtree(d.DEMO)
        d.DEMO.mkdir(parents=True)
        if saved:
            launcher.write_text(saved, encoding="utf-8", newline="\n")
        (d.DEMO / "apps").mkdir(parents=True, exist_ok=True)

        from si_console import demo_events
        for pane, spec in d.PANES.items():
            target = d.DEMO / "apps" / spec["app"]
            target.mkdir(parents=True, exist_ok=True)
            (target / "index.html").write_text(
                '<!doctype html><html><head><meta charset="utf-8"><style>'
                'body{margin:0;height:100vh;display:grid;place-items:center;background:#0e0e0e;'
                'color:#7ee0a5;font:16px ui-monospace,monospace}</style></head>'
                '<body><div>$ building pane ' + pane + '…</div></body></html>',
                encoding="utf-8", newline="\n",
            )
            demo_events.clear(pane)
        (d.DEMO / "results.json").write_text("{}", encoding="utf-8")

        results = {}
        for pane, spec in d.PANES.items():
            if d._cost_so_far() >= cap:
                log("SYS", "error", f"cap reached before pane {pane}; stopping")
                break
            try:
                result = _run_pane(pane, spec, prompt, cap)
                if result:
                    results[pane] = result
            except Exception as exc:
                log(pane, "error", f"pane failed: {type(exc).__name__}: {exc}")
        (d.DEMO / "results.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        total = d._cost_so_far()
        with _LOCK:
            STATE["status"] = "complete" if len(results) == len(d.PANES) else "partial"
        log("SYS", "system", f"run {STATE['status']} · ${total:.4f} / ${cap:.2f}")
    except Exception as exc:
        with _LOCK:
            STATE["status"] = "failed"
        log("SYS", "error", f"demo failed: {type(exc).__name__}: {exc}")
    finally:
        with _LOCK:
            STATE["running"] = False
            STATE["version"] += 1
