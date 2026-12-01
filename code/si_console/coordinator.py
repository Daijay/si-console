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

from si_console import approval, config, models, tool_runtime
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
        for dep in action.get("depends_on") or []:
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
        except ModelError as exc:
            # One retry, then block. Do not retry forever. In booth
            # mode the recorded fallback takes over after this.
            log_lines.append(f"round {rounds} API error: {exc.code}")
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
                _run_one_tool_call(call, task, guard_state, log_lines)
        except (ToolError, GuardError) as exc:
            # A GUARD block is a rejected reply, same as a bad tool
            # call. It must never crash the loop. A blocked tool
            # call discards the whole reply, logs the reason, and
            # the loop continues or escalates at the round limit.
            log_lines.append(f"round {rounds} rejected: {exc.code}")
            # Re-read first: the bridge may have written a green press
            # or a kill block since this copy was read.
            try:
                task = read_note(task.id)
            except VaultError:
                return LoopResult(task_id, False, rounds, "VAULT_ERROR", log_lines)
            append_log(task, f"round {rounds} rejected {exc.code}")
            write_note(task)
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
        task = read_note(task_id)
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
        # Log first, then publish the request. If the file were written
        # first, a very fast green press could land between the two
        # writes and be overwritten by the stale note below.
        append_log(task, f"approval requested for {name}: {command}")
        write_note(task)
        approval.write_request(task.id, name, args, command)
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
            approval.clear_request(task.id)
            state.approval_pending = True
            state.approved_by = "human"
            return "approved"
        if _monotonic() >= deadline:
            approval.clear_request(task.id)
            try:
                update_status(task.id, "blocked", "HUMAN_TIMEOUT")
            except VaultError:
                pass
            return "timeout"
        _sleep(approval.POLL_SECONDS)


def _run_one_tool_call(call: dict, task: TaskNote, state: GuardState, log: list) -> None:
    """Validate one tool call, check it with GUARD, then run it.

    This is a skeleton dispatcher. Each branch is short on purpose.
    The real build fills in the tool bodies. The validation, the
    approval wait and the GUARD check are the parts that must not
    change shape.
    """
    func = call.get("function", {})
    name = func.get("name", "")
    try:
        args = json.loads(func.get("arguments", "{}"))
    except json.JSONDecodeError:
        raise ToolError("BAD_JSON", "Tool arguments are not valid JSON.") from None
    validate_tool_call(name, args)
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
        if current.approved_by == "human" and current.status == "working":
            # One green press approves one task. A later risky call on
            # the same approved task runs without a second press.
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
    # Now the tool actually runs. Validation, GUARD and approval are
    # already done, so the body does no policy of its own. A body
    # failure is a rejected round, not a crash: the loop can retry or
    # escalate. The result goes into the note log so the next round
    # and the screens can see what happened.
    try:
        result = tool_runtime.run(name, args, task)
    except ToolError as exc:
        log.append(f"tool {name} failed: {exc.code}")
        raise
    except Exception as exc:  # noqa: BLE001 - a broken body must not kill the service
        log.append(f"tool {name} failed: TOOL_ERROR")
        raise ToolError("TOOL_ERROR", f"Tool {name} failed: {exc}") from None
    log.append(f"ran {name}")
    # Re-read before writing: the bridge may have changed approved_by
    # or status while the approval was pending. A stale write here
    # would clobber the green press.
    try:
        latest = read_note(task.id)
    except VaultError:
        latest = task
    append_log(latest, f"ran {name}: {json.dumps(result, ensure_ascii=False)[:500]}")
    write_note(latest)


def _escalate(task: TaskNote, rounds: int, reason: str, log_lines: list) -> LoopResult:
    """Mark a task blocked and write an escalation note.

    The escalation note says what was tried in each round and what is
    missing. The screens show ESCALATE TO HUMAN. The COORD LED
    fast blinks, which means blocked. A human clears it by pressing
    red to reject and start a new proposal, or by writing a new task.
    """
    task = read_note(task.id)
    update_status(task.id, "blocked", reason)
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
    return LoopResult(task.id, False, rounds, reason, log_lines)


def _killed_in_store() -> bool:
    """True when state.json says the console is frozen: the kill
    switch is on, or it was released but no green press resumed yet.
    An unreadable state.json counts as killed (fail closed)."""
    try:
        state = state_store.read()
    except Exception:
        return True
    return bool(state.get("kill_active", False) or state.get("resume_required", False))


def serve_forever() -> None:
    """Run the coordinator as a service. Pick up the next queued
    task, run it, wait 1 second, repeat. If kill is active, wait
    and do not pick up a task. This is the entry point the systemd
    unit runs. The loop never calls DeepSeek for a blocked task."""
    state = GuardState()
    while True:
        # The bridge owns kill state and writes it to state.json.
        # Refresh every iteration so a kill reaches this loop. The
        # vault and state.json are the source of truth, not a copy
        # held here since startup.
        # If state.json is unreadable, fail closed: treat it as killed
        # until the next scan can read it. A released kill switch still
        # counts as killed until a green press resumes (resume_required).
        state.kill_active = _killed_in_store()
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
            update_status(task.id, "blocked", "STUCK")
            blocked.append(task.id)
    return blocked


if __name__ == "__main__":
    serve_forever()
