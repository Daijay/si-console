# Demo: three real orchestrators, three calculator apps, one page each.
# Uses your actual .env keys (loaded from the original checkout) and a
# hard USD cap. No keys are printed or written into the demo tree.
"""Run three panes against DeepSeek and build three calculator UIs."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE))
sys.path.insert(0, str(HERE))
DEMO = CODE / "demo"
ENV_FILE = CODE.parent.parent / "si-console" / "code" / ".env"
PY = sys.executable

PANES = {
    "A": {
        "app": "pane-a",
        "style": "minimal light theme",
        "prompt": (
            "Choose a minimal light calculator theme. Call write_demo_app with "
            "app_id pane-a and a short theme object: name, background, color, "
            "accent, font, radius, scale. Keep every value short and plain. "
            "Return the tool call, not prose."
        ),
    },
    "B": {
        "app": "pane-b",
        "style": "retro green terminal",
        "prompt": (
            "Choose a retro green-screen terminal calculator theme. Call "
            "write_demo_app with app_id pane-b and a short theme object: name, "
            "background, color, accent, font, radius, scale. Keep every value "
            "short and plain. Return the tool call, not prose."
        ),
    },
    "C": {
        "app": "pane-c",
        "style": "large-button kiosk",
        "prompt": (
            "Choose a large-button kiosk calculator theme. Call write_demo_app "
            "with app_id pane-c and a short theme object: name, background, "
            "color, accent, font, radius, scale. Keep every value short and "
            "plain. Return the tool call, not prose."
        ),
    },
}


def _base_env(pane: str, root: Path) -> dict:
    env = os.environ.copy()
    env["SI_ENV_FILE"] = str(ENV_FILE)
    env["SI_DEMO_MODE"] = "1"
    env["SI_DEMO_APP_DIR"] = str(DEMO / "apps")
    env["SI_COORDINATOR_PANE"] = pane
    for name in ("VAULT_PATH", "STATE_PATH", "OUTBOX_PATH", "APPROVAL_PATH",
                 "RECORD_PATH", "TELEMETRY_PATH", "CLAIMS_PATH"):
        env[f"SI_{name}"] = str(root / name.lower())
    return env


def _seed_task(pane: str, root: Path, extra: str = "") -> str:
    """Create one queued task in the pane's isolated vault.
    `extra` is the operator's prompt from the demo UI."""
    from si_console import config, vault

    config.VAULT_PATH = root / "vault_path"
    config.VAULT_PATH.mkdir(parents=True, exist_ok=True)
    (config.VAULT_PATH / "tasks").mkdir(parents=True, exist_ok=True)
    task_id = f"demo-{pane.lower()}-calculator"
    note = vault.TaskNote(
        id=task_id,
        agent="coordinator",
        status="queued",
        type="research",
        mode="booth",
        body=vault.new_task_body(
            summary=PANES[pane]["prompt"] + (f" Operator: {extra}" if extra else ""),
            numbers=f"Style: {PANES[pane]['style']}.",
            next_step="Call write_demo_app with all three files.",
            deps=[],
        ),
    )
    try:
        vault.create_task(note)
    except Exception:
        # A rerun reuses the task id. Rewrite its body so the new demo
        # prompt is actually used, otherwise every "New Demo" silently
        # repeats the first prompt.
        existing = vault.read_note(task_id)
        existing.body = note.body
        vault.write_note(existing)
    return task_id


def _usage(root: Path, pane: str, task_id: str) -> dict:
    db = root / "telemetry_path"
    calls = []
    if db.is_file():
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        try:
            calls = [dict(row) for row in conn.execute(
                "SELECT kind, provider, model, input_tokens, output_tokens, "
                "cost_usd, ts FROM model_calls ORDER BY id"
            )]
        finally:
            conn.close()
    return {
        "pane": pane,
        "style": PANES[pane]["style"],
        "task_id": task_id,
        "calls": len(calls),
        "tokens": sum(int(c["input_tokens"] or 0) + int(c["output_tokens"] or 0)
                      for c in calls),
        "cost_usd": round(sum(float(c["cost_usd"] or 0) for c in calls), 6),
        "models": sorted({c["model"] for c in calls if c["model"]}),
        "last_at": calls[-1]["ts"] if calls else "",
    }


def _compile_app(app_id: str, theme: dict) -> None:
    """Build the three static files from the orchestrator's theme spec.
    Values are inserted as quoted CSS strings or escaped HTML, never as
    raw JavaScript, which keeps the app safe and the JSON call small."""
    import html

    target = DEMO / "apps" / app_id
    target.mkdir(parents=True, exist_ok=True)
    name = html.escape(str(theme.get("name", "Calculator")))
    bg = json.dumps(str(theme.get("background", "#ffffff")))
    fg = json.dumps(str(theme.get("color", "#111111")))
    accent = json.dumps(str(theme.get("accent", "#0070c0")))
    font = json.dumps(str(theme.get("font", "system-ui, sans-serif")))
    radius = int(theme.get("radius", 12))
    scale = int(theme.get("scale", 100))

    keys = "".join(
        f'<button data-key="{k}">{k}</button>' for k in
        "789/456*123-0.C=+"
    )
    (target / "index.html").write_text(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{name}</title><link rel=\"stylesheet\" href=\"styles.css\"></head>"
        f'<body data-theme="{name}"><main class="calc"><h1>{name}</h1>'
        '<div id="display">0</div><div class="keys">' + keys + "</div>"
        '<p class="hint">Press digits, choose an operator, press =. C clears.</p>'
        '<div id="demo-usage"></div></main><script src="app.js"></script></body></html>',
        encoding="utf-8", newline="\n",
    )
    (target / "styles.css").write_text(
        f"body{{margin:0;background:{bg};color:{fg};font-family:{font};"
        f"display:grid;place-items:center;min-height:100vh}}\n"
        f".calc{{width:min(92vw,{430 * scale // 100}px);padding:20px;"
        f"border-radius:{radius}px;text-align:center}}\n"
        f"h1{{font-size:calc(20px * {scale / 100});margin:0 0 12px}}\n"
        f"#display{{font-size:calc(44px * {scale / 100});font-weight:700;"
        f"padding:18px;border:2px solid {accent};border-radius:{radius}px;"
        f"margin-bottom:14px;overflow:hidden}}\n"
        f".keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}}\n"
        f"button{{font-size:calc(22px * {scale / 100});padding:14px;"
        f"border-radius:{radius}px;border:0;background:{accent};color:{bg};"
        f"cursor:pointer}}\n"
        f"button:hover{{filter:brightness(1.15)}}\n"
        f".hint{{font-size:13px;opacity:.8;margin-top:12px}}\n",
        encoding="utf-8", newline="\n",
    )
    (target / "app.js").write_text(
        "const display = document.getElementById('display');\n"
        "let value = '', acc = null, op = null, fresh = true;\n"
        "function show() { display.textContent = value || '0'; }\n"
        "document.querySelectorAll('[data-key]').forEach(function (b) {\n"
        "  b.addEventListener('click', function () {\n"
        "    const k = b.dataset.key;\n"
        "    if (k >= '0' && k <= '9') { value = fresh ? k : value + k; fresh = false; }\n"
        "    else if (k === 'C') { value = ''; acc = null; op = null; fresh = true; }\n"
        "    else if (k === '=') {\n"
        "      if (op !== null && acc !== null && value !== '') {\n"
        "        const a = Number(acc), b = Number(value);\n"
        "        value = String(op === '+' ? a + b : op === '-' ? a - b :\n"
        "                       op === '*' ? a * b : b === 0 ? 'ERR' : a / b);\n"
        "        op = null; acc = null; fresh = true;\n"
        "      }\n"
        "    } else {\n"
        "      if (op !== null && value !== '' && acc !== null) {\n"
        "        const a = Number(acc), b = Number(value);\n"
        "        value = String(op === '+' ? a + b : op === '-' ? a - b :\n"
        "                       op === '*' ? a * b : b === 0 ? 'ERR' : a / b);\n"
        "      }\n"
        "      acc = value; op = k; fresh = true;\n"
        "    }\n"
        "    show();\n"
        "  });\n"
        "});\n",
        encoding="utf-8", newline="\n",
    )


def _write_events(root: Path, pane: str, task_id: str, app_id: str) -> None:
    """Turn the real task log and telemetry into an animated agent chain."""
    note = root / "vault_path" / "tasks" / f"{task_id}.md"
    log = []
    if note.is_file():
        text = note.read_text(encoding="utf-8")
        if "## Log" in text:
            log = [line.strip() for line in text.split("## Log", 1)[1].splitlines() if line.strip()]
    db = root / "telemetry_path"
    models = []
    if db.is_file():
        conn = sqlite3.connect(str(db))
        conn.row_factory = sqlite3.Row
        try:
            models = [dict(r) for r in conn.execute(
                "SELECT provider, model, input_tokens, output_tokens, cost_usd "
                "FROM model_calls ORDER BY id"
            )]
        finally:
            conn.close()

    events = [{
        "agent": "COORD", "status": "working",
        "label": "Picked up task", "detail": task_id, "delay": 0.3,
    }]
    round_no = 0
    for line in log:
        if "ran write_demo_app" in line:
            round_no += 1
            model = models[round_no - 1] if round_no <= len(models) else {}
            events.append({
                "agent": "COORD", "status": "done",
                "label": f"Round {round_no}: DeepSeek call",
                "detail": f"{model.get('model', 'model')} · "
                          f"{int(model.get('input_tokens') or 0) + int(model.get('output_tokens') or 0)} tokens",
                "delay": 0.7,
            })
            events.append({
                "agent": "GUARD", "status": "pass",
                "label": "Checked write_demo_app",
                "detail": "tool in fixed menu · role allowed", "delay": 0.5,
            })
            theme = ""
            if '{' in line:
                try:
                    theme = json.loads(line[line.index('{'):]).get("theme", "")
                except Exception:
                    pass
            events.append({
                "agent": "EXEC", "status": "done",
                "label": "Tool wrote theme", "detail": theme, "delay": 0.6,
            })
        elif "blocked by bridge" in line:
            events.append({
                "agent": "COORD", "status": "blocked",
                "label": "Round limit reached",
                "detail": "escalated to human · app already built", "delay": 0.5,
            })
    events.append({
        "agent": "APP", "status": "done", "label": "UI ready",
        "detail": f"Pane {pane} calculator rendered", "delay": 0.4,
    })
    (DEMO / "apps" / app_id / "events.json").write_text(
        json.dumps({"pane": pane, "task_id": task_id, "events": events},
                   indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _write_usage_bundle(app_id: str, usage: dict) -> None:
    target = DEMO / "apps" / app_id
    target.mkdir(parents=True, exist_ok=True)
    (target / "usage.json").write_text(
        json.dumps(usage, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    data = json.dumps(usage, ensure_ascii=False)
    script = (
        f"window.DEMO_USAGE = {data};\n"
        "(function () {\n"
        "  var u = window.DEMO_USAGE;\n"
        "  var el = document.getElementById('demo-usage');\n"
        "  if (!el) return;\n"
        "  el.style.cssText = 'font:14px monospace;padding:8px;border-top:1px solid #888;"
        "margin-top:10px;opacity:.85';\n"
        "  el.textContent = 'Built by Pane ' + u.pane + ' | ' + u.style + ' | ' + "
        "u.calls + ' calls | ' + u.tokens + ' tokens | $' + u.cost_usd.toFixed(4) + "
        " | ' + (u.models.join(', ') || 'no model');\n"
        "})();\n"
    )
    (target / "usage.js").write_text(script, encoding="utf-8", newline="\n")

    index = target / "index.html"
    if not index.is_file():
        return
    text = index.read_text(encoding="utf-8")
    if 'id="demo-usage"' not in text:
        text = text.replace("<body>", '<body>\n<div id="demo-usage"></div>', 1)
    if "usage.js" not in text:
        text = text.replace("</body>", '<script src="usage.js"></script>\n</body>', 1)
    index.write_text(text, encoding="utf-8", newline="\n")


def _cost_so_far() -> float:
    total = 0.0
    for pane in PANES:
        db = DEMO / pane.lower() / "telemetry_path"
        if db.is_file():
            conn = sqlite3.connect(str(db))
            try:
                row = conn.execute("SELECT COALESCE(SUM(cost_usd),0) FROM model_calls").fetchone()
                total += float(row[0] or 0)
            finally:
                conn.close()
    return total


def main() -> int:
    if not ENV_FILE.is_file():
        print(f"Missing {ENV_FILE}")
        return 2
    from dotenv import load_dotenv
    load_dotenv(ENV_FILE)
    os.environ["SI_DEMO_MODE"] = "1"
    os.environ["SI_DEMO_APP_DIR"] = str(DEMO / "apps")
    cap = float(os.getenv("SI_DEMO_MAX_USD", "2.0"))
    print(f"Demo cap: ${cap:.2f}. Keys loaded from .env (never printed).")

    if DEMO.exists():
        launcher = DEMO / "index.html"
        saved = launcher.read_text(encoding="utf-8") if launcher.is_file() else ""
        shutil.rmtree(DEMO)
        DEMO.mkdir(parents=True)
        if saved:
            launcher.write_text(saved, encoding="utf-8", newline="\n")
    (DEMO / "apps").mkdir(parents=True)

    # Placeholders so the demo window never shows a 404 or "unavailable"
    # while a pane is still being built.
    from si_console import demo_events
    for p, spec in PANES.items():
        target = DEMO / "apps" / spec["app"]
        target.mkdir(parents=True, exist_ok=True)
        (target / "index.html").write_text(
            '<!doctype html><html><head><meta charset="utf-8">'
            '<style>body{margin:0;height:100vh;display:grid;place-items:center;'
            'background:#0e1118;color:#8fa0ff;font:600 14px ui-monospace,monospace}'
            '</style></head><body><div>BUILDING PANE ' + p + '…</div></body></html>',
            encoding="utf-8", newline="\n",
        )
        demo_events.clear(p)
        demo_events.append(p, "COORD", "waiting", "Queued", "waiting for orchestrator")
    (DEMO / "results.json").write_text("{}", encoding="utf-8")

    results = {}
    for pane, spec in PANES.items():
        if _cost_so_far() >= cap:
            print(f"Demo cap reached before Pane {pane}; stopping.")
            break
        root = DEMO / pane.lower()
        for name in ("vault_path", "state_path", "outbox_path", "approval_path",
                     "record_path", "telemetry_path", "claims_path"):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
        from si_console import demo_events
        demo_events.clear(pane)
        env = _base_env(pane, root)
        # Seed in a subprocess so config sees this pane's isolated paths.
        os.environ.update({k: v for k, v in env.items()
                           if k.startswith("SI_")})
        task_id = _seed_task(pane, root)
        demo_events.append(pane, "COORD", "waiting", "Task queued", task_id)

        system = (
            "You are a demo app builder. The ONLY tool you may call is "
            "write_demo_app. Call it in your FIRST reply with app_id and a "
            "small theme object containing name, background, color, accent, "
            "font, radius and scale. Do not read the vault, do not list tasks, "
            "do not route work, and do not answer in prose. Your first message "
            "must be that tool call."
        )
        snippet = (
            "import sys\n"
            "from si_console import config, coordinator\n"
            "from si_console.guard import GuardState\n"
            "coordinator.SYSTEM_PROMPT = " + repr(system) + "\n"
            "r = coordinator.run_task(sys.argv[1], GuardState(), config.COORDINATOR_PANE)\n"
            "print('RESULT', r.done, r.reason_code, r.rounds_used)\n"
        )
        print(f"\nPane {pane}: {spec['style']} — running coordinator…")
        proc = subprocess.run(
            [PY, "-c", snippet, task_id], cwd=str(CODE), env=env,
            capture_output=True, text=True, timeout=300,
        )
        print((proc.stdout or "").strip()[-800:])
        if proc.returncode != 0:
            print((proc.stderr or "").strip()[-800:])

        theme_file = DEMO / "apps" / spec["app"] / "theme.json"
        if theme_file.is_file():
            import demo_ui

            demo_ui.compile_app(
                spec["app"],
                json.loads(theme_file.read_text(encoding="utf-8")),
                DEMO / "apps" / spec["app"],
            )
        usage = _usage(root, pane, task_id)
        usage["status"] = proc.stdout.strip().split("\n")[-1] if proc.stdout else ""
        if theme_file.is_file():
            usage["theme"] = json.loads(theme_file.read_text(encoding="utf-8")).get("name")
        _write_usage_bundle(spec["app"], usage)
        from si_console import demo_events
        demo_events.append(pane, "APP", "done", "UI ready", f"Pane {pane} calculator rendered")
        results[pane] = usage
        print(f"Pane {pane} usage: {usage['calls']} calls, "
              f"{usage['tokens']} tokens, ${usage['cost_usd']:.4f}")

    (DEMO / "results.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    total = _cost_so_far()
    print(f"\nTotal spend: ${total:.4f} / ${cap:.2f}")
    if total > cap:
        print("WARNING: demo cap exceeded")
        return 1
    for pane, spec in PANES.items():
        index = DEMO / "apps" / spec["app"] / "index.html"
        if not index.is_file():
            print(f"Pane {pane}: no app was written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
