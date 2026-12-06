# Real tool bodies. Called by the coordinator only after validate_tool_call,
# GUARD and (for NEEDS APPROVAL) a green press. Every body returns a short
# dict that goes into the task log. Nothing here can skip a check: this
# module never imports GUARD and never writes an approval state.
#
# Safety rules kept here, not just in the registry:
#  - vault paths go through vault.resolve_note, so no escape and .md only;
#  - shell_run matches a fixed allow list, with no shell metacharacters;
#  - run_python calls functions in process, never exec of model text;
#  - speak and show only ids from strings.json, never free text.
"""Tool bodies. Real work, called only after validation and GUARD."""

from __future__ import annotations

import json
import os
import shlex
from datetime import date
from pathlib import Path

from si_console import config, make_slides, models, outbox, router, taint, websearch

MAX_OUTPUT_LINES = 200
from si_console.errors import ToolError, VaultError
from si_console.guard import check_shell_command
from si_console.replay import scenario_date
from si_console.rules_engine import rank_sectors
from si_console.sector_rules import SECTOR_TICKERS as FUND_TICKERS
from si_console.sector_rules import load_history, target_holdings
from si_console.strings import resolve
from si_console import strings as strings_module
from si_console import vault

def _clip(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[:limit] + "\n... [clipped]"


def vault_read(args: dict) -> dict:
    """Read one note. A missing note is an honest empty result, not a
    tool failure: the model asked for a note that does not exist yet,
    and the loop must carry on to its round limit."""
    try:
        target = vault.resolve_note(args["path"])
    except VaultError as exc:
        # Outside the vault or a bad suffix is a real error: the path
        # guard must never be reported as a harmless missing note.
        raise ToolError("VAULT_ERROR", exc.message, exc.remedy) from None
    if not target.is_file():
        return {"status": "missing", "path": args["path"], "note": "No such note."}
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ToolError("VAULT_ERROR", f"Cannot read {args['path']}: {exc}") from None
    return {"status": "read", "path": args["path"], "text": taint.mark(_clip(text))}


def vault_write(args: dict, task) -> dict:
    """Write a full note atomically. A task note is written through the
    vault parser, so frontmatter can never be faked by raw text."""
    target = vault.resolve_note(args["path"])
    content = args["content"]
    if not isinstance(content, str) or not content.strip():
        raise ToolError("BAD_SCHEMA", "vault_write needs non-empty content.")
    if len(content) > 100_000:
        raise ToolError("BAD_SCHEMA", "Note is over 100000 characters.")
    root = vault._vault_root()
    rel = target.relative_to(root).as_posix()
    if rel.startswith(f"{vault.TASK_DIR}/"):
        note_id = Path(rel).stem
        try:
            parsed = vault.parse_note(content, task_id=note_id)
        except VaultError as exc:
            raise ToolError("BAD_SCHEMA", exc.message, exc.remedy) from None
        if parsed.id != note_id:
            raise ToolError("BAD_SCHEMA", "Note id does not match its file name.")
        result = vault.write_note(parsed)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        vault._write_atomic(target, content.rstrip() + "\n")
        result = {"path": rel}
    return {"status": "written", "path": result.get("path", rel)}


def vault_list(args: dict) -> dict:
    tasks = vault.list_tasks(status=args.get("status", ""), agent=args.get("agent", ""))
    return {
        "status": "listed",
        "count": len(tasks),
        "tasks": [{"id": t.id, "status": t.status, "agent": t.agent} for t in tasks[:20]],
    }


def shell_run(args: dict) -> dict:
    """One fixed command, no shell. The allow list lives in config and
    is enforced by GUARD; this body never keeps a second copy of it."""
    command = str(args["command"]).strip()
    # GUARD owns the control-character and allow-list policy. A block
    # raises GuardError; the coordinator turns it into a rejected round.
    check_shell_command(command)
    import subprocess

    # Own process group: a child cannot signal or inherit the bridge's
    # terminal, and a timeout can kill the whole group, not one pid.
    group = {"start_new_session": True} if os.name == "posix" else {
        "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
    }
    try:
        done = subprocess.run(
            shlex.split(command),
            capture_output=True,
            text=True,
            timeout=min(int(args["timeout_seconds"]), 60),
            shell=False,
            **group,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ToolError("TOOL_TIMEOUT", f"Command failed: {exc}") from None
    # Verify the result. A non-zero exit, no output, or a runaway
    # number of lines is a failed tool call, never a silent success.
    output = (done.stdout or "") + (done.stderr or "")
    if done.returncode != 0:
        raise ToolError("TOOL_TIMEOUT", f"Command exited {done.returncode}.")
    if not output.strip():
        raise ToolError("BAD_OUTPUT", "Command produced no output.")
    if len(output.splitlines()) > MAX_OUTPUT_LINES:
        raise ToolError("BAD_OUTPUT", "Command produced too many lines.")
    return {
        "status": "ran",
        "command": command,
        "returncode": done.returncode,
        "stdout": _clip(done.stdout.strip(), 2000),
        "stderr": _clip(done.stderr.strip(), 1000),
    }


def run_python(args: dict) -> dict:
    """Call a known script function. Never exec model-supplied code."""
    script = args["script"]
    params = args.get("args") or {}
    if not isinstance(params, dict):
        raise ToolError("BAD_SCHEMA", "run_python args must be an object.")
    if script == "rules_engine":
        # A scenario name such as 2020 maps to its replay date.
        replay = str(params.get("date", "")) or config.REPLAY_SCENARIO
        try:
            day = (scenario_date(replay) if len(replay) == 4
                   else date.fromisoformat(replay))
        except ValueError:
            raise ToolError("BAD_SCHEMA", " rules_engine date must be YYYY-MM-DD.") from None
        return {"status": "ran", "script": script, "result": rank_sectors(day)}
    if script == "sector_rules":
        # The sector rotation signal: the same target_holdings the
        # sim runner uses for its proposal, so the signal step and
        # the proposal rank on the same 12-month rule. Args: date
        # (YYYY-MM-DD, required) and current (list of held tickers,
        # optional, for hysteresis). No data after the date is used.
        raw_date = str(params.get("date", ""))
        try:
            day = date.fromisoformat(raw_date)
        except ValueError:
            raise ToolError("BAD_SCHEMA", " sector_rules date must be YYYY-MM-DD.") from None
        current = params.get("current", [])
        if not isinstance(current, list) or not all(
            isinstance(t, str) and t in FUND_TICKERS for t in current
        ):
            raise ToolError("BAD_SCHEMA", " sector_rules current must be a list of sector tickers.")
        history = load_history(config.DATA_DIR)
        return {
            "status": "ran",
            "script": script,
            "result": target_holdings(history, day, set(current)),
        }
    if script == "make_slides":
        return {"status": "ran", "script": script, "result": make_slides_call(params)}
    if script == "backtest":
        raise ToolError(
            "BAD_ACTION", "backtest is not implemented in this build.",
            remedy="Use rules_engine for the replay ranking.",
        )
    raise ToolError("BAD_ACTION", f"Unknown script: {script!r}.")


def make_slides_call(args: dict) -> dict:
    title = args.get("title", "")
    bullets = args.get("bullets", [])
    if not isinstance(title, str) or not title.strip():
        raise ToolError("BAD_SCHEMA", "make_slides needs a title.")
    if not isinstance(bullets, list) or not all(isinstance(b, str) for b in bullets):
        raise ToolError("BAD_SCHEMA", "make_slides bullets must be a list of strings.")
    return make_slides.make_slides(
        title=title,
        bullets=bullets,
        slide_count=int(args.get("slide_count", 3)),
        lang=args.get("lang", config.LANG),
        output_path=args.get(
            "output_path", "vault/si-console/slides/deck.pptx"
        ),
        source_line=str(args.get("source_line", "SI Console replay")),
    )


def update_task_status(args: dict) -> dict:
    task_id = args["task_id"]
    status = args["status"]
    reason = args.get("reason_code", "")
    try:
        result = vault.update_status(task_id, status, reason_code=reason)
    except VaultError as exc:
        raise ToolError(exc.code, exc.message, exc.remedy) from None
    # Plain values only: the coordinator logs every tool result with
    # json.dumps, and a TaskNote object crashed the loop with
    # TypeError, so no task could ever be marked done that way.
    return {
        "status": "updated",
        "task_id": task_id,
        "new_status": result.status,
        "reason": result.risk_reason,
    }


def create_task_note(args: dict) -> dict:
    note = vault.TaskNote(
        id=args["task_id"],
        agent=args["agent"],
        status="queued",
        type=args["type"],
        mode=args.get("mode", config.MODE),
        body=vault.new_task_body(
            summary=args.get("summary", ""),
            numbers="None yet.",
            next_step="Coordinator picks this up.",
            deps=args.get("depends_on", []),
        ),
        proposal=args.get("proposal", ""),
        depends_on=args.get("depends_on", []),
        ticker=args.get("ticker", ""),
        amount=float(args.get("amount", 0) or 0),
        lang=args.get("lang", config.LANG),
        priority=int(args.get("priority", 2)),
    )
    try:
        result = vault.create_task(note)
    except VaultError as exc:
        raise ToolError(exc.code, exc.message, exc.remedy) from None
    return {"status": "created", "task_id": args["task_id"], "result": result}


def read_portfolio(args: dict) -> dict:
    """The portfolio note is a real note in the vault. A missing
    portfolio is an honest 'no data', never an invented number."""
    mode = args["mode"]
    path = f"portfolio/{mode}.md"
    try:
        note = vault.resolve_note(path)
        text = note.read_text(encoding="utf-8")
    except (VaultError, OSError) as exc:
        return {"status": "no_data", "mode": mode, "note": str(exc)}
    return {"status": "read", "mode": mode, "text": taint.mark(_clip(text))}


def web_search(args: dict) -> dict:
    try:
        result = websearch.web_search(
            query=args["query"],
            count=int(args.get("count", 5)),
            freshness=args.get("freshness", "noLimit"),
            lang=args.get("lang", config.LANG),
        )
        _mark_source_text(result)
        return result
    except ToolError:
        raise
    except Exception as exc:
        raise ToolError("SOURCE_ERROR", f"Web search failed: {exc}") from None


def _mark_source_text(value) -> None:
    """Mark every string in a source result as tainted, without
    changing the value that goes to the screen or the model."""
    if isinstance(value, str):
        taint.mark(value)
    elif isinstance(value, dict):
        for item in value.values():
            _mark_source_text(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _mark_source_text(item)


def fetch_url(args: dict) -> dict:
    try:
        result = websearch.fetch_url(args["url"])
        _mark_source_text(result)
        return result
    except Exception as exc:
        raise ToolError("SOURCE_ERROR", f"Fetch failed: {exc}") from None


def dispatch_worker(args: dict) -> dict:
    """Route one scoped subtask through the rules router. The router
    decides the tier; this body cannot name a model or pass a key.
    Escalation and the $0 path are results, not crashes: they are
    returned to the coordinator, which turns them into a rejected
    round and eventually an escalation note.
    """
    from si_console.errors import EscalationNeeded, ModelError, ZeroPathNeeded
    from si_console.vault import list_tasks, write_research_note

    prompt = str(args["prompt"]).strip()
    skill = str(args["skill"])
    task_id = str(args.get("task_id", ""))
    role = str(args.get("role", ""))
    if not prompt or len(prompt) > 4000:
        raise ToolError("BAD_SCHEMA", "Worker prompt must be 1 to 4000 characters.")
    # The target task must exist. A stale id must not become a worker
    # note attached to nothing.
    if not any(t.id == task_id for t in list_tasks()):
        raise ToolError("BAD_DEPENDENCY", f"Unknown target task: {task_id!r}.")
    try:
        result = router.dispatch(
            prompt,
            skill=skill,
            pane=config.COORDINATOR_PANE,
            system="Answer the scoped task only. No keys, no trades, no file writes.",
        )
    except (EscalationNeeded, ZeroPathNeeded) as exc:
        return {
            "status": "escalate" if isinstance(exc, EscalationNeeded) else "zero_path",
            "tier": str(args.get("agent", "")),
            "detail": str(exc.message)[:300],
            "task_id": task_id,
        }
    except ModelError as exc:
        # The daily cost cap is hit: the worker cannot run, and the
        # coordinator must escalate with COST_CAP_HIT, not
        # WORKER_ESCALATE, so the human sees the cap (wait until
        # tomorrow, or raise it) instead of a worker refusal. A
        # distinct "cap" status keeps the two apart. Any other model
        # error is a real failure and propagates as a rejected round.
        if exc.code == "COST_CAP_HIT":
            return {
                "status": "cap",
                "tier": str(args.get("agent", "")),
                "detail": f"COST_CAP_HIT: {exc.message}"[:300],
                "task_id": task_id,
            }
        raise
    reply = result.reply
    if result.escalate or result.zero_path or reply is None:
        return {
            "status": "escalate" if result.escalate else "zero_path",
            "tier": result.route.tier,
            "detail": str(result.detail)[:300],
            "task_id": task_id,
        }
    text = str(reply.text or "").strip()
    if not text:
        # Empty output is not a success. The coordinator must not treat
        # a blank worker reply as work done.
        return {
            "status": "empty",
            "tier": result.route.tier,
            "detail": "Worker returned no text.",
            "task_id": task_id,
        }
    name = write_research_note(
        title=f"Worker {result.route.tier} for {task_id}",
        content=f"Task: {task_id}\nSkill: {skill}\n\n{text[:10000]}",
        task_id=task_id,
    )
    if config.DEMO_MODE and role:
        from si_console import demo_events
        demo_events.append(
            config.COORDINATOR_PANE, role, "dispatched",
            f"Worker {role}", f"{getattr(reply, 'model', '')} {text[:80]}",
        )
    return {
        "status": "dispatched",
        "tier": result.route.tier,
        "provider": getattr(reply, "provider", ""),
        "model": getattr(reply, "model", ""),
        "route_reason": result.route.reason,
        "task_id": task_id,
        "note": name,
        "text": _clip(text, 500),
    }


def write_demo_app(args: dict) -> dict:
    """Demo-only theme chooser. The runner compiles the app from this
    small spec, so the model never has to emit a large JSON string with
    embedded newlines. Confined to SI_DEMO_APP_DIR; no shell, no vault,
    no portfolio, no GPIO."""
    if not config.DEMO_MODE:
        raise ToolError("BAD_ACTION", "Demo mode is off.")
    app_id = str(args["app_id"])
    if app_id not in ("pane-a", "pane-b", "pane-c"):
        raise ToolError("BAD_SCHEMA", f"Unknown app id: {app_id!r}.")
    theme = args.get("theme")
    if not isinstance(theme, dict):
        raise ToolError("BAD_SCHEMA", "theme must be an object.")
    for key in ("name", "background", "color", "accent"):
        value = theme.get(key)
        if not isinstance(value, str) or not value or len(value) > 60:
            raise ToolError("BAD_SCHEMA", f"theme.{key} must be a short string.")
        if any(ch in value for ch in "<>{};`$"):
            raise ToolError("BAD_SCHEMA", f"theme.{key} has unsafe characters.")
    root = (Path(config.DEMO_APP_DIR) / app_id).resolve()
    base = Path(config.DEMO_APP_DIR).resolve()
    if base != root.parent:
        raise ToolError("BAD_SCHEMA", "Demo app path escapes the sandbox.")
    root.mkdir(parents=True, exist_ok=True)
    (root / "theme.json").write_text(
        json.dumps(theme, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n"
    )
    from si_console import demo_events
    pane = app_id[-1].upper()
    demo_events.append(pane, "GUARD", "pass", "Checked write_demo_app", "tool allowed")
    demo_events.append(pane, "EXEC", "done", "Tool wrote theme", theme["name"])
    return {"status": "themed", "app_id": app_id, "theme": theme["name"]}


def speak_sentence(args: dict) -> dict:
    """Publish a prewritten speech id when voice hardware is fitted.
    The trimmed booth build has no mic or speaker: the id still has to
    exist in strings.json, but nothing is queued for a player that is
    not there."""
    sentence_id = args["sentence_id"]
    lang = args["lang"]
    text = resolve(sentence_id, lang)  # raises on an unknown id
    if not config.VOICE_ENABLED:
        return {"status": "voice_disabled", "sentence_id": sentence_id, "text": text}
    outbox.publish("speech", sentence_id, lang, dedupe_key=f"speech:{sentence_id}:{lang}")
    return {"status": "queued", "sentence_id": sentence_id, "text": text}


def show_message(args: dict) -> dict:
    message_id = args["message_id"]
    lang = args["lang"]
    text = resolve(message_id, lang)
    outbox.publish(
        "message", message_id, lang, dedupe_key=f"message:{message_id}:{lang}"
    )
    return {"status": "shown", "message_id": message_id, "text": text}


HANDLERS = {
    "vault_read": vault_read,
    "vault_write": vault_write,
    "vault_list": vault_list,
    "shell_run": shell_run,
    "run_python": run_python,
    "web_search": web_search,
    "fetch_url": fetch_url,
    "create_task_note": create_task_note,
    "update_task_status": update_task_status,
    "read_portfolio": read_portfolio,
    "make_slides": make_slides_call,
    "dispatch_worker": dispatch_worker,
    "write_demo_app": write_demo_app,
    "speak_sentence": speak_sentence,
    "show_message": show_message,
}


def run(name: str, args: dict, task) -> dict:
    handler = HANDLERS.get(name)
    if handler is None:
        raise ToolError("BAD_ACTION", f"No body for tool: {name!r}.")
    if name == "vault_write":
        return handler(args, task)
    return handler(args)
