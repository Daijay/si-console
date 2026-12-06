# Speech to text. Push to talk to text, through the same typed intake.
# Hold the PTT button to record, release to transcribe and submit.
# The text goes through intake.submit, the same fixed vocabulary as
# typed commands. Voice proposes only. Voice never executes. Voice
# never approves. When STT is unavailable the screen says VOICE OFF
# and the visitor types the command instead.
#
# Backends are provider neutral. faster-whisper is the only backend
# wired today, by lazy import: it is NOT in requirements.txt, because
# the bench test has not picked an STT model yet (code/README). If it
# is not installed, transcription reports STT unavailable instead of
# crashing. SenseVoice Small is the first model to bench
# (voice_intents.py); it is not wired yet.
"""Speech to text: hold to record, transcribe, submit as a typed command."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from si_console import config
from si_console.state_store import StateStore

log = logging.getLogger(__name__)

# One loaded model per id, so a second press does not reload it.
_MODEL_CACHE: dict[str, object] = {}

# The first PTT press downloads the model (base is about 140 MB) with
# no disk check before this guard: on a full card the download failed
# mid-press and the failure looked like a broken mic. Require 500 MB
# free in the model cache before downloading.
_MODEL_MIN_FREE_BYTES = 500 * 1024 * 1024


def _model_cache_dir() -> Path:
    """Where faster-whisper (via HuggingFace hub) stores models."""
    home = os.environ.get("HF_HOME", "").strip()
    if home:
        return Path(home)
    return Path.home() / ".cache" / "huggingface"


def _check_model_disk_space() -> None:
    """Refuse the first model download when the disk is too full to
    hold it. Raises STTUnavailable, which takes the VOICE OFF path."""
    target = _model_cache_dir()
    while not target.exists():
        parent = target.parent
        if parent == target:
            break
        target = parent
    try:
        free = shutil.disk_usage(target).free
    except OSError:
        return
    if free < _MODEL_MIN_FREE_BYTES:
        raise STTUnavailable(
            f"Not enough disk for the STT model: {free // (1024 * 1024)} MB free, "
            f"need {_MODEL_MIN_FREE_BYTES // (1024 * 1024)} MB in {_model_cache_dir()}"
        )


class STTUnavailable(Exception):
    """No STT backend can transcribe right now. Not a crash: the
    console still takes typed commands."""


def provider() -> str:
    """STT backend name. Only faster-whisper is wired today. Read
    from config.py: every env name in .env.example is read there."""
    return config.STT_PROVIDER or "faster-whisper"


def model_name() -> str:
    """Model id for the backend. The default is faster-whisper's base
    model. It is a starting point, NOT a bench result: no bench test
    has run yet, and the model will be picked after one (code/README).
    Do not present this default as a tested choice."""
    return config.STT_MODEL or "base"


def mic_device() -> str:
    """arecord device. Find the USB mic on the Pi with `arecord -l`
    and set SI_STT_MIC to its card, for example "plughw:1,0".
    "default" is the ALSA default, which is usually the USB mic when
    it is the only capture device."""
    return config.STT_MIC or "default"


def max_seconds() -> int:
    """Longest recording. Caps a stuck press so it cannot fill the disk."""
    return max(1, config.STT_MAX_SECONDS)


def transcribe_file(path: str | Path, lang: str = "en", model=None) -> str:
    """Transcribe one wav file. Returns the text, stripped. Empty
    string when nothing was heard. Raises STTUnavailable when no
    backend can run. `model` is a WhisperModel-like object with a
    transcribe method; tests pass a fake, production loads (and
    caches) the configured model."""
    name = provider()
    if config.NO_MIC:
        raise STTUnavailable("Mic disabled (SI_NO_MIC=1)")
    if name == "faster-whisper":
        return _transcribe_faster_whisper(path, lang, model)
    raise STTUnavailable(
        f"Unknown STT provider: {name!r}. Set SI_STT_PROVIDER to faster-whisper."
    )


def _transcribe_faster_whisper(path: str | Path, lang: str, model=None) -> str:
    if model is None:
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise STTUnavailable(
                "faster-whisper is not installed. Install it after the bench test "
                "picks an STT model, or type the command instead."
            ) from None
        model_id = model_name()
        if model_id not in _MODEL_CACHE:
            # The first press downloads the model: check the disk
            # first, so a full card reports VOICE OFF instead of a
            # failed download that looks like a broken mic.
            _check_model_disk_space()
            # A bad model id, a failed download or OOM is a backend
            # failure, not a crash: it takes the VOICE OFF path, and
            # the original error is chained for the log.
            try:
                _MODEL_CACHE[model_id] = WhisperModel(
                    model_id, device="cpu", compute_type="int8"
                )
            except Exception as exc:  # noqa: BLE001 - any backend failure is STT unavailable
                raise STTUnavailable(f"Could not load STT model {model_id!r}: {exc}") from exc
        model = _MODEL_CACHE[model_id]
    language = lang if lang in ("en", "zh") else None
    try:
        segments, _info = model.transcribe(str(path), language=language)
    except STTUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any backend failure is STT unavailable
        raise STTUnavailable(f"Transcription failed: {exc}") from exc
    return "".join(seg.text for seg in segments).strip()


def record_command(path: str | Path) -> list[str]:
    """The arecord command for one recording. 16 kHz mono 16-bit,
    the format faster-whisper expects. -d caps the length."""
    return [
        "arecord",
        "-D",
        mic_device(),
        "-f",
        "S16_LE",
        "-r",
        "16000",
        "-c",
        "1",
        "-d",
        str(max_seconds()),
        str(path),
    ]


class Recorder:
    """Hold-to-record with arecord. start() launches it, stop() ends
    it and returns the wav path. A max duration caps a stuck press.
    The Popen function and the command builder are injectable, so
    tests can fake the mic. The wav file is a temp file; the caller
    deletes it after transcribing."""

    def __init__(self, popen=None, command=None):
        self._popen = popen or subprocess.Popen
        self._command = command or record_command
        self._proc = None
        self._path: Path | None = None

    @property
    def recording(self) -> bool:
        """True while arecord is running."""
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> Path | None:
        """Start recording. Returns the wav path, or None when a
        recording is already running. Raises STTUnavailable when
        arecord is missing. A previous recording that already exited
        (the -d cap, or a dead mic) leaves a stale wav behind: delete
        it first, or a re-press leaks one temp file per hold."""
        if self.recording:
            return None
        if config.NO_MIC:
            raise STTUnavailable("Mic disabled (SI_NO_MIC=1)")
        if self._path is not None:
            self._path.unlink(missing_ok=True)
            self._path = None
            self._proc = None
        fd, name = tempfile.mkstemp(suffix=".wav", prefix="si-ptt-")
        os.close(fd)
        self._path = Path(name)
        try:
            self._proc = self._popen(self._command(self._path))
        except (FileNotFoundError, OSError):
            self._path.unlink(missing_ok=True)
            self._path = None
            raise STTUnavailable(
                "arecord is not installed. Voice needs ALSA; type the command instead."
            ) from None
        return self._path

    def stop(self) -> Path | None:
        """Stop recording and return the wav path, or None when there
        is no recording or the file is empty. An empty file is deleted:
        a tap with no speech leaves nothing to transcribe. A process
        that will not die does not leave the file behind either."""
        if self._proc is None:
            return None
        proc, path = self._proc, self._path
        self._proc = None
        self._path = None
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception as exc:
                log.warning("recorder kill failed: %s", exc)
        except Exception as exc:
            log.warning("recorder stop failed: %s", exc)
        if path is None or not path.exists() or path.stat().st_size == 0:
            if path is not None:
                path.unlink(missing_ok=True)
            return None
        return path


def submit_recording(
    recorder: Recorder,
    store: StateStore | None = None,
    transcribe_fn=None,
) -> dict:
    """Stop the recorder, transcribe, and submit the text as a typed
    command. Returns the intake result dict. Never raises for a voice
    problem: STT unavailable, empty audio and a refused command all
    return a dict and tell the screen. The transcribed text is saved
    to state.json so the screens show what was heard."""
    from si_console import intake, outbox

    store = store or StateStore()
    lang = store.read().get("lang") or config.LANG
    path = recorder.stop()
    if path is None:
        # No recording: a tap, or arecord never started. Nothing to do.
        return {"status": "refused", "note": "NO RECORDING"}
    # A kill between press and release stops the transcription, not
    # just the task: the console must not burn a model load on a
    # frozen console. The recorder is already stopped, so the mic is
    # free; the wav is deleted below.
    if store.read().get("kill_active") or store.read().get("resume_required"):
        path.unlink(missing_ok=True)
        return {"status": "refused", "note": "KILL ACTIVE"}
    try:
        fn = transcribe_fn or transcribe_file
        text = (fn(path, lang) or "").strip()
    except STTUnavailable:
        # The state write is the feedback that must not depend on the
        # outbox write: set last_error first, then publish inside a
        # guard, so a failing outbox cannot swallow VOICE OFF.
        store.update(last_error="STT UNAVAILABLE")
        try:
            outbox.publish("message", "ui_w_novoice", lang)
        except Exception as exc:  # noqa: BLE001 - the state already says it
            import logging

            logging.getLogger(__name__).warning("VOICE OFF publish failed: %s", exc)
        return {"status": "refused", "note": "STT UNAVAILABLE, TYPE THE COMMAND"}
    finally:
        path.unlink(missing_ok=True)
    if not text:
        return {"status": "refused", "note": "NOTHING HEARD"}
    store.update(last_voice_text=text)
    result = intake.submit(text, store=store)
    if result["status"] != "queued":
        store.update(last_error=result.get("note", ""))
    return result
