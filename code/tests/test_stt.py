# Speech to text tests. No mic, no model: a fake recorder and a fake
# transcriber stand in for arecord and faster-whisper. The rules that
# matter: a press records, a release transcribes and submits through
# the same typed intake; STT unavailable means VOICE OFF on the
# screen, not a crash; nothing heard means no task.
"""STT tests with a fake mic and a fake transcriber."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from si_console import config, outbox, stt
from si_console.state_store import StateStore
from si_console.vault import list_tasks


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Point the vault at a temp folder."""
    root = tmp_path / "vault"
    (root / "tasks").mkdir(parents=True)
    monkeypatch.setattr(config, "VAULT_PATH", root)
    return root


@pytest.fixture
def store(tmp_path):
    return StateStore(tmp_path / "state.json")


class _FakeSegment:
    def __init__(self, text):
        self.text = text


class _FakeModel:
    """A WhisperModel stand-in. transcribe returns fixed segments."""

    def __init__(self, text="buy XLK"):
        self.text = text
        self.calls = []

    def transcribe(self, path, language=None):
        self.calls.append((str(path), language))
        return ([_FakeSegment(self.text)], {})


class _FakeProcess:
    """A Popen stand-in. Writes dummy audio to the wav path on start,
    so the file exists and is non-empty when stop() reads it."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.terminated = False
        self.killed = False
        # The wav path is the last argument.
        Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 100)

    def poll(self):
        return None if not self.terminated else 0

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        return 0


def _fake_popen_factory(calls):
    def fake_popen(cmd):
        calls.append(list(cmd))
        return _FakeProcess(cmd)

    return fake_popen


def test_transcribe_joins_segments_and_strips():
    model = _FakeModel("  buy XLK ")
    assert stt.transcribe_file("/tmp/nope.wav", "en", model=model) == "buy XLK"
    assert model.calls[0][1] == "en"


def test_transcribe_passes_zh_language():
    model = _FakeModel("买入 XLK")
    assert stt.transcribe_file("/tmp/nope.wav", "zh", model=model) == "买入 XLK"
    assert model.calls[0][1] == "zh"


def test_transcribe_empty_text():
    model = _FakeModel("")
    assert stt.transcribe_file("/tmp/nope.wav", "en", model=model) == ""


def test_transcribe_unknown_provider(monkeypatch):
    monkeypatch.setattr(config, "STT_PROVIDER", "not-a-provider")
    with pytest.raises(stt.STTUnavailable):
        stt.transcribe_file("/tmp/nope.wav", "en", model=_FakeModel())


def test_transcribe_missing_faster_whisper(monkeypatch):
    """faster-whisper not installed: STTUnavailable, not ImportError."""
    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    stt._MODEL_CACHE.clear()
    with pytest.raises(stt.STTUnavailable):
        stt.transcribe_file("/tmp/nope.wav", "en")


def test_record_command_uses_config(monkeypatch):
    monkeypatch.setattr(config, "STT_MIC", "plughw:1,0")
    monkeypatch.setattr(config, "STT_MAX_SECONDS", 10)
    cmd = stt.record_command("/tmp/x.wav")
    assert cmd[0] == "arecord"
    assert cmd[cmd.index("-D") + 1] == "plughw:1,0"
    assert cmd[cmd.index("-d") + 1] == "10"
    assert cmd[-1] == "/tmp/x.wav"


def test_recorder_start_stop_round_trip(tmp_path):
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    path = recorder.start()
    assert path is not None
    assert recorder.recording is True
    assert calls[0][0] == "arecord"
    assert str(path) in calls[0]
    stopped = recorder.stop()
    assert stopped == path
    assert recorder.recording is False
    assert recorder.stop() is None


def test_recorder_start_twice_returns_none():
    recorder = stt.Recorder(popen=_fake_popen_factory([]))
    assert recorder.start() is not None
    assert recorder.start() is None
    recorder.stop()


def test_recorder_missing_arecord():
    def missing(cmd):
        raise FileNotFoundError("arecord")

    recorder = stt.Recorder(popen=missing)
    with pytest.raises(stt.STTUnavailable):
        recorder.start()


def test_recorder_empty_file_is_deleted():
    """A tap with no speech: the file is empty, stop returns None."""

    class _EmptyProcess(_FakeProcess):
        def __init__(self, cmd):
            self.cmd = cmd
            self.terminated = False
            self.killed = False
            Path(cmd[-1]).write_bytes(b"")

    recorder = stt.Recorder(popen=lambda cmd: _EmptyProcess(cmd))
    recorder.start()
    assert recorder.stop() is None


def test_submit_recording_queues_a_task(vault, store, monkeypatch):
    """A fake recording that transcribes to 'buy XLK' queues a task
    through intake, and the heard text is saved to state.json."""
    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()
    result = stt.submit_recording(
        recorder, store, transcribe_fn=lambda path, lang: "buy XLK"
    )
    assert result["status"] == "queued"
    assert result["task_id"]
    tasks = list_tasks()
    assert len(tasks) == 1
    assert tasks[0].proposal == "buy XLK"
    assert store.read()["last_voice_text"] == "buy XLK"


def test_submit_recording_stt_unavailable(vault, store):
    """No backend: the screen gets VOICE OFF, the state says STT
    UNAVAILABLE, and no task is queued."""
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()

    def boom(path, lang):
        raise stt.STTUnavailable("no backend")

    result = stt.submit_recording(recorder, store, transcribe_fn=boom)
    assert result["status"] == "refused"
    assert "TYPE THE COMMAND" in result["note"]
    assert list_tasks() == []
    assert store.read()["last_error"] == "STT UNAVAILABLE"
    events = outbox.drain()
    assert any(e["id"] == "ui_w_novoice" for e in events)


def test_submit_recording_nothing_heard(vault, store):
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()
    result = stt.submit_recording(
        recorder, store, transcribe_fn=lambda path, lang: "  "
    )
    assert result["status"] == "refused"
    assert result["note"] == "NOTHING HEARD"
    assert list_tasks() == []


def test_submit_recording_no_recording(vault, store):
    recorder = stt.Recorder(popen=_fake_popen_factory([]))
    result = stt.submit_recording(recorder, store)
    assert result["status"] == "refused"
    assert result["note"] == "NO RECORDING"


def test_submit_recording_unmatched_text_is_refused(vault, store):
    """Transcribed text that is not a buy or sell command is refused
    by intake, and the refusal note is saved to state.json."""
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()
    result = stt.submit_recording(
        recorder, store, transcribe_fn=lambda path, lang: "what is the weather"
    )
    assert result["status"] == "refused"
    assert result["note"] == "NOT A BUY OR SELL COMMAND"
    assert list_tasks() == []
    assert store.read()["last_error"] == "NOT A BUY OR SELL COMMAND"


def test_ptt_press_and_release_submits(vault, tmp_path, monkeypatch):
    """Through the GPIO layer with FakeGPIO: press starts the
    recorder, release transcribes and queues the task."""
    from si_console import gpio_layer
    from si_console.gpio_map import PTT_BUTTON

    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    layer = gpio_layer.GPIOLayer(backend, store=store, recorder=recorder)
    layer._build_leds()
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    layer._bind_buttons()
    # Fake the transcriber: the real one needs faster-whisper.
    monkeypatch.setattr(
        stt, "transcribe_file", lambda path, lang, model=None: "buy XLK"
    )
    backend.press(PTT_BUTTON)
    assert store.read()["last_ptt_at"]
    assert recorder.recording is True
    backend.release(PTT_BUTTON)
    assert recorder.recording is False
    tasks = list_tasks()
    assert len(tasks) == 1
    assert tasks[0].proposal == "buy XLK"


def test_ptt_press_while_killed_does_nothing(vault, tmp_path, monkeypatch):
    """A frozen console takes no voice proposals: the press does
    not start a recording."""
    from si_console import gpio_layer
    from si_console.gpio_map import PTT_BUTTON

    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    store.update(kill_active=True)
    recorder = stt.Recorder(popen=_fake_popen_factory([]))
    layer = gpio_layer.GPIOLayer(backend, store=store, recorder=recorder)
    layer._build_leds()
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    layer._bind_buttons()
    backend.press(PTT_BUTTON)
    assert recorder.recording is False
    assert "last_ptt_at" not in store.read()


def test_ptt_release_during_start_is_not_dropped(vault, tmp_path, monkeypatch):
    """A release that lands while the recorder is still starting must
    submit the recording, not drop it: gpiozero fires press and
    release on separate threads, and a dropped release leaves arecord
    running to its cap, so the next hold submits stale audio."""
    import threading
    import time

    from si_console import gpio_layer
    from si_console.gpio_map import PTT_BUTTON

    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")

    class _SlowProcess(_FakeProcess):
        def __init__(self, cmd):
            time.sleep(0.3)
            super().__init__(cmd)

    recorder = stt.Recorder(popen=lambda cmd: _SlowProcess(cmd))
    layer = gpio_layer.GPIOLayer(backend, store=store, recorder=recorder)
    layer._build_leds()
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    layer._bind_buttons()
    monkeypatch.setattr(
        stt, "transcribe_file", lambda path, lang, model=None: "buy XLK"
    )

    def press():
        layer._on_ptt()

    def release():
        time.sleep(0.05)
        layer._on_ptt_release()

    t1 = threading.Thread(target=press)
    t2 = threading.Thread(target=release)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert not t1.is_alive() and not t2.is_alive()
    assert recorder.recording is False
    tasks = list_tasks()
    assert len(tasks) == 1
    assert tasks[0].proposal == "buy XLK"


def test_ptt_kill_before_release_does_not_transcribe(vault, tmp_path, monkeypatch):
    """A kill between press and release stops the transcription, not
    just the task: the console must not burn a model load on a frozen
    console."""
    from si_console import gpio_layer
    from si_console.gpio_map import PTT_BUTTON

    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    backend = gpio_layer.FakeGPIO()
    store = StateStore(tmp_path / "state.json")
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    layer = gpio_layer.GPIOLayer(backend, store=store, recorder=recorder)
    layer._build_leds()
    monkeypatch.setattr(config, "PTT_ENABLED", True)
    layer._bind_buttons()
    transcribed = []

    def fake_transcribe(path, lang, model=None):
        transcribed.append(str(path))
        return "buy XLK"

    monkeypatch.setattr(stt, "transcribe_file", fake_transcribe)
    backend.press(PTT_BUTTON)
    assert recorder.recording is True
    store.update(kill_active=True)
    backend.release(PTT_BUTTON)
    assert transcribed == []
    assert list_tasks() == []
    assert recorder.recording is False


def test_transcribe_backend_error_is_stt_unavailable():
    """A backend error (bad model, failed download, corrupt wav) is
    STT unavailable, not a crash: it takes the VOICE OFF path."""

    class _BrokenModel:
        def transcribe(self, path, language=None):
            raise RuntimeError("av: invalid data found when processing input")

    with pytest.raises(stt.STTUnavailable):
        stt.transcribe_file("/tmp/nope.wav", "en", model=_BrokenModel())


def test_submit_recording_backend_error_shows_voice_off(vault, store, monkeypatch):
    """A transcriber that raises a backend error still shows VOICE OFF
    and records last_error, instead of the error escaping with no
    feedback."""
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()

    def boom(path, lang, model=None):
        raise stt.STTUnavailable("Transcription failed: av: invalid data")

    monkeypatch.setattr(stt, "transcribe_file", boom)
    result = stt.submit_recording(recorder, store)
    assert result["status"] == "refused"
    assert "STT UNAVAILABLE" in result["note"]
    assert store.read()["last_error"] == "STT UNAVAILABLE"
    assert list_tasks() == []


def test_submit_recording_outbox_failure_still_sets_last_error(vault, store, monkeypatch):
    """A failing outbox must not swallow VOICE OFF: the state write
    is the feedback, and it happens before the publish."""
    calls = []
    recorder = stt.Recorder(popen=_fake_popen_factory(calls))
    recorder.start()

    def boom(path, lang):
        raise stt.STTUnavailable("no backend")

    def dead_publish(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(outbox, "publish", dead_publish)
    result = stt.submit_recording(recorder, store, transcribe_fn=boom)
    assert result["status"] == "refused"
    assert store.read()["last_error"] == "STT UNAVAILABLE"


def test_recorder_restart_after_natural_exit_deletes_stale_wav(tmp_path):
    """arecord exits on its own (the -d cap, or a dead mic): a second
    start deletes the stale wav instead of leaking one temp file per
    hold."""

    class _ExitedProcess(_FakeProcess):
        def poll(self):
            return 0

    recorder = stt.Recorder(popen=lambda cmd: _ExitedProcess(cmd))
    first = recorder.start()
    assert first is not None
    assert recorder.recording is False
    second = recorder.start()
    assert second is not None
    assert not first.exists()
    assert second.exists()
    recorder.stop()


def test_recorder_stop_survives_a_stubborn_process(tmp_path):
    """A process that will not die (wait raises TimeoutExpired even
    after kill) must not make stop() raise or leak the wav."""
    import subprocess

    class _StubbornProcess(_FakeProcess):
        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("arecord", timeout)

    recorder = stt.Recorder(popen=lambda cmd: _StubbornProcess(cmd))
    path = recorder.start()
    assert path is not None
    stopped = recorder.stop()
    assert stopped == path
    assert recorder.recording is False


def test_first_model_download_refuses_a_full_disk(monkeypatch):
    """H15: the first PTT press downloads the model with no disk
    check. With under 500 MB free in the model cache, transcription
    reports STTUnavailable and never constructs the model."""
    import collections
    import types

    monkeypatch.setattr(config, "STT_PROVIDER", "faster-whisper")
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(stt.shutil, "disk_usage", lambda path: usage(10**9, 10**9, 100 * 1024 * 1024))
    constructed = []
    fake_mod = types.ModuleType("faster_whisper")

    class NeverBuilt:
        def __init__(self, *args, **kwargs):
            constructed.append(1)

    fake_mod.WhisperModel = NeverBuilt
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_mod)
    stt._MODEL_CACHE.clear()
    with pytest.raises(stt.STTUnavailable, match="disk"):
        stt.transcribe_file("/tmp/nope.wav", "en")
    assert constructed == []
