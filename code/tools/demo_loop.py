# End-to-end demo loop on mock pins. No Pi, no key, no network, no
# live model. Runs the booth story once, step by step, and fails loudly
# on the first step that does not behave:
#   typed task -> green runs the tool once -> red blocks -> kill blocks
#   -> intake refused while frozen -> resume then green works -> a
#   120 s expiry never runs -> a reboot with the kill latched stays
#   frozen -> the EN/ZH toggle reaches a typed task -> push to talk
#   transcribes and queues a task through the same intake -> a daily
#   cost cap escalates with COST_CAP_HIT after one model call -> a
#   vault watcher syncs a new task note to state.json within one poll.
# Run from code/: python tools/demo_loop.py
"""End-to-end demo loop. Mock pins, fake model, temp vault."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from si_console import approval, bridge, config, coordinator, intake, models, stt  # noqa: E402
from si_console.coordinator import run_task  # noqa: E402
from si_console.gpio_layer import FakeGPIO, GPIOLayer  # noqa: E402
from si_console.gpio_map import KILL_SWITCH, LANG_TOGGLE, PTT_BUTTON  # noqa: E402
from si_console.guard import GuardState  # noqa: E402
from si_console.state_store import ClaimStore, StateStore  # noqa: E402
from si_console.vault import list_tasks, read_note  # noqa: E402


def _reply(tool_calls=None):
    return models.ModelReply(
        text="",
        tier="coordinator",
        provider="deepseek",
        model="deepseek-flash",
        input_tokens=10,
        output_tokens=5,
        data=None,
        tool_calls=tool_calls,
    )


def _call(name, args):
    return {"function": {"name": name, "arguments": json.dumps(args)}}


class Env:
    """Temp vault and state, bridge pointed at them, fake model slot."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="si-demo-"))
        (self.root / "tasks").mkdir(parents=True)
        config.VAULT_PATH = self.root
        config.APPROVAL_PATH = self.root / "approval.json"
        config.OUTBOX_PATH = self.root / "outbox.json"
        config.STATE_PATH = self.root / "state.json"
        self.store = StateStore(self.root / "state.json")
        bridge.state_store = self.store
        bridge.claim_store = ClaimStore(self.root / "claims.json")
        coordinator.state_store = self.store
        self._reset_bridge_flags()
        self.model_calls = [0]
        self.script = []
        self._real_complete = models.complete
        self._real_telemetry_path = config.TELEMETRY_PATH
        self._real_cap = config.DEEPSEEK_DAILY_CAP_USD
        models.complete = self._fake_complete

    def _reset_bridge_flags(self):
        for name, value in (
            ("kill_active", False),
            ("resume_required", False),
            ("approval_pending", False),
            ("approval_task_id", ""),
        ):
            setattr(bridge, name, value)

    def _fake_complete(self, *args, **kwargs):
        self.model_calls[0] += 1
        if self.model_calls[0] > len(self.script):
            # A loop that calls the model more times than scripted is
            # doing extra rounds. Fail loudly instead of repeating the
            # last call and hiding it.
            raise AssertionError(
                f"model called round {self.model_calls[0]} with only "
                f"{len(self.script)} scripted round(s)"
            )
        step = self.script[self.model_calls[0] - 1]
        return _reply(tool_calls=[step] if step else None)

    def set_script(self, calls):
        """calls: list of tool-call dicts, one per model round."""
        self.script = calls
        self.model_calls[0] = 0

    def close(self):
        models.complete = self._real_complete
        config.TELEMETRY_PATH = self._real_telemetry_path
        config.DEEPSEEK_DAILY_CAP_USD = self._real_cap


def _run_in_thread(task_id, guard=None):
    """Run one task in a thread. Returns (thread, result box)."""
    box = {}

    def target():
        try:
            box["result"] = run_task(task_id, guard or GuardState())
        except Exception as exc:  # noqa: BLE001 - report through the box
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread, box


def _drive_approval(thread, box, press, timeout=20.0):
    """Poll the bridge until a proposal is pending, press the button
    once, then wait for the coordinator thread to finish. press is
    "green" or "red". Returns the press result dict."""
    deadline = time.monotonic() + timeout
    pressed = None
    while time.monotonic() < deadline:
        state = bridge.poll_approval()
        if state.get("status") == "pending":
            pressed = (
                bridge.on_green_press()
                if press == "green"
                else bridge.on_red_press()
            )
            break
        if not thread.is_alive():
            break
        time.sleep(0.05)
    thread.join(timeout=10)
    if thread.is_alive():
        raise AssertionError("coordinator thread did not finish")
    if "error" in box:
        raise box["error"]
    return pressed


def _ran_count(task_id, tool_name):
    note = read_note(task_id)
    return note.body.count(f"ran {tool_name}")


def _check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
    if not ok:
        raise AssertionError(f"{name}: {detail}")
    return True


def main() -> int:
    env = Env()
    try:
        # 1. Typed task queues.
        res = intake.submit("buy XLK")
        _check("typed task queues", res["status"] == "queued", str(res))
        task_a = res["task_id"]
        note = read_note(task_a)
        _check("task is a signal task", note.agent == "signal" and note.type == "signal", task_a)

        # 2. Green runs the tool once, and only once.
        env.set_script([
            _call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}}),
            _call("update_task_status", {"task_id": task_a, "status": "done"}),
        ])
        thread, box = _run_in_thread(task_a)
        pressed = _drive_approval(thread, box, "green")
        _check("green approves", pressed and pressed.get("status") == "approved", str(pressed))
        _check("tool ran exactly once", _ran_count(task_a, "run_python") == 1,
               f"ran={_ran_count(task_a, 'run_python')}")
        _check("task done", read_note(task_a).status == "done")
        again = bridge.on_green_press()
        _check("second green does nothing", again.get("status") == "ignored",
               str(again))
        _check("still ran once after second green", _ran_count(task_a, "run_python") == 1)

        # 3. Red blocks, tool never runs.
        res = intake.submit("buy XLE")
        _check("second typed task queues", res["status"] == "queued", str(res))
        task_b = res["task_id"]
        env.set_script([
            _call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}}),
        ])
        thread, box = _run_in_thread(task_b)
        pressed = _drive_approval(thread, box, "red")
        _check("red rejects", pressed and pressed.get("status") == "rejected", str(pressed))
        _check("tool never ran on red", _ran_count(task_b, "run_python") == 0)
        _check("task blocked HUMAN_REJECT",
               read_note(task_b).status == "blocked"
               and read_note(task_b).risk_reason == "HUMAN_REJECT")

        # 4. Kill blocks: no model call, intake refused while frozen.
        res = intake.submit("buy XLF")
        _check("third typed task queues", res["status"] == "queued", str(res))
        task_c = res["task_id"]
        bridge.on_kill(True)
        env.set_script([_call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}})])
        result = run_task(task_c, GuardState(kill_active=True))
        _check("kill stops before any model call",
               result.reason_code == "KILL_SWITCH" and env.model_calls[0] == 0,
               f"reason={result.reason_code} calls={env.model_calls[0]}")
        _check("task still queued, not run", read_note(task_c).status == "queued")
        res = intake.submit("buy XLU")
        _check("intake refused while frozen",
               res["status"] == "refused" and res["note"] == "KILL ACTIVE", str(res))

        # 5. Release plus one green resumes, and the queued task runs.
        released = bridge.on_kill(False)
        _check("kill released", "press green" in released.get("status", ""), str(released))
        resumed = bridge.on_green_press()
        _check("one green resumes", resumed.get("status") == "resumed", str(resumed))
        env.set_script([
            _call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}}),
            _call("update_task_status", {"task_id": task_c, "status": "done"}),
        ])
        thread, box = _run_in_thread(task_c)
        pressed = _drive_approval(thread, box, "green")
        _check("resumed task runs on green", pressed and pressed.get("status") == "approved",
               str(pressed))
        _check("resumed task done", read_note(task_c).status == "done")

        # 6. A 120 s expiry never runs the tool. The bridge owns the
        # 120 s clock: drive poll_approval with a fake now past the
        # request's deadline while the coordinator waits on the real
        # clock. (The coordinator's own 125 s safety deadline is a
        # backup, not the clock this step proves.)
        res = intake.submit("buy XLB")
        _check("fourth typed task queues", res["status"] == "queued", str(res))
        task_d = res["task_id"]
        env.set_script([
            _call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}}),
        ])
        thread, box = _run_in_thread(task_d)
        deadline = time.monotonic() + 20
        expired = None
        while time.monotonic() < deadline:
            req = approval.read_request()
            if req:
                expired = bridge.poll_approval(now=req["requested_at"] + 121)
                break
            if not thread.is_alive():
                break
            time.sleep(0.05)
        thread.join(timeout=10)
        if thread.is_alive():
            raise AssertionError("coordinator thread did not finish")
        if "error" in box:
            raise box["error"]
        _check("bridge expires the request",
               expired and expired.get("status") == "expired", str(expired))
        _check("expiry blocks with HUMAN_TIMEOUT",
               box["result"].reason_code == "HUMAN_TIMEOUT",
               f"reason={box['result'].reason_code}")
        _check("tool never ran on expiry", _ran_count(task_d, "run_python") == 0)
        _check("task blocked HUMAN_TIMEOUT",
               read_note(task_d).status == "blocked"
               and read_note(task_d).risk_reason == "HUMAN_TIMEOUT")

        # 7. A reboot with the kill latched stays frozen.
        res = intake.submit("buy XLY")
        _check("fifth typed task queues", res["status"] == "queued", str(res))
        task_e = res["task_id"]
        env.store.update(kill_active=True, resume_required=True)
        env._reset_bridge_flags()  # fresh process: no in-memory kill flags
        fake = FakeGPIO()
        layer = GPIOLayer(fake, store=env.store)
        layer._build_leds()
        layer._bind_buttons()
        fake.devices[KILL_SWITCH].is_pressed = False  # switch still latched open
        layer._restore_freeze()
        _check("reboot replays the latched kill", bridge.kill_active is True)
        pressed = bridge.on_green_press()
        _check("green does nothing while latched",
               pressed.get("status") == "ignored", str(pressed))
        env.set_script([_call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}})])
        result = run_task(task_e, GuardState())
        _check("frozen reboot runs nothing",
               result.reason_code == "KILL_SWITCH" and env.model_calls[0] == 0,
               f"reason={result.reason_code} calls={env.model_calls[0]}")
        res = intake.submit("buy XLU")
        _check("intake refused after reboot freeze",
               res["status"] == "refused" and res["note"] == "KILL ACTIVE", str(res))
        fake.devices[KILL_SWITCH].is_pressed = True  # switch released
        bridge.on_kill(False)
        resumed = bridge.on_green_press()
        _check("release plus one green resumes after reboot",
               resumed.get("status") == "resumed", str(resumed))
        layer.stop()
        env.set_script([
            _call("run_python", {"script": "rules_engine", "args": {"date": "2020-03-16"}}),
            _call("update_task_status", {"task_id": task_e, "status": "done"}),
        ])
        thread, box = _run_in_thread(task_e)
        pressed = _drive_approval(thread, box, "green")
        _check("pre-freeze task runs after resume",
               pressed and pressed.get("status") == "approved", str(pressed))
        _check("pre-freeze task done", read_note(task_e).status == "done")

        # 8. The EN/ZH toggle reaches a typed task. Press the fake
        # toggle switch (not a direct store write): the switch position
        # is the language, open EN, closed ZH.
        fake = FakeGPIO()
        layer = GPIOLayer(fake, store=env.store)
        layer._build_leds()
        # The demo uses the toggle, so enable it: the trimmed booth
        # build leaves it off by default.
        config.LANG_TOGGLE_ENABLED = True
        layer._bind_buttons()
        fake.press(LANG_TOGGLE)
        _check("toggle flips to zh", env.store.read().get("lang") == "zh")
        res = intake.submit("买入 XLK")
        _check("chinese typed task queues", res["status"] == "queued", str(res))
        _check("task carries zh", read_note(res["task_id"]).lang == "zh")
        env.set_script([
            _call("update_task_status", {"task_id": res["task_id"], "status": "done"}),
        ])
        result = run_task(res["task_id"], GuardState())
        _check("chinese task finishes", result.done is True)
        fake.release(LANG_TOGGLE)
        _check("toggle flips back to en", env.store.read().get("lang") == "en")
        layer.stop()

        # 9. Push to talk: hold the PTT button, release, and the spoken
        # command queues a task through the same typed intake. The mic
        # and the transcriber are faked here (a dummy wav file, and a
        # transcribe function that returns "buy XLK"); the real mic and
        # faster-whisper are the Pi bench check.
        class _FakeProc:
            def __init__(self, cmd):
                Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 100)
                self._done = False

            def poll(self):
                return None if not self._done else 0

            def terminate(self):
                self._done = True

            def kill(self):
                self._done = True

            def wait(self, timeout=None):
                return 0

        def fake_popen(cmd):
            return _FakeProc(cmd)

        real_transcribe = stt.transcribe_file
        stt.transcribe_file = lambda path, lang, model=None: "buy XLK"
        try:
            before = {t.id for t in list_tasks()}
            fake = FakeGPIO()
            recorder = stt.Recorder(popen=fake_popen)
            layer = GPIOLayer(fake, store=env.store, recorder=recorder)
            layer._build_leds()
            # The demo uses the PTT button, so enable it: the trimmed
            # booth build leaves it off by default.
            config.PTT_ENABLED = True
            layer._bind_buttons()
            fake.press(PTT_BUTTON)
            _check("ptt press starts recording", recorder.recording is True)
            fake.release(PTT_BUTTON)
            _check("ptt release stops recording", recorder.recording is False)
            _check("heard text saved", env.store.read().get("last_voice_text") == "buy XLK")
            new = [t for t in list_tasks() if t.id not in before]
            _check("spoken task queues", len(new) == 1, f"new={len(new)}")
            _check("spoken task proposes buy XLK", new[0].proposal == "buy XLK")
            env.set_script([
                _call("update_task_status", {"task_id": new[0].id, "status": "done"}),
            ])
            result = run_task(new[0].id, GuardState())
            _check("spoken task finishes", result.done is True)
            layer.stop()
        finally:
            stt.transcribe_file = real_transcribe

        # 10. Cost cap: today's spend already reaches the cap, so the
        # coordinator escalates with COST_CAP_HIT after one model call,
        # no retry. No network: the cap check fires before any slot call.
        # The row is stamped in UTC with a Z suffix, like production
        # record(), and a second row is an 18:00 local evening call
        # stamped 02:00 UTC the next day: both must count toward
        # today's cap, or the cap is blind after 16:00 local.
        import datetime as _dt
        import sqlite3

        from si_console import telemetry

        config.TELEMETRY_PATH = env.root / "telemetry.db"
        config.DEEPSEEK_DAILY_CAP_USD = 0.01
        now_local = _dt.datetime.now().astimezone()
        evening_local = now_local.replace(hour=18, minute=0, second=0, microsecond=0)
        evening_utc = evening_local.astimezone(_dt.timezone.utc)
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        conn = telemetry._connect()
        try:
            for ts in (
                time.strftime(fmt, time.gmtime()),
                evening_utc.strftime(fmt),
            ):
                conn.execute(
                    "INSERT INTO model_calls (ts, kind, pane, tier, slot, provider, model,"
                    " route_reason, input_tokens, output_tokens, latency_ms, cost_usd, ok, error_code)"
                    " VALUES (?, 'chat', 'A', 'coordinator', 'deepseek-flash', 'deepseek',"
                    " 'deepseek-flash', '', 10, 5, 100, 0.05, 1, '')",
                    (ts,),
                )
            conn.commit()
        finally:
            conn.close()
        _check(
            "evening call counts toward today's cap",
            telemetry.daily_cost_usd() >= 0.10,
            f"spend={telemetry.daily_cost_usd()}",
        )
        cap_calls = [0]
        real_complete = env._real_complete

        def counting_complete(*args, **kwargs):
            cap_calls[0] += 1
            return real_complete(*args, **kwargs)

        models.complete = counting_complete
        res = intake.submit("buy XLK")
        task_cap = res["task_id"]
        result = run_task(task_cap, GuardState())
        _check("cost cap blocks with COST_CAP_HIT", result.reason_code == "COST_CAP_HIT")
        _check("cost cap calls the model once", cap_calls[0] == 1, f"calls={cap_calls[0]}")
        _check("cost cap task blocked", read_note(task_cap).status == "blocked")
        models.complete = env._fake_complete
        config.DEEPSEEK_DAILY_CAP_USD = 5.0

        # 11. Vault watcher: a task note written after the watcher
        # starts reaches state.json within one poll, so the LEDs and
        # screens follow the vault without anyone asking.
        watcher = bridge.VaultWatcher(env.root)
        watcher.start()
        try:
            res = intake.submit("buy XLU")
            task_w = res["task_id"]
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if env.store.read().get("current_task_id") == task_w:
                    break
                time.sleep(0.2)
            _check(
                "watcher syncs the new task to state.json",
                env.store.read().get("current_task_id") == task_w,
            )
        finally:
            watcher.stop()

        print(f"\ndemo loop OK: 11 steps, temp dir {env.root}")
        return 0
    finally:
        env.close()


if __name__ == "__main__":
    raise SystemExit(main())
