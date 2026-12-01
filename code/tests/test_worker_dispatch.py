# Worker dispatch tests. No model, no key, no network: router.dispatch
# is mocked. These check the fixed menu, the skill and tier allow lists,
# the approval gate, the worker note, and that escalation and an empty
# reply are failures rather than a silent success.
"""Worker dispatch tests with a mocked router."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, models, router, tool_runtime
from si_console.errors import ToolError
from si_console.guard import GuardState
from si_console.tools import validate_tool_call
from si_console.vault import TaskNote, create_task, new_task_body

ARGS = {"agent": "t2", "prompt": "Summarize the notes.", "skill": "summary", "task_id": "t-001"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    create_task(
        TaskNote(
            id="t-001",
            agent="coordinator",
            status="working",
            type="signal",
            body=new_task_body("S.", "N.", "N.", []),
        )
    )
    return root


def _reply(text="Done.", tier="t2"):
    return models.ModelReply(
        text=text, tier=tier, provider="test", model="test",
        input_tokens=1, output_tokens=1,
    )


def test_registry_and_fixed_menu_agree():
    from si_console.tools import FIXED_MENU, TOOLS

    assert "dispatch_worker" in TOOLS
    assert "dispatch_worker" in FIXED_MENU
    assert TOOLS["dispatch_worker"].roles == {"coordinator"}


def test_valid_call_passes_validation(env):
    validate_tool_call("dispatch_worker", ARGS)


def test_unknown_skill_is_rejected(env):
    with pytest.raises(ToolError) as exc:
        validate_tool_call("dispatch_worker", {**ARGS, "skill": "trade"})
    assert exc.value.code == "BAD_ACTION"


def test_unknown_tier_is_rejected(env):
    with pytest.raises(ToolError):
        validate_tool_call("dispatch_worker", {**ARGS, "agent": "t9"})


def test_model_name_is_not_an_agent(env):
    with pytest.raises(ToolError):
        validate_tool_call("dispatch_worker", {**ARGS, "agent": "deepseek-v4"})


def test_dispatch_writes_worker_note(env, monkeypatch):
    seen = {}

    def fake_dispatch(prompt, **kwargs):
        seen.update(kwargs)
        return router.DispatchResult(
            router.RouteDecision("t2", "skill:summary"), reply=_reply()
        )

    monkeypatch.setattr(router, "dispatch", fake_dispatch)
    result = tool_runtime.dispatch_worker(ARGS)
    assert result["status"] == "dispatched"
    assert result["tier"] == "t2"
    assert seen["skill"] == "summary"
    assert seen["pane"] == config.COORDINATOR_PANE
    assert (env / "research" / result["note"]).is_file()
    text = (env / "research" / result["note"]).read_text(encoding="utf-8")
    assert "Done." in text
    assert "t-001" in text


def test_no_key_in_worker_note(env, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "a-secret-key")
    monkeypatch.setattr(
        router, "dispatch",
        lambda *a, **k: router.DispatchResult(
            router.RouteDecision("t2", "skill:summary"), reply=_reply()
        ),
    )
    result = tool_runtime.dispatch_worker(ARGS)
    note = (env / "research" / result["note"]).read_text(encoding="utf-8")
    assert "a-secret-key" not in note
    assert json.dumps(result).find("a-secret-key") == -1


def test_unknown_target_task_is_rejected(env):
    with pytest.raises(ToolError) as exc:
        tool_runtime.dispatch_worker({**ARGS, "task_id": "missing"})
    assert exc.value.code == "BAD_DEPENDENCY"


def test_empty_reply_is_not_success(env, monkeypatch):
    monkeypatch.setattr(
        router, "dispatch",
        lambda *a, **k: router.DispatchResult(
            router.RouteDecision("t2", "skill:summary"), reply=_reply("")
        ),
    )
    assert tool_runtime.dispatch_worker(ARGS)["status"] == "empty"


def test_escalation_is_a_result_not_a_crash(env, monkeypatch):
    from si_console.errors import EscalationNeeded

    def raise_it(*a, **k):
        raise EscalationNeeded("t1 exhausted")

    monkeypatch.setattr(router, "dispatch", raise_it)
    result = tool_runtime.dispatch_worker(ARGS)
    assert result["status"] == "escalate"
    assert result["detail"] == "t1 exhausted"


def test_zero_path_is_a_result_not_a_crash(env, monkeypatch):
    from si_console.errors import ZeroPathNeeded

    def raise_it(*a, **k):
        raise ZeroPathNeeded("use prewritten sentence")

    monkeypatch.setattr(router, "dispatch", raise_it)
    assert tool_runtime.dispatch_worker(ARGS)["status"] == "zero_path"


def test_call_needs_approval(env, monkeypatch):
    """A worker spends tokens and writes a note, so the gate must fire
    before the router is reached."""
    from si_console import approval, coordinator
    from si_console.vault import read_note
    from si_console.tools import effective_tag

    assert effective_tag("dispatch_worker", ARGS) == "NEEDS APPROVAL"
    called = [0]

    def fake_dispatch(*a, **k):
        called[0] += 1
        return router.DispatchResult(
            router.RouteDecision("t2", "skill:summary"), reply=_reply()
        )

    monkeypatch.setattr(router, "dispatch", fake_dispatch)
    clock = [0.0]
    monkeypatch.setattr(coordinator, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(
        coordinator, "_sleep", lambda seconds: clock.__setitem__(0, clock[0] + 60)
    )
    call = {"function": {"name": "dispatch_worker", "arguments": json.dumps(ARGS)}}
    log = []
    coordinator._run_one_tool_call(call, read_note("t-001"), GuardState(), log)
    assert called[0] == 0
    assert any("approval timeout" in line for line in log)
    assert approval.read_request() == {}
