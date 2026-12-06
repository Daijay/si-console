# GPIO runtime. The only module that touches real pins. Every policy
# decision stays in bridge.py: this layer reads state.json to light
# LEDs and calls the existing button handlers. It never approves,
# never rejects, never changes a task itself.
#
# gpiozero is imported lazily, so this module imports on a laptop and
# the whole layer can be tested with FakeGPIO. Use RealGPIO on a Pi.
# The pin numbers live only in gpio_map.py.
#
# Kill switch is NC: LOW normal, HIGH frozen. A broken wire reads
# HIGH and freezes the console, which is fail safe. Poll at 100 ms,
# never rely on an edge event alone.
"""GPIO runtime: buttons to bridge handlers, state.json to LEDs."""

from __future__ import annotations

import logging
import threading
import time

from si_console import bridge, config, stt
from si_console.gpio_map import (
    BUTTON_LEDS,
    DEBOUNCE_SECONDS,
    GREEN_BUTTON,
    KILL_DEBOUNCE_SECONDS,
    KILL_POLL_SECONDS,
    KILL_SWITCH,
    LANG_TOGGLE,
    PTT_BUTTON,
    RED_BUTTON,
    STATUS_LEDS,
)
from si_console.state_store import StateStore

log = logging.getLogger(__name__)

# Role to LED, from UI_SPEC 7. The mapping is not derivable from code;
# keep it here as a single explicit table.
ROLE_LED = {
    "coordinator": "COORD",
    "signal": "AGENT 1",
    "risk": "GUARD",
    "execution": "AGENT 2",
}
# Blink period in seconds per task status, see docs/GPIO_PIN_MAP.md.
# None is solid on. Any other status (done, or no task) is off.
BLINK_PERIOD = {"working": None, "queued": 2.0, "blocked": 0.5}


class FakeGPIO:
    """In-memory pins for tests. The same interface as the real
    backend, with no gpiozero and no Pi. Buttons record callbacks;
    LEDs record their last written value."""

    def __init__(self):
        self.leds: dict[int, bool] = {}
        self.buttons: dict[int, object] = {}
        self.devices: dict[int, "_FakeButton"] = {}
        self._kill = None

    def make_led(self, pin: int):
        self.leds[pin] = False
        return _FakeLED(self, pin)

    def make_button(self, pin: int, bounce_time: float = 0.0):
        self.buttons[pin] = {"bounce_time": bounce_time}
        self.devices[pin] = _FakeButton(self, pin)
        return self.devices[pin]

    def press(self, pin: int) -> None:
        """Simulate one contact closing. One call = one edge."""
        button = self.devices[pin]
        button.is_pressed = True
        if button.when_pressed:
            button.when_pressed()

    def release(self, pin: int) -> None:
        """Simulate one contact opening."""
        button = self.devices[pin]
        button.is_pressed = False
        if button.when_released:
            button.when_released()

    def watch_kill(self, button) -> None:
        button.is_pressed = True  # NC switch: closed at rest
        self._kill = button

    def is_frozen(self) -> bool:
        # Fail closed, like RealGPIO: no kill button registered
        # counts as frozen. A fake that reported "not frozen" for a
        # missing kill switch would mask exactly the fault the
        # safety logic must catch.
        if self._kill is None:
            return True
        return bool(not self._kill.is_pressed)

    def set_lang(self, lang: str) -> None:
        pass


class _FakeLED:
    def __init__(self, owner: FakeGPIO, pin: int):
        self.owner = owner
        self.pin = pin

    def on(self) -> None:
        self.owner.leds[self.pin] = True

    def off(self) -> None:
        self.owner.leds[self.pin] = False

    def close(self) -> None:
        pass


class _FakeButton:
    def __init__(self, owner: FakeGPIO, pin: int):
        self.owner = owner
        self.pin = pin
        self.is_pressed = False
        # Plain attributes, assigned the same way as on gpiozero.
        self.when_pressed = None
        self.when_released = None

    def close(self) -> None:
        pass


class RealGPIO:
    """gpiozero backend. Import only on a Pi: gpiozero does not run
    on a laptop and fails at import there."""

    def __init__(self):
        from gpiozero import Button, LED  # noqa: F401 - lazy on purpose

        self._Button = Button
        self._LED = LED
        self._kill = None

    def make_led(self, pin: int):
        return self._LED(pin)

    def make_button(self, pin: int, bounce_time: float = 0.0):
        return self._Button(pin, bounce_time=bounce_time)

    def watch_kill(self, button) -> None:
        self._kill = button

    def is_frozen(self) -> bool:
        """NC kill: normal LOW, frozen HIGH, broken wire HIGH.

        With the internal pull-up, gpiozero reports is_pressed True
        while the pin is LOW, so frozen is "not pressed". No kill
        button registered counts as frozen (fail closed)."""
        if self._kill is None:
            return True
        return not self._kill.is_pressed

    def set_lang(self, lang: str) -> None:
        """Language toggle is read on change; switching the spoken
        and screen language goes through config.LANG at the next
        snapshot. No GPIO write is needed."""
        config.LANG = lang


class GPIOLayer:
    """Owns the pins and the two worker threads.

    Buttons call bridge handlers directly. LEDs are rendered from
    state.json every `render_seconds`. Kill is polled separately at
    100 ms, because a frozen console must win over everything else.
    """

    def __init__(
        self,
        backend,
        handlers=None,
        store: StateStore | None = None,
        render_seconds: float = 0.1,
        recorder: stt.Recorder | None = None,
    ):
        self.gpio = backend
        self.handlers = handlers or {
            "green": bridge.on_green_press,
            "red": bridge.on_red_press,
        }
        self.store = store or StateStore()
        self.render_seconds = render_seconds
        self.recorder = recorder or stt.Recorder()
        # PTT state machine, guarded by a lock (not a boolean): gpiozero
        # fires when_pressed and when_released on separate threads, and
        # two threads can both read a boolean False before either sets
        # it. States: idle, starting (recorder spawning), recording,
        # transcribing. A release that lands while starting sets
        # _ptt_release_pending, so it is never dropped silently.
        self._ptt_lock = threading.Lock()
        self._ptt_state = "idle"
        self._ptt_release_pending = False
        # One lock per counted button (green, red). The old guard was
        # a boolean check-and-set, which two gpiozero callback threads
        # could both read as False before either set it, so one press
        # could run the handler twice. A lock makes the check atomic.
        self._count_locks = {"green": threading.Lock(), "red": threading.Lock()}
        self._leds: dict[str, object] = {}
        self._buttons: dict[str, object] = {}
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()

    def start(self) -> None:
        self._build_leds()
        self._bind_buttons()
        # Record degraded modes in state.json so the screens can show
        # them (bridge.py is not edited for this). Existing entries
        # are kept; new ones are appended once.
        try:
            summary = config.degraded_summary()
            if summary:
                existing = self.store.read().get("degraded") or []
                merged = list(existing)
                for item in summary:
                    if item not in merged:
                        merged.append(item)
                self.store.update(degraded=merged)
        except Exception as exc:  # noqa: BLE001 - degraded record must not stop start
            log.warning("GPIO degraded record failed: %s", exc)
        self._start_thread("gpio-kill", self._kill_loop)
        self._start_thread("gpio-leds", self._render_loop)

    def stop(self) -> None:
        self._stop.set()
        # Stop a recording in progress: a bridge death mid-record must
        # not orphan arecord until its cap, or leak the wav file.
        try:
            self.recorder.stop()
        except Exception as exc:  # noqa: BLE001 - stop must not fail
            log.warning("PTT recorder stop failed: %s", exc)
        for thread in self._threads:
            thread.join(timeout=2)
        for led in self._leds.values():
            led.off()
        for device in [*self._buttons.values(), *self._leds.values()]:
            device.close()

    def _start_thread(self, name: str, target) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _build_leds(self) -> None:
        for name, pin in {**STATUS_LEDS, **BUTTON_LEDS}.items():
            if name in config.DEAD_LEDS:
                log.warning("LED dead, skipping: %s (pin %s)", name, pin)
                continue
            self._leds[name] = self.gpio.make_led(pin)

    def _bind_buttons(self) -> None:
        """Keep a reference to every button: gpiozero closes a device
        that is garbage collected, and its callbacks stop with it."""
        make = self.gpio.make_button
        # Green, red and kill are the only required buttons. PTT and
        # the language toggle are optional hardware: binding a missing
        # pin would fail at start on the trimmed build.
        self._buttons = {
            "green": make(GREEN_BUTTON, DEBOUNCE_SECONDS),
            "red": make(RED_BUTTON, DEBOUNCE_SECONDS),
            "kill": make(KILL_SWITCH, KILL_DEBOUNCE_SECONDS),
        }
        self._buttons["green"].when_pressed = self._on_green
        self._buttons["red"].when_pressed = self._on_red
        self.gpio.watch_kill(self._buttons["kill"])
        if config.NO_MIC:
            # Mic missing: do not bind PTT and do not start the
            # recorder path. Typed commands are the only intake.
            log.warning("PTT disabled: SI_NO_MIC=1")
        elif config.PTT_ENABLED:
            self._buttons["ptt"] = make(PTT_BUTTON, DEBOUNCE_SECONDS)
            self._buttons["ptt"].when_pressed = self._on_ptt
            self._buttons["ptt"].when_released = self._on_ptt_release
        if config.LANG_TOGGLE_ENABLED:
            self._buttons["lang"] = make(LANG_TOGGLE, DEBOUNCE_SECONDS)
            self._buttons["lang"].when_pressed = self._on_lang
            self._buttons["lang"].when_released = self._on_lang
            self._on_lang()  # match the switch position at start

    def _counted(self, name: str, handler) -> None:
        """One press, one call. Debounce is in gpiozero; this guard
        also drops re-entrant calls from a bouncing fake or a second
        thread, which is how a double execution happens. The lock
        makes the check atomic across gpiozero callback threads: a
        boolean check-and-set could let two threads in at once."""
        lock = self._count_locks.setdefault(name, threading.Lock())
        if not lock.acquire(blocking=False):
            return
        try:
            handler()
        except Exception as exc:  # noqa: BLE001 - a press must not kill the service
            log.warning("GPIO %s handler failed: %s", name, exc)
        finally:
            lock.release()

    def _on_green(self) -> None:
        self._counted("green", self.handlers["green"])

    def _on_red(self) -> None:
        self._counted("red", self.handlers["red"])

    def _on_ptt(self) -> None:
        """Hold to talk. Press starts the recording; release stops it
        and submits the transcription as a typed command. While the
        console is frozen, a press does nothing: voice proposes, and
        a frozen console takes no proposals. A missing arecord is
        reported on the screen, not a crash: the visitor types the
        command instead. A press while transcribing is dropped and
        logged: the last hold is still being transcribed, and starting
        a second recording over it would mix the audio."""
        with self._ptt_lock:
            if self._ptt_state == "transcribing":
                log.info("PTT press dropped: still transcribing the last hold")
                return
            if self._ptt_state != "idle":
                return
            self._ptt_state = "starting"
        # Start outside the lock: it writes state.json and spawns arecord.
        started = self._start_recording()
        submit = False
        with self._ptt_lock:
            if not started:
                self._ptt_state = "idle"
                self._ptt_release_pending = False
                return
            if self._ptt_release_pending:
                # The release landed while the recorder was starting.
                # Stop and submit now; a release is never dropped
                # silently, or arecord runs to its cap and the next
                # hold submits stale audio.
                self._ptt_release_pending = False
                self._ptt_state = "transcribing"
                submit = True
            else:
                self._ptt_state = "recording"
        if submit:
            self._submit_recording()

    def _start_recording(self) -> bool:
        """Start the recorder. True when a recording is running, False
        when it refused (frozen) or failed (no arecord). The press edge
        is recorded first: the press happened even if the recording
        below fails, and the edge is what the test and the screens
        watch for."""
        state = self.store.read()
        if state.get("kill_active") or state.get("resume_required"):
            return False
        self.store.update(last_ptt_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        try:
            self.recorder.start()
        except stt.STTUnavailable as exc:
            from si_console import outbox

            log.warning("PTT record failed: %s", exc)
            lang = state.get("lang") or config.LANG
            # The state write is the feedback that must not depend on
            # the outbox write: set last_error first, then publish
            # inside a guard, so a failing outbox cannot swallow it.
            self.store.update(last_error="STT UNAVAILABLE")
            try:
                outbox.publish("message", "ui_w_novoice", lang)
            except Exception as pub_exc:  # noqa: BLE001 - the state already says it
                log.warning("VOICE OFF publish failed: %s", pub_exc)
            return False
        return True

    def _on_ptt_release(self) -> None:
        """Release: stop and submit. If the recorder is still starting,
        remember the release so the press handler submits once the
        recorder exists. If nothing is recording, ignore (an orphan
        release)."""
        with self._ptt_lock:
            if self._ptt_state == "starting":
                self._ptt_release_pending = True
                return
            if self._ptt_state != "recording":
                return
            self._ptt_state = "transcribing"
        self._submit_recording()

    def _submit_recording(self) -> None:
        """Stop the recorder, transcribe, submit. The state returns to
        idle when done, so the next press is accepted."""
        try:
            result = stt.submit_recording(self.recorder, self.store)
            log.info("PTT result: %s", result.get("status"))
        except Exception as exc:  # noqa: BLE001 - a voice failure must not kill the service
            log.warning("PTT submit failed: %s", exc)
        finally:
            with self._ptt_lock:
                self._ptt_state = "idle"

    def _on_lang(self) -> None:
        """The switch position is the language: open EN, closed ZH."""
        new = "zh" if self._buttons["lang"].is_pressed else "en"
        config.LANG = new
        # The backend hook is for a hardware-side effect only (it does
        # nothing on the fake). The language itself is owned here.
        self.gpio.set_lang(new)
        self.store.update(lang=new)

    def _kill_loop(self) -> None:
        """NC switch: HIGH means frozen. Poll, do not edge-trigger."""
        self._restore_freeze()
        # Start from "not frozen" so a switch already latched at boot
        # is reported on the first pass.
        previous = False
        while not self._stop.is_set():
            frozen = self.gpio.is_frozen()
            if frozen != previous:
                try:
                    result = bridge.on_kill(frozen)
                    log.info("GPIO kill switch: %s", result.get("status", result))
                    previous = frozen
                except Exception as exc:  # noqa: BLE001 - retried next poll
                    log.warning("GPIO kill handler failed: %s", exc)
            self._stop.wait(KILL_POLL_SECONDS)

    def _restore_freeze(self) -> None:
        """A restart forgets the bridge's in-memory kill flags while
        state.json still says frozen. Replay the kill so one green
        press can resume; otherwise the console stays stuck."""
        try:
            state = self.store.read()
            if state.get("kill_active") or state.get("resume_required"):
                bridge.on_kill(True)
                if not self.gpio.is_frozen():
                    bridge.on_kill(False)
        except Exception as exc:  # noqa: BLE001 - stays frozen, fail closed
            log.warning("GPIO freeze restore failed: %s", exc)

    def render_leds(self, state: dict | None = None, now: float | None = None) -> None:
        """Light LEDs from state.json. Kill pattern overrides all:
        status LEDs off, and the button LEDs show the frozen state."""
        state = state if state is not None else self.store.read()
        frozen = bool(state.get("kill_active") or state.get("resume_required"))
        wanted: dict[str, bool] = {name: False for name in {**STATUS_LEDS, **BUTTON_LEDS}}
        if not frozen:
            role_led = ROLE_LED.get(state.get("current_agent", ""))
            status = state.get("current_status", "")
            if role_led and status in BLINK_PERIOD:
                period = BLINK_PERIOD[status]
                now = time.monotonic() if now is None else now
                wanted[role_led] = period is None or (now % period) < period / 2
            if state.get("approval_pending"):
                wanted["green button"] = True
        else:
            wanted["red button"] = True
        for name, on in wanted.items():
            led = self._leds.get(name)
            if led is None:
                continue
            if on:
                led.on()
            else:
                led.off()

    def _render_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.render_leds()
            except Exception as exc:  # noqa: BLE001 - render must survive a bad read
                log.warning("GPIO LED render failed: %s", exc)
            self._stop.wait(self.render_seconds)


def start(backend=None) -> GPIOLayer:
    """Start the GPIO runtime. Uses RealGPIO unless a backend is
    given. Called from main() only on a Pi."""
    layer = GPIOLayer(backend or RealGPIO())
    layer.start()
    return layer
