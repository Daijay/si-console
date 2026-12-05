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
    "logs": [],
    "version": 0,
}
_LOCK = threading.Lock()

DEFAULT_PROMPT = "Three different calculator styles, each with a clear visual focus."


def log(pane: str, kind: str, text: str) -> None:
    """One terminal line. Also appends to the pane's event stream so the
    agent chain and the terminal stay in sync."""
    line = {"t": time.strftime("%H:%M:%S"), "pane": pane, "kind": kind, "text": text}
    with _LOCK:
        STATE["logs"].append(line)
        STATE["logs"] = STATE["logs"][-400:]
        STATE["version"] += 1
    try:
        from si_console import demo_events
        demo_events.append(pane, kind.upper()[:5], "info", text[:120])
    except Exception:
        pass


def start(prompt: str = "") -> bool:
    """Start a new demo run in a background thread. One at a time."""
    with _LOCK:
        if STATE["running"]:
            return False
        STATE["running"] = True
        STATE["prompt"] = prompt or DEFAULT_PROMPT
        STATE["started"] = time.strftime("%H:%M:%S")
        STATE["logs"] = []
        STATE["version"] += 1
    threading.Thread(target=_run, args=(STATE["prompt"],), daemon=True).start()
    threading.Thread(target=_stream_events, daemon=True).start()
    return True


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
                kind = {"COORD": "model", "GUARD": "guard", "EXEC": "tool",
                        "APP": "done"}.get(event.get("agent"), "agent")
                log(pane, kind, f"{event.get('label', '')} {event.get('detail', '')}".strip())
            seen[pane] = count
        time.sleep(0.2)


def snapshot(since: int = 0) -> dict:
    with _LOCK:
        logs = STATE["logs"][since:]
        version = STATE["version"]
        running = STATE["running"]
        prompt = STATE["prompt"]
    apps = {}
    for pane, spec in d.PANES.items():
        root = d.DEMO / "apps" / spec["app"]
        apps[spec["app"]] = {
            "ready": (root / "index.html").is_file(),
            "theme": json.loads((root / "theme.json").read_text(encoding="utf-8"))
            if (root / "theme.json").is_file() else {},
            "usage": json.loads((root / "usage.json").read_text(encoding="utf-8"))
            if (root / "usage.json").is_file() else {},
        }
    results = {}
    if (d.DEMO / "results.json").is_file():
        try:
            results = json.loads((d.DEMO / "results.json").read_text(encoding="utf-8"))
        except Exception:
            results = {}
    return {
        "running": running, "prompt": prompt, "started": STATE["started"],
        "version": version, "logs": logs, "total": len(STATE["logs"]),
        "apps": apps, "results": results,
    }


def _run(prompt: str) -> None:
    try:
        load_dotenv(d.ENV_FILE)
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
            root = d.DEMO / pane.lower()
            for name in ("vault_path", "state_path", "outbox_path", "approval_path",
                         "record_path", "telemetry_path", "claims_path"):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
            env = d._base_env(pane, root)
            os.environ.update({k: v for k, v in env.items() if k.startswith("SI_")})
            task_id = d._seed_task(pane, root, extra=prompt)
            demo_events.append(pane, "COORD", "waiting", "Task queued", task_id)
            log(pane, "task", f"queued {task_id} · {spec['style']}")

            system = (
                "You are a demo app builder. The ONLY tool you may call is "
                "write_demo_app. Call it in your FIRST reply with app_id and a "
                "small theme object containing name, background, color, accent, "
                "font, radius and scale. Do not read the vault, do not list "
                "tasks, do not route work, and do not answer in prose."
            )
            snippet = (
                "import sys\n"
                "from si_console import config, coordinator\n"
                "from si_console.guard import GuardState\n"
                "coordinator.SYSTEM_PROMPT = " + repr(system) + "\n"
                "r = coordinator.run_task(sys.argv[1], GuardState(), config.COORDINATOR_PANE)\n"
                "print('RESULT', r.done, r.reason_code, r.rounds_used)\n"
            )
            log(pane, "run", "coordinator started")
            proc = subprocess.Popen(
                [d.PY, "-c", snippet, task_id], cwd=str(d.CODE), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.strip()
                if not line:
                    continue
                if line.startswith("tier t0"):
                    log(pane, "warn", line)
                elif line.startswith("RESULT"):
                    log(pane, "result", line)
                else:
                    log(pane, "out", line[:300])
            proc.wait(timeout=300)

            theme_file = d.DEMO / "apps" / spec["app"] / "theme.json"
            if theme_file.is_file():
                theme = json.loads(theme_file.read_text(encoding="utf-8"))
                demo_ui.compile_app(spec["app"], theme, d.DEMO / "apps" / spec["app"])
                d._write_usage_bundle(
                    spec["app"],
                    d._usage(root, pane, task_id) | {"theme": theme.get("name")},
                )
                log(pane, "write", f"compiled {spec['app']} · {theme.get('name')}")
                for name in ("index.html", "styles.css", "app.js"):
                    size = (d.DEMO / "apps" / spec["app"] / name).stat().st_size
                    log(pane, "file", f"{name} · {size} bytes")
            else:
                log(pane, "error", "no theme written by orchestrator")
            demo_events.append(pane, "APP", "done", "UI ready", f"pane {pane}")
            log(pane, "done", f"pane {pane} ready")
            results[pane] = d._usage(root, pane, task_id)

        (d.DEMO / "results.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        total = d._cost_so_far()
        log("SYS", "system", f"run complete · ${total:.4f} / ${cap:.2f}")
    except Exception as exc:
        log("SYS", "error", f"demo failed: {type(exc).__name__}: {exc}")
    finally:
        with _LOCK:
            STATE["running"] = False
            STATE["version"] += 1
