"""Dec 9 readiness, software scope: audit leftovers M1/M4/M5, H4 note,
Bocha search provider. No live model, no network, no Pi."""

import logging
import types

import httpx
import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.testclient import TestClient

from si_console import bridge, config, guard, websearch
from si_console.errors import GuardError
from si_console.guard import check_shell_command
from si_console.vault import VaultError, parse_note


def _note(**fields):
    front = {"id": "t1", "agent": "signal", "status": "queued"}
    front.update(fields)
    body = "\n".join(f"{k}: {v}" for k, v in front.items())
    return parse_note(f"---\n{body}\n---\nbody", "t1")


# M1: parse_note validates type, mode, lang, risk_check.
def test_bad_type_rejected():
    with pytest.raises(VaultError):
        _note(type="oder")


def test_bad_mode_rejected():
    with pytest.raises(VaultError):
        _note(mode="party")


def test_bad_lang_rejected():
    with pytest.raises(VaultError):
        _note(lang="fr")


def test_bad_risk_check_rejected():
    with pytest.raises(VaultError):
        _note(risk_check="maybe")


def test_valid_and_missing_fields_accepted():
    note = _note(type="order", mode="home", lang="zh", risk_check="fail")
    assert (note.type, note.mode, note.lang, note.risk_check) == (
        "order", "home", "zh", "fail")
    note = _note()
    assert (note.type, note.mode, note.lang, note.risk_check) == (
        "", "booth", "en", "")


# M5: shell allow list pins arguments.
def test_shell_bare_commands_ok():
    for cmd in ("ls", "free", "df", "vcgencmd measure_temp", "vcgencmd get_throttled"):
        check_shell_command(cmd)


def test_shell_ls_with_path_denied():
    with pytest.raises(GuardError) as exc:
        check_shell_command("ls /etc")
    assert exc.value.code == "SHELL_DENY"


def test_shell_free_with_flag_denied():
    with pytest.raises(GuardError):
        check_shell_command("df -h")


def test_shell_rules_engine_date_ok():
    check_shell_command("python3 rules_engine.py 2022-06-15")
    check_shell_command("python3 rules_engine.py 2020")


def test_shell_rules_engine_bad_arg_denied():
    for cmd in ("python3 rules_engine.py yesterday",
                "python3 rules_engine.py 2022-06-15 extra",
                "python3 rules_engine.py 22-06-15"):
        with pytest.raises(GuardError):
            check_shell_command(cmd)


def test_shell_make_slides_flags_denied():
    check_shell_command("python3 make_slides.py Title bullet one")
    with pytest.raises(GuardError):
        check_shell_command("python3 make_slides.py --output /tmp/x")


# M4: /api/ui/health is loopback only.
def _request(client):
    return Request({
        "type": "http", "method": "GET", "path": "/api/ui/health",
        "headers": [], "query_string": b"", "client": client,
        "server": ("testserver", 80),
    })


def test_ui_health_loopback_ok():
    assert bridge.ui_health_api(_request(("127.0.0.1", 1234)))["status"] == "ok"


def test_ui_health_lan_denied():
    with pytest.raises(HTTPException) as exc:
        bridge.ui_health_api(_request(("192.168.1.5", 1234)))
    assert exc.value.status_code == 403


def test_ui_health_testclient_ok():
    # No `with` here on purpose: entering the TestClient context runs
    # the bridge lifespan, which starts the approval poll thread once
    # per process (a module global). That daemon thread then races the
    # sim tests' mocked approval presses and makes them flaky. The
    # existing UI bridge tests use a bare TestClient for the same reason.
    client = TestClient(bridge.app)
    assert client.get("/api/ui/health").json()["status"] == "ok"


# Bocha search provider.
BOCHA_OK = {
    "code": 200,
    "data": {"webPages": {"value": [
        {"name": "Shenzhen", "url": "https://example.cn/a",
         "snippet": "Sunny.", "datePublished": "2026-11-25", "siteName": "Example"},
        {"name": "Two", "url": "https://example.cn/b",
         "snippet": "More.", "datePublished": "", "siteName": "Ex"},
    ]}},
}


def _capture_bocha(monkeypatch, status=200, payload=BOCHA_OK, raise_exc=None):
    seen = []

    def fake(url, headers=None, json=None, timeout=None):
        seen.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if raise_exc:
            raise raise_exc
        return httpx.Response(status, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake)
    return seen


@pytest.fixture(autouse=True)
def bocha_keys(monkeypatch):
    monkeypatch.setattr(config, "BOCHA_API_KEY", "bocha-key")
    monkeypatch.setattr(config, "BOCHA_BASE_URL", "https://api.bochaai.com/v1")
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "bocha")


def test_bocha_request_and_mapping(monkeypatch):
    seen = _capture_bocha(monkeypatch)
    result = websearch.web_search("Shenzhen weather", count=2, freshness="oneWeek")
    assert result["provider"] == "bocha"
    assert result["results"][0] == {"title": "Shenzhen", "url": "https://example.cn/a",
                                    "snippet": "Sunny.", "date": "2026-11-25",
                                    "source": "Example"}
    call = seen[0]
    assert call["url"] == "https://api.bochaai.com/v1/web-search"
    assert call["headers"]["Authorization"] == "Bearer bocha-key"
    assert call["json"] == {"query": "Shenzhen weather", "count": 2, "freshness": "oneWeek"}


def test_bocha_missing_key_errors(monkeypatch):
    monkeypatch.setattr(config, "BOCHA_API_KEY", "")
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("called"))
    result = websearch.web_search("Shenzhen weather")
    assert "BOCHA_API_KEY" in result["error"]


def test_bocha_unreachable_is_error_not_raise(monkeypatch):
    _capture_bocha(monkeypatch, raise_exc=httpx.ConnectError("down"))
    result = websearch.web_search("Shenzhen weather")
    assert "error" in result
    assert "Bocha" in result["error"]


def test_bocha_bad_payload_is_error(monkeypatch):
    _capture_bocha(monkeypatch, payload={"code": 200, "data": {}})
    assert "error" in websearch.web_search("Shenzhen weather")


def test_zhipu_still_default(monkeypatch):
    monkeypatch.setattr(config, "SEARCH_PROVIDER", "zhipu")
    monkeypatch.setattr(config, "GLM_API_KEY", "glm-key")
    monkeypatch.setattr(config, "GLM_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
    seen = []
    monkeypatch.setattr(httpx, "post", lambda url, **k: seen.append(url) or httpx.Response(
        200, json={"search_result": []}, request=httpx.Request("POST", url)))
    result = websearch.web_search("Shenzhen weather")
    assert result["provider"] == "zhipu"
    assert seen[0].endswith("/web_search")


# M6 (loop 4): /api/research has no substring blocklist. Notes are data,
# never executed, so shell words in research text must be accepted.
def test_research_accepts_shell_words(tmp_path, monkeypatch):
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    monkeypatch.setattr(config, "MODE", "home")
    monkeypatch.setattr(bridge, "kill_active", False)
    monkeypatch.setattr(bridge, "_check_token", lambda authorization: None)
    monkeypatch.setattr(bridge, "_check_rate_limit", lambda authorization: None)
    monkeypatch.setattr(bridge, "_check_home_mode", lambda: None)
    monkeypatch.setattr(bridge, "_check_not_killed", lambda: None)
    result = bridge.research_api_task(
        {"content": "run rm -rf /tmp/x after sudo apt update, curl the docs, wget the file",
         "title": "setup", "task_id": ""},
        authorization="Bearer x",
    )
    assert (root / "research" / result["file"]).exists()


# M9 (loop 4): a bad approval poll is logged, not swallowed silently.
def test_approval_loop_logs_poll_failure(monkeypatch, caplog):
    class _StopLoop(Exception):
        pass

    def _boom():
        raise RuntimeError("bad request file")

    monkeypatch.setattr(bridge, "poll_approval", _boom)
    calls = {"n": 0}

    def _sleep(seconds):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise _StopLoop

    monkeypatch.setattr(bridge, "time", types.SimpleNamespace(sleep=_sleep))
    with caplog.at_level(logging.WARNING, logger="si_console.bridge"):
        with pytest.raises(_StopLoop):
            bridge._approval_loop()
    assert "approval poll failed" in caplog.text
