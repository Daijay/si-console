# The coordinator loop. The model picks from a fixed action menu, code
# validates the pick, and plain text never executes anything. That keeps
# a confused or prompt injected model from doing something that is not
# on the menu.
# A round is one DeepSeek call plus its tool executions. Max 3 rounds
# per task, then it escalates to the human. No fourth call for that
# task. The coordinator never retries a blocked task on its own.
# The coordinator does not touch GPIO. It does not touch state.json
# directly. It writes the vault, and the bridge follows. It does not
# make trading decisions. It does not rank sectors. The rules engine
# computes the numbers. The LLM writes the explanation.
"""Coordinator loop. Fixed menu, validation, 3 round limit."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from si_console import approval, config, models, recorder, tool_runtime
from si_console.context import build_context
from si_console.errors import GuardError, ModelError, ToolError, VaultError
from si_console.guard import GuardState, check_tool
from si_console.state_store import StateStore
from si_console.tools import (
    FIXED_MENU,
    effective_tag,
    tool_names_for_role,
    tools_for_role,
    validate_tool_call,
)
from si_console.vault import (
    TaskNote,
    append_log,
    create_task,
    list_tasks,
    new_task_body,
    read_note,
    update_status,
    write_note,
)

# System prompt for the coordinator. Short on purpose. The model gets
# the task note, the chain, the portfolio, and the fixed menu. It does
# not get free text from other files. It does not get a way to bypass
# GUARD, because GUARD is code, not a prompt rule.
SYSTEM_PROMPT = (
    "You are the SI Console coordinator. Pick actions from the fixed "
    "menu only. Return tool calls, not plain text. Plain text never "
    "executes anything. You do not make trading decisions. You do not "
    "rank sectors. The rules engine computes the numbers. You route "
    "work: signal, then risk, then execution, then back to signal."
)

# The coordinator reads kill state from state.json, which the bridge
# writes. Module level so tests can swap it, same pattern as bridge.
state_store = StateStore()


# Injectable clock and sleep. The approval wait needs a real 120 s
# deadline in production and a fake clock in tests, so it never sleeps
# two minutes in CI.
def _monotonic() -> float:
    return time.monotonic()


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


@dataclass
class LoopResult:
    """What one task run did, so the caller can log it and show it."""

    task_id: str
    done: bool
    rounds_used: int
    reason_code: str = ""
    log_lines: list = field(default_factory=list)


def validate_action(action: dict, task: TaskNote) -> None:
    """Validate one coordinator action before anything happens. A rejected
    reply never runs a tool. A rejected reply never changes a task
    status, except to log the error."""
    if not isinstance(action, dict):
        raise ToolError("BAD_JSON", "Action is not a JSON object.")
    name = action.get("action")
    if name not in FIXED_MENU:
        raise ToolError("BAD_ACTION", f"Action is not in the fixed menu: {name!r}.")
    # Required fields per action. The full schema lives in tools.py.
    # This is the cheap check. The tool validator does the deep check.
    if name == "create_task" and not action.get("task_id"):
        raise ToolError("BAD_SCHEMA", "create_task needs task_id.")
    if name == "create_task" and action.get("ticker"):
        if action["ticker"] not in config.ALLOWED_TICKERS:
            raise ToolError("BAD_TICKER", f"Ticker not allowed: {action['ticker']}.")
    if name == "create_task" and action.get("amount") is not None:
        if not isinstance(action["amount"], (int, float)) or action["amount"] < 0:
            raise ToolError("BAD_AMOUNT", "Amount must be a number, zero or more.")
    if name == "create_task":
        deps = action.get("depends_on")
        if deps is not None and not isinstance(deps, list):
            raise ToolError("BAD_SCHEMA", "depends_on must be a list of task ids.")
        for dep in deps or []:
            if not isinstance(dep, str):
                raise ToolError("BAD_DEPENDENCY", f"depends_on id is not a string: {dep!r}.")
            try:
                read_note(dep)
            except Exception:
                raise ToolError(
                    "BAD_DEPENDENCY", f"depends_on id does not exist: {dep}."
                ) from None
    if name == "create_task":
        existing = [t.id for t in list_tasks()]
        if action["task_id"] in existing:
            raise ToolError(
                "DUPLICATE_TASK", f"Task id already exists: {action['task_id']}."
            )


def run_task(task_id: str, guard_state: GuardState, pane: str | None = None) -> LoopResult:
    """Run one task through the coordinator loop. Max 3 rounds.

    Step 1. Read the task. If kill is active, do not pick it up.
    Step 2. Build a prompt from the task note, the chain, and the
    portfolio only. Step 3. Call DeepSeek with the role tool list.
    Step 4. Validate each tool call. One bad call discards the whole
    reply. Step 5. Run each valid call through GUARD. SAFE tools run
    at once. NEEDS APPROVAL tools pause for the green or red button.
    Step 6. Write a log line. Step 7. Count one round. Done, or loop,
    or block at 3 rounds with ROUND_LIMIT and an escalation note.
    The model comes from the T0 chain for `pane` (arena pane A, B or
    C; default SI_COORDINATOR_PANE). The router falls back inside the
    chain, so a ModelError here means every T0 model failed.
    """
    pane = pane or config.COORDINATOR_PANE
    if guard_state.kill_active:
        return LoopResult(task_id, False, 0, "KILL_SWITCH")
    task = read_note(task_id)
    # The GuardState is shared across tasks in serve_forever. Reset
    # the approval state here so a green press for the previous task
    # can never authorise a risky call on this one.
    guard_state.approval_pending = False
    guard_state.approved_by = ""
    guard_state.approved_tool = ""
    guard_state.approved_args = {}
    chain = list_tasks()[:5]
    context = build_context(chain, current=task)
    messages = context.text
    rounds = 0
    log_lines: list[str] = []

    while rounds < config.ROUND_LIMIT:
        # A round can take 30 s or more. Re-read kill state before
        # every round so a kill pressed mid-task stops the next model
        # call and the next tool call, not only the next task.
        if _killed_in_store():
            guard_state.kill_active = True
        if guard_state.kill_active:
            log_lines.append(f"round {rounds + 1} skipped: KILL_SWITCH")
            return LoopResult(task_id, False, rounds, "KILL_SWITCH", log_lines)
        rounds += 1
        task.round = rounds
        try:
            reply = models.complete(
                config.COORDINATOR,
                messages,
                system=SYSTEM_PROMPT,
                tools=tools_for_role(task.agent),
                pane=pane,
                route_reason=f"orchestrator task {task_id}",
            )
            if config.DEMO_MODE:
                from si_console import demo_events
                demo_events.append(
                    pane, "COORD", "working", f"Round {rounds}: model call",
                    f"{reply.provider}/{reply.model}",
                )
        except ModelError as exc:
            # One retry, then block. Do not retry forever. In booth
            # mode the recorded fallback takes over after this.
            log_lines.append(f"round {rounds} API error: {exc.code}")
            if exc.code == "COST_CAP_HIT":
                # The daily cap is hit: retrying would hit it again
                # and burn rounds. Escalate at once with the cap
                # reason, so the human sees COST_CAP_HIT, not a
                # generic API timeout after three wasted rounds.
                return _escalate(task, rounds, "COST_CAP_HIT", log_lines)
            if rounds < config.ROUND_LIMIT:
                time.sleep(5)
                continue
            return _escalate(task, rounds, "API_TIMEOUT", log_lines)
        if reply.data is not None:
            # Structured JSON answer instead of tool calls. Validate
            # it against the fixed menu, the same way as a tool call.
            # A failed check discards the whole reply, never partly.
            try:
                validate_action(reply.data, task)
            except ToolError as exc:
                log_lines.append(f"round {rounds} rejected: {exc.code}")
                if rounds >= config.ROUND_LIMIT:
                    return _escalate(task, rounds, exc.code, log_lines)
                continue
            log_lines.append(f"round {rounds} action {reply.data.get('action')} valid")
            continue
        if not reply.tool_calls:
            # No tool call and no final answer is a failed round.
            # A plain text answer must become a menu action, or the
            # task is blocked with BAD_OUTPUT. Plain text never runs.
            log_lines.append(f"round {rounds} no tool call, BAD_OUTPUT")
            return _escalate(task, rounds, "BAD_OUTPUT", log_lines)
        try:
            for call in reply.tool_calls:
                result = _run_one_tool_call(call, task, guard_state, log_lines)
                # Only dispatch_worker can escalate a task: it is the
                # one tool whose result is a worker verdict, not data.
                # Any other tool returning a dict with status
                # "escalate" as data must not block the task.
                if call.get("function", {}).get("name") != "dispatch_worker":
                    continue
                # A worker that escalates (or has no $0 path) is not a
                # result the model can fix in the next round: the
                # worker already said it cannot do the task. Escalate
                # the task at once, with a visible vault note and the
                # reason on screen, instead of burning the remaining
                # rounds and model calls on a worker that already
                # refused. A worker that hits the cost cap escalates
                # with COST_CAP_HIT, not WORKER_ESCALATE, so the human
                # sees the cap. The detail is in the note log.
                if isinstance(result, dict) and result.get("status") in (
                    "escalate",
                    "zero_path",
                    "cap",
                ):
                    if result["status"] == "cap":
                        reason = "COST_CAP_HIT"
                    elif result["status"] == "escalate":
                        reason = "WORKER_ESCALATE"
                    else:
                        reason = "WORKER_ZERO_PATH"
                    log_lines.append(f"worker {result['status']}: {result.get('detail', '')}")
                    return _escalate(task, rounds, reason, log_lines)
        except (ToolError, GuardError, VaultError) as exc:
            # A GUARD block is a rejected reply, same as a bad tool
            # call. It must never crash the loop. A blocked tool
            # call discards the whole reply, logs the reason, and
            # the loop continues or escalates at the round limit.
            # A VaultError is a rejected round the same way: it must
            # never escape run_task. But a broken vault fails the
            # same way every round, so do not call the model again
            # and burn the round limit: fail fast.
            log_lines.append(f"round {rounds} rejected: {exc.code}")
            if isinstance(exc, VaultError):
                # Fail fast, but report the note's own state first
                # when it is blocked or done: a task the bridge
                # blocked (kill, reject, timeout) while the vault
                # failed should report its real reason, not
                # VAULT_ERROR. The re-read is best effort: a broken
                # vault usually fails it too.
                try:
                    current = read_note(task_id)
                except VaultError:
                    current = None
                if current is not None and current.status in ("blocked", "done"):
                    return LoopResult(
                        task_id,
                        current.status == "done",
                        rounds,
                        current.risk_reason,
                        log_lines,
                    )
                return LoopResult(task_id, False, rounds, "VAULT_ERROR", log_lines)
            # Re-read first: the bridge may have written a green press
            # or a kill block since this copy was read.
            try:
                task = read_note(task.id)
            except VaultError:
                return LoopResult(task_id, False, rounds, "VAULT_ERROR", log_lines)
            append_log(task, f"round {rounds} rejected {exc.code}")
            try:
                write_note(task)
            except VaultError:
                return LoopResult(task_id, False, rounds, "VAULT_ERROR", log_lines)
            if task.status == "blocked":
                return LoopResult(task_id, False, rounds, task.risk_reason, log_lines)
            if rounds >= config.ROUND_LIMIT:
                return _escalate(task, rounds, exc.code, log_lines)
            continue
        # The tool results go back into the next prompt. This is a
        # skeleton, so the results are logged, not re-sent as full
        # DeepSeek message history. The real build must keep the
        # message list and append tool results to it, so the model can
        # see what its last call returned.
        messages += "\n" + "\n".join(log_lines[-3:])
        try:
            task = read_note(task_id)
        except VaultError:
            return LoopResult(task_id, False, rounds, "VAULT_ERROR", log_lines)
        if task.status == "done":
            return LoopResult(task_id, True, rounds, "", log_lines)
        if task.status == "blocked":
            return LoopResult(task_id, False, rounds, task.risk_reason, log_lines)
    return _escalate(task, rounds, "ROUND_LIMIT", log_lines)


def _await_approval(
    task: TaskNote, name: str, args: dict, state: GuardState, log: list
) -> str:
    """Ask the bridge for a green press and wait for the note to change.

    Returns "approved", "rejected", "timeout", "killed", "gone" or
    "error". Only "approved" may run the tool. Every other outcome
    leaves the tool unrun and the task is not revived later.

    The bridge owns the 120 s expiry and the green LED, because it owns
    the button. This loop keeps a hard safety deadline five seconds
    later, so a dead bridge can never hang the coordinator forever.
    The task note is the truth: green sets approved_by to human, red
    sets blocked with HUMAN_REJECT, expiry sets blocked with
    HUMAN_TIMEOUT. The request file is cleared on every exit path.
    """
    command = approval.command_for(name, args)
    try:
        # Publish the request first. A press that lands after this
        # point is for this request and must never be cleared. Then
        # re-read fresh and clear a stale approval: a press for an
        # earlier tool that then failed leaves approved_by in the
        # note, and without the clear the bridge poll would treat it
        # as a granted request and the coordinator would accept
        # without a new press. The comparison uses approved_at
        # against the requested_at just written: a press after the
        # request has an approved_at newer than requested_at and is
        # kept. Unparseable, missing or naive approved_at counts as
        # stale and is cleared, which fails closed. The re-read is
        # fresh, so writing the note back cannot clobber a kill
        # block that landed before it; the poll loop below handles
        # a blocked or done task.
        request = approval.write_request(task.id, name, args, command)
        current = read_note(task.id)
        if current.approved_by == "human":
            approved_ts = approval.approved_timestamp(current.approved_at)
            try:
                requested_ts = float(request.get("requested_at"))
            except (TypeError, ValueError):
                requested_ts = 0
            if approved_ts is None or requested_ts == 0 or approved_ts <= requested_ts:
                current.approved_by = ""
                current.approved_at = ""
        append_log(current, f"approval requested for {name}: {command}")
        write_note(current)
    except Exception:
        approval.clear_request(task.id)
        return "error"
    deadline = _monotonic() + config.APPROVAL_TIMEOUT_SECONDS + 5
    while True:
        if state.kill_active or _killed_in_store():
            approval.clear_request(task.id)
            return "killed"
        try:
            current = read_note(task.id)
        except VaultError:
            approval.clear_request(task.id)
            return "gone"
        if current.status in ("blocked", "done"):
            approval.clear_request(task.id)
            # The bridge normally blocks at 120 s before this safety
            # deadline. Keep the reason accurate in the log.
            if current.risk_reason == "HUMAN_TIMEOUT":
                return "timeout"
            return "rejected"
        if current.approved_by == "human" and current.status == "working":
            # The approval counts only when our request is gone: the
            # bridge clears it when a green press resolves it. A note
            # that already said approved before we asked (for example
            # a press for an earlier tool that then failed) must not
            # satisfy this request. Without this check a failed tool
            # would leave its approval reusable for a different tool.
            # When the request is still pending, fall through to the
            # deadline check and the sleep below: keep waiting for a
            # press on this request.
            if not approval.read_request():
                approval.clear_request(task.id)
                state.approval_pending = True
                state.approved_by = "human"
                # Bind the approval to this exact action. The fast
                # path in _run_one_tool_call checks this binding, so
                # a retry of the same call may use it but a different
                # call may not.
                state.approved_tool = name
                state.approved_args = args
                return "approved"
        if _monotonic() >= deadline:
            approval.clear_request(task.id)
            try:
                update_status(task.id, "blocked", "HUMAN_TIMEOUT")
            except VaultError:
                pass
            return "timeout"
        _sleep(approval.POLL_SECONDS)


def _is_task_note_write(path: str) -> bool:
    """True when the path resolves to a file under the vault tasks/ dir.

    Resolved, not string-matched: a symlink from log/ to tasks/, or a
    spelling with ./, .. or backslashes, must not smuggle a task-note
    write past the guard. A task note written this way would bypass
    update_status, its terminal check, and the approval tag, so a
    write the human approved as a file edit could set the status to
    done, or change the ticker, amount and proposal, without a press
    for that action. Task notes are changed only through
    update_task_status and create_task_note.
    """
    from pathlib import Path

    from si_console.vault import resolve_note

    try:
        resolved = resolve_note(path)
        root = Path(config.VAULT_PATH).resolve()
        rel = resolved.relative_to(root)
    except (VaultError, ValueError):
        # Unresolvable here: the body's own resolve rejects it.
        return False
    return bool(rel.parts) and rel.parts[0] == "tasks"


def _run_one_tool_call(call: dict, task: TaskNote, state: GuardState, log: list) -> dict | None:
    """Validate one tool call, check it with GUARD, then run it.

    This is a skeleton dispatcher. Each branch is short on purpose.
    The real build fills in the tool bodies. The validation, the
    approval wait and the GUARD check are the parts that must not
    change shape. Returns the tool result dict, or None when the call
    did not run (approval refused, killed, or the task went away):
    run_task uses it to spot a worker escalation.
    """
    if not isinstance(call, dict):
        raise ToolError("BAD_JSON", "Tool call is not a JSON object.")
    func = call.get("function", {})
    if not isinstance(func, dict):
        raise ToolError("BAD_JSON", "Tool call has no function object.")
    name = func.get("name", "")
    # Provider tool_calls arrive unvalidated: arguments may be a
    # dict already, a JSON string, or a wrong type (None, int). The
    # old code only caught JSONDecodeError, so a dict/None/int
    # argument raised TypeError out of run_task instead of being a
    # rejected round.
    raw_args = func.get("arguments", "{}")
    if isinstance(raw_args, dict):
        args = raw_args
    elif isinstance(raw_args, str):
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError:
            raise ToolError("BAD_JSON", "Tool arguments are not valid JSON.") from None
    else:
        raise ToolError("BAD_JSON", "Tool arguments are not a JSON object.")
    if not isinstance(args, dict):
        raise ToolError("BAD_JSON", "Tool arguments are not a JSON object.")
    validate_tool_call(name, args)
    # An agent may only act on its own task. The body runs on
    # args["task_id"], while GUARD and the approval request are bound
    # to the loop task. Without this check a task could finish, block
    # or re-queue another agent's task, and a green press for this
    # task would authorise an action on that one. Re-queueing a done
    # task would run its tool a second time with no new press.
    # Creating a child task is allowed (create_task_note), but acting
    # for it is not: the child runs on its own when the coordinator
    # picks it up.
    if name in ("update_task_status", "dispatch_worker"):
        if args.get("task_id") != task.id:
            raise GuardError(
                "GUARD_BLOCK",
                "A task may only change its own status or dispatch its own work.",
                remedy="Use the running task id.",
            )
    if name == "vault_write" and _is_task_note_write(args.get("path", "")):
        raise GuardError(
            "GUARD_BLOCK",
            "Task notes are changed only through update_task_status and create_task_note, never by vault_write.",
            remedy="Use update_task_status for status, or write a non-task path.",
        )
    # The tag depends on the call, not only the tool: done on an order
    # task needs approval even though update_task_status is SAFE.
    tag = effective_tag(name, args)
    # GUARD checks the tool name against the tools this role may
    # call. tool_names_for_role returns tool names. Do not pass
    # tool.roles here: that set holds role names, and a tool name
    # is never in it, so every call would be blocked.
    if tag == "NEEDS APPROVAL":
        try:
            current = read_note(task.id)
        except VaultError:
            # Fail closed: no note, no approval, no run. Do not raise a
            # ToolError here, because its code is not a reason code and
            # the round limit would try to write it to the vault.
            log.append(f"not run {name}: task unreadable")
            return
        if current.status in ("blocked", "done"):
            log.append(f"not run {name}: task {current.status}")
            return
        # Fast path: the note still carries an unconsumed approval for
        # this task, but only for the exact action it was granted for.
        # The binding is set by _await_approval in this run; a note
        # that says approved with no binding (for example a press for
        # an earlier tool that then failed) authorises nothing, and
        # the call falls through to a new request below.
        fast_path = (
            current.approved_by == "human"
            and current.status == "working"
            and state.approved_tool == name
            and state.approved_args == args
        )
        if fast_path:
            state.approved_by = "human"
            state.approval_pending = True
        else:
            # Preflight kill, role and risk checks before asking for a
            # press, so a tool the role may not call never reaches the
            # green button. Approval is faked only for this preflight;
            # the real state is set after the note says human.
            preflight = GuardState(
                kill_active=state.kill_active,
                approval_pending=True,
                approved_by="human",
                risk_check=state.risk_check,
            )
            check_tool(
                name, tag, task.agent, tool_names_for_role(task.agent), preflight, task
            )
            outcome = _await_approval(task, name, args, state, log)
            if outcome != "approved":
                log.append(f"approval {outcome} for {name}, not run")
                try:
                    latest = read_note(task.id)
                except VaultError:
                    return
                append_log(latest, f"approval {outcome} for {name}, not run")
                write_note(latest)
                return
    check_tool(name, tag, task.agent, tool_names_for_role(task.agent), state, task)
    # Re-check kill right before the run, for every tool: a kill can
    # land mid-round, and state.kill_active is only refreshed at the
    # round top. A killed console runs nothing, not even SAFE tools
    # that create tasks or publish messages.
    if _killed_in_store():
        log.append(f"not run {name}: killed")
        return
    if tag == "NEEDS APPROVAL":
        # Re-check the note status too: the bridge blocks the note
        # when the kill flips. Do not run a risky tool on a task that
        # is no longer working.
        try:
            fresh = read_note(task.id)
        except VaultError:
            log.append(f"not run {name}: task unreadable")
            return
        if fresh.status in ("blocked", "done"):
            log.append(f"not run {name}: task {fresh.status} after approval")
            return
    # Now the tool actually runs. Validation, GUARD and approval are
    # already done, so the body does no policy of its own. A body
    # failure is a rejected round, not a crash: the loop can retry or
    # escalate. The result goes into the note log so the next round
    # and the screens can see what happened.
    # Record only calls that passed validation, GUARD and the gate.
    # A rejected or unapproved call never enters the replay file.
    try:
        recorder.append(name, args, task.id)
    except Exception as exc:  # noqa: BLE001 - recording must not break a run
        log.append(f"record failed: {type(exc).__name__}")
    try:
        result = tool_runtime.run(name, args, task)
    except ToolError as exc:
        log.append(f"tool {name} failed: {exc.code}")
        raise
    except Exception as exc:  # noqa: BLE001 - a broken body must not kill the service
        log.append(f"tool {name} failed: TOOL_ERROR")
        raise ToolError("TOOL_ERROR", f"Tool {name} failed: {exc}") from None
    log.append(f"ran {name}")
    # One press, one action. The approval that authorised this call is
    # spent: clear it from the note and from this loop's state, so a
    # later risky call waits for a new press. This supersedes the Nov 28
    # decision "one green press approves one task". A failed tool call
    # does not spend the approval: the action did not run, so a retry
    # of the same call in a later round may use it, but no other call
    # may, because the binding still names this tool and args.
    if tag == "NEEDS APPROVAL":
        state.approved_by = ""
        state.approval_pending = False
        state.approved_tool = ""
        state.approved_args = {}
    # Re-read before writing: the bridge may have changed approved_by
    # or status while the approval was pending. A stale write here
    # would clobber the green press.
    try:
        latest = read_note(task.id)
    except VaultError:
        latest = task
    if tag == "NEEDS APPROVAL":
        latest.approved_by = ""
    # The result is only used for the log line, so a non-plain value
    # must not crash the loop the way the TaskNote return did. But it
    # is still a contract break: flag it in the log and in the note,
    # instead of silently stringifying it. Circular structures raise
    # ValueError, not TypeError, so catch both.
    try:
        result_text = json.dumps(result, ensure_ascii=False)
    except (TypeError, ValueError):
        log.append(f"tool {name} returned a non-plain result, logged as text")
        append_log(latest, f"tool {name} returned a non-plain result, logged as text")
        # default=str does not apply to containers, so a circular
        # structure still raises ValueError from the fallback. Fall
        # back to repr, which never raises on a circular structure.
        try:
            result_text = json.dumps(result, ensure_ascii=False, default=str)
        except ValueError:
            result_text = repr(result)[:500]
    append_log(latest, f"ran {name}: {result_text[:500]}")
    try:
        write_note(latest)
    except VaultError as exc:
        # The tool already ran. Try once more to record that in the
        # note, so the next round (and a human reading the note) can
        # see the tool ran even though the spend write failed.
        # Without this a retry would re-execute a tool that already
        # ran, and dispatch_worker is not idempotent: it would spend
        # and write a second note.
        log.append(f"spend write failed for {name}: {exc.code}")
        try:
            retry = read_note(task.id)
            if tag == "NEEDS APPROVAL":
                # The retry must not leave a live approval behind:
                # the tool already ran, so its approval is spent.
                # A leftover approved_by is exactly the stale
                # approval shape _await_approval is built to kill.
                retry.approved_by = ""
                retry.approved_at = ""
            append_log(retry, f"ran {name}: {result_text[:500]}")
            append_log(retry, f"spend write failed for {name}: {exc.code}")
            write_note(retry)
        except VaultError:
            pass
        # A VaultError, not a ToolError, so run_task fails fast on
        # a broken vault instead of burning the remaining rounds
        # (and model calls, each of which can ask for a new press)
        # on a write that will fail the same way every round.
        raise VaultError(
            "vault_write_fail", f"Could not write the note after {name}."
        ) from None
    return result


def _escalate(task: TaskNote, rounds: int, reason: str, log_lines: list) -> LoopResult:
    """Mark a task blocked and write an escalation note.

    The escalation note says what was tried in each round and what is
    missing. The screens show ESCALATE TO HUMAN. The COORD LED
    fast blinks, which means blocked. A human clears it by pressing
    red to reject and start a new proposal, or by writing a new task.
    """
    try:
        task = read_note(task.id)
    except VaultError:
        return LoopResult(task.id, False, rounds, "VAULT_ERROR", log_lines)
    # Blocked and done are terminal. A done task has nothing to
    # escalate, and the result must say so: done True, not False.
    # An already-blocked task keeps its original reason; the result
    # reports that reason, not the new one. The escalation note below
    # still records what was tried.
    if task.status == "done":
        return LoopResult(task.id, True, rounds, task.risk_reason, log_lines)
    if task.status == "blocked":
        result_reason = task.risk_reason or reason
    else:
        try:
            update_status(task.id, "blocked", reason)
        except VaultError as exc:
            # Blocked by the bridge between the read and the update
            # (a kill, a reject, a timeout). The task is already
            # blocked with the right reason, so keep that reason and
            # fall through to the escalation note, the same as the
            # already-blocked branch. Any other vault failure is a
            # real outage.
            if exc.code != "bad_status":
                return LoopResult(task.id, False, rounds, "VAULT_ERROR", log_lines)
            try:
                current = read_note(task.id)
            except VaultError:
                return LoopResult(task.id, False, rounds, "VAULT_ERROR", log_lines)
            result_reason = current.risk_reason or reason
        else:
            result_reason = reason
    note = TaskNote(
        id=f"{task.id}-escalate",
        agent="coordinator",
        status="blocked",
        type="narration",
        mode=task.mode,
        depends_on=[task.id],
        risk_reason=reason,
        lang=task.lang,
        body=new_task_body(
            summary=f"Escalated after {rounds} rounds. Reason {reason}.",
            numbers="Rounds tried: " + str(rounds) + ".",
            next_step="Human: press red to reject, or write a new task note.",
            deps=[task.id],
        ),
    )
    try:
        create_task(note, initial_status="blocked")
    except Exception:
        # The escalation note is helpful, not required. If it cannot
        # be created, the blocked task is still the truth.
        pass
    return LoopResult(task.id, False, rounds, result_reason, log_lines)


# Set by _killed_in_store the first time it logs a corrupt state.json.
_kill_read_logged = False


def _killed_in_store() -> bool:
    """True when state.json says the console is frozen: the kill
    switch is on, or it was released but no green press resumed yet.
    An unreadable state.json counts as killed (fail closed). A
    missing file is not killed (first boot). A corrupt file is
    killed: read_strict raises on corrupt JSON, and the except
    below turns that into killed. The corrupt file is logged once,
    with its path: this runs before every tool call, so logging on
    every call would flood the service log, and the bridge (which
    owns state.json) disagrees with the coordinator while the file
    is corrupt, so the disagreement must be visible somewhere."""
    global _kill_read_logged
    try:
        state = state_store.read_strict()
    except Exception as exc:
        if not _kill_read_logged:
            _kill_read_logged = True
            print(f"coordinator: state.json unreadable ({exc}), treating as killed")
        return True
    return bool(state.get("kill_active", False) or state.get("resume_required", False))


def serve_forever() -> None:
    """Run the coordinator as a service. Pick up the next queued
    task, run it, wait 1 second, repeat. If kill is active, wait
    and do not pick up a task. This is the entry point the systemd
    unit runs. The loop never calls DeepSeek for a blocked task."""
    state = GuardState()
    last_watchdog = _monotonic()
    while True:
        # The bridge owns kill state and writes it to state.json.
        # Refresh every iteration so a kill reaches this loop. The
        # vault and state.json are the source of truth, not a copy
        # held here since startup.
        # If state.json is unreadable, fail closed: treat it as killed
        # until the next scan can read it. A released kill switch still
        # counts as killed until a green press resumes (resume_required).
        state.kill_active = _killed_in_store()
        # A task in working for more than STUCK_SECONDS never finishes
        # on its own. Block it so the queue never picks it up again.
        # Skipped while killed: the bridge already blocks every
        # working task when the kill switch flips, and a watchdog
        # write mid-freeze would race it and make the reason code
        # nondeterministic (STUCK vs KILL_SWITCH). Never let the
        # watchdog kill this loop: a vault hiccup is logged, not fatal.
        if not state.kill_active and _monotonic() - last_watchdog >= 30:
            try:
                stuck_watchdog(state)
            except Exception as exc:  # noqa: BLE001 - watchdog must not kill the loop
                print(f"coordinator: watchdog failed: {type(exc).__name__}")
            last_watchdog = _monotonic()
        if state.kill_active:
            time.sleep(1)
            continue
        task = None
        try:
            task = pick_next_task()
        except Exception as exc:  # noqa: BLE001 - vault unreadable: wait, retry
            print(f"coordinator: could not list tasks: {getattr(exc, 'code', type(exc).__name__)}")
        if task is None:
            time.sleep(1)
            continue
        try:
            update_status(task.id, "working")
            run_task(task.id, state)
        except Exception as exc:  # noqa: BLE001 - the service must not die
            # One bad note, a vault hiccup, or an unexpected client error
            # must not crash the service into a systemd restart loop.
            # Block the task so the queue does not pick it up again.
            code = getattr(exc, "code", "") or type(exc).__name__
            try:
                update_status(task.id, "blocked", "ESCALATE")
            except Exception:
                pass
            print(f"coordinator: task {task.id} failed: {code}")
        time.sleep(1)


def pick_next_task() -> TaskNote | None:
    """The next queued task, oldest first. None when the queue is empty."""
    queued = list_tasks(status="queued")
    if not queued:
        return None
    return sorted(queued, key=lambda t: t.created or "")[0]


def stuck_watchdog(guard_state: GuardState) -> list[str]:
    """Find tasks stuck in working too long and block them.

    Runs every 30 seconds. Needs no LLM call. A task in working for
    more than 300 seconds becomes blocked with reason STUCK.
    """
    blocked: list[str] = []
    now = datetime.now(timezone.utc)
    for task in list_tasks(status="working"):
        try:
            updated = datetime.fromisoformat(task.updated)
        except ValueError:
            continue
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        if (now - updated).total_seconds() > config.STUCK_SECONDS:
            if _killed_in_store():
                # Kill landed mid-sweep. Stop: the bridge owns the
                # freeze and blocks the rest as KILL_SWITCH.
                return blocked
            update_status(task.id, "blocked", "STUCK")
            blocked.append(task.id)
    return blocked


if __name__ == "__main__":
    serve_forever()
