# Kiosk autostart tests. No Pi, no Chromium, no systemd: the unit
# templates are rendered to a temp dir and checked with
# systemd-analyze verify, and kiosk.sh is run against fake chromium
# and curl binaries. The two-screen window positions are NOT verified
# here: they must be confirmed on the real Pi.
"""Kiosk unit and wrapper tests with fake binaries."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

CODE_DIR = Path(__file__).resolve().parent.parent

# kiosk.sh is a bash script run with fake POSIX binaries. These tests
# describe the Pi service, which is Linux only; they are skipped on
# Windows where bash and the fake executable bits are not available.
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="kiosk runs on the Pi (Linux)")


def _render_unit(name: str, tmp_path: Path) -> Path:
    """Render a systemd template with test values."""
    text = (CODE_DIR / "systemd" / name).read_text(encoding="utf-8")
    text = text.replace("@USER@", "testuser").replace("@CODE_DIR@", str(tmp_path / "code"))
    out = tmp_path / name
    out.write_text(text, encoding="utf-8")
    return out


def _make_fake_bin(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def test_kiosk_units_verify(tmp_path):
    """systemd-analyze verify accepts both rendered units. Skipped
    when systemd-analyze is not installed. bridge.service is
    rendered alongside, because the kiosk units Require it."""
    if shutil.which("systemd-analyze") is None:
        pytest.skip("systemd-analyze not installed")
    # The ExecStart paths must exist for verify to accept the units.
    code = tmp_path / "code"
    (code / "deploy").mkdir(parents=True)
    (code / "deploy" / "kiosk.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (code / "deploy" / "kiosk.sh").chmod(0o755)
    (code / ".venv" / "bin").mkdir(parents=True)
    (code / ".venv" / "bin" / "uvicorn").write_text("#!/bin/sh\n", encoding="utf-8")
    (code / ".venv" / "bin" / "uvicorn").chmod(0o755)
    _render_unit("bridge.service", tmp_path)
    for name in ("kiosk-mini.service", "kiosk-monitor.service"):
        unit = _render_unit(name, tmp_path)
        result = subprocess.run(
            ["systemd-analyze", "verify", str(unit)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, f"{name}: {result.stdout} {result.stderr}"


def test_kiosk_units_wait_for_bridge(tmp_path):
    """Both units start after the bridge, so the page exists when
    Chromium opens it."""
    for name in ("kiosk-mini.service", "kiosk-monitor.service"):
        unit = _render_unit(name, tmp_path)
        text = unit.read_text(encoding="utf-8")
        assert "After=bridge.service" in text
        assert "Requires=bridge.service" in text
        assert "WantedBy=graphical.target" in text


def test_kiosk_units_use_the_wrapper(tmp_path):
    """Mini opens the root page (mini.html), monitor opens
    /ui/monitor.html, through the same kiosk.sh wrapper."""
    mini = _render_unit("kiosk-mini.service", tmp_path)
    monitor = _render_unit("kiosk-monitor.service", tmp_path)
    assert "kiosk.sh mini" in mini.read_text(encoding="utf-8")
    assert "kiosk.sh monitor" in monitor.read_text(encoding="utf-8")


def test_kiosk_script_opens_the_right_url(tmp_path):
    """kiosk.sh picks the Chromium binary, waits for the bridge, and
    opens the right URL per screen. Fake chromium and curl stand in."""
    args_file = tmp_path / "chromium-args.txt"
    _make_fake_bin(
        tmp_path,
        "chromium",
        f"#!/bin/sh\necho \"$@\" > {args_file}\n",
    )
    _make_fake_bin(tmp_path, "curl", "#!/bin/sh\nexit 0\n")
    env = dict(os.environ, PATH=str(tmp_path / "bin") + ":" + os.environ["PATH"])
    script = CODE_DIR / "deploy" / "kiosk.sh"
    for screen, want in (
        ("mini", "http://127.0.0.1:8001/"),
        ("monitor", "http://127.0.0.1:8001/ui/monitor.html"),
    ):
        if args_file.exists():
            args_file.unlink()
        result = subprocess.run(
            ["bash", str(script), screen],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
        args = args_file.read_text(encoding="utf-8")
        assert want in args
        assert "--kiosk" in args


def test_kiosk_script_rejects_bad_screen(tmp_path):
    env = dict(os.environ, PATH=str(tmp_path / "bin") + ":" + os.environ["PATH"])
    result = subprocess.run(
        ["bash", str(CODE_DIR / "deploy" / "kiosk.sh"), "bogus"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode != 0


def test_kiosk_script_needs_chromium(tmp_path):
    """No Chromium binary on PATH: the script fails loudly instead
    of opening nothing. bash is found by absolute path, because PATH
    is restricted to the empty bin dir for this test."""
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = dict(os.environ, PATH=str(empty_bin))
    result = subprocess.run(
        [shutil.which("bash"), str(CODE_DIR / "deploy" / "kiosk.sh"), "mini"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode != 0
    assert "Chromium" in result.stderr


def test_shell_scripts_parse():
    """kiosk.sh and install_pi.sh are valid shell."""
    for name in ("deploy/kiosk.sh", "deploy/install_pi.sh"):
        result = subprocess.run(
            ["bash", "-n", str(CODE_DIR / name)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, f"{name}: {result.stderr}"


def test_install_pi_has_kiosk_flag():
    """install_pi.sh accepts --kiosk and installs both units."""
    text = (CODE_DIR / "deploy" / "install_pi.sh").read_text(encoding="utf-8")
    assert "--kiosk" in text
    assert "kiosk-mini" in text
    assert "kiosk-monitor" in text
    assert "/etc/default/si-kiosk" in text


def test_kiosk_script_refuses_a_dead_bridge(tmp_path):
    """The bridge never answers: kiosk.sh exits non-zero and never
    calls Chromium, so Restart=on-failure retries instead of painting
    a connection error on a slow boot."""
    args_file = tmp_path / "chromium-args.txt"
    _make_fake_bin(
        tmp_path,
        "chromium",
        f"#!/bin/sh\necho \"$@\" > {args_file}\n",
    )
    _make_fake_bin(tmp_path, "curl", "#!/bin/sh\nexit 1\n")
    env = dict(
        os.environ,
        PATH=str(tmp_path / "bin") + ":" + os.environ["PATH"],
        SI_KIOSK_URL="http://127.0.0.1:9/",
    )
    result = subprocess.run(
        ["bash", str(CODE_DIR / "deploy" / "kiosk.sh"), "mini"],
        capture_output=True,
        text=True,
        env=env,
        timeout=90,
    )
    assert result.returncode != 0
    assert not args_file.exists()


def test_kiosk_screens_use_separate_profiles(tmp_path):
    """Mini and monitor get distinct --user-data-dir values, so the
    second Chromium launch opens its own window instead of handing
    the URL to the first instance and exiting 0 unsupervised."""
    args_file = tmp_path / "chromium-args.txt"
    _make_fake_bin(
        tmp_path,
        "chromium",
        f"#!/bin/sh\necho \"$@\" >> {args_file}\n",
    )
    _make_fake_bin(tmp_path, "curl", "#!/bin/sh\nexit 0\n")
    env = dict(os.environ, PATH=str(tmp_path / "bin") + ":" + os.environ["PATH"])
    script = CODE_DIR / "deploy" / "kiosk.sh"
    for screen in ("mini", "monitor"):
        result = subprocess.run(
            ["bash", str(script), screen],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr
    args = args_file.read_text(encoding="utf-8")
    assert "--user-data-dir=/tmp/si-kiosk-mini" in args
    assert "--user-data-dir=/tmp/si-kiosk-monitor" in args


def test_kiosk_units_have_separate_env_files(tmp_path):
    """Each unit sources its own env file: one shared file cannot
    hold a per-screen window position."""
    mini = _render_unit("kiosk-mini.service", tmp_path)
    monitor = _render_unit("kiosk-monitor.service", tmp_path)
    assert "EnvironmentFile=-/etc/default/si-kiosk-mini" in mini.read_text(encoding="utf-8")
    assert "EnvironmentFile=-/etc/default/si-kiosk-monitor" in monitor.read_text(encoding="utf-8")
    assert "/etc/default/si-kiosk\n" not in mini.read_text(encoding="utf-8")
    assert "/etc/default/si-kiosk\n" not in monitor.read_text(encoding="utf-8")


def test_monitor_kiosk_position_is_1024(tmp_path):
    """H5: the monitor window starts at x=1024, the width of the 7
    inch 1024x600 mini. The old x=800 overlapped the mini by 224 px.
    The mini unit names the 7 inch panel and sizes its window."""
    mini = _render_unit("kiosk-mini.service", tmp_path)
    monitor = _render_unit("kiosk-monitor.service", tmp_path)
    assert "SI_KIOSK_POSITION=1024,0" in monitor.read_text(encoding="utf-8")
    assert "SI_KIOSK_POSITION=800,0" not in monitor.read_text(encoding="utf-8")
    mini_text = mini.read_text(encoding="utf-8")
    assert "SI_KIOSK_POSITION=0,0" in mini_text
    assert "SI_KIOSK_SIZE=1024,600" in mini_text
    assert "7 inch" in mini_text
    assert "5 inch" not in mini_text


def test_kiosk_script_passes_window_size(tmp_path):
    """H14: kiosk.sh passes --window-size when SI_KIOSK_SIZE is set."""
    args_file = tmp_path / "chromium-args.txt"
    _make_fake_bin(
        tmp_path,
        "chromium",
        f"#!/bin/sh\necho \"$@\" > {args_file}\n",
    )
    _make_fake_bin(tmp_path, "curl", "#!/bin/sh\nexit 0\n")
    env = dict(
        os.environ,
        PATH=str(tmp_path / "bin") + ":" + os.environ["PATH"],
        SI_KIOSK_SIZE="1024,600",
    )
    result = subprocess.run(
        ["bash", str(CODE_DIR / "deploy" / "kiosk.sh"), "mini"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "--window-size=1024,600" in args_file.read_text(encoding="utf-8")


def test_install_pi_gates_enable_on_minimal_smoke():
    """H1: --enable is gated on smoke --minimal, not the full smoke
    check, so a fresh Pi with no provider keys can still start."""
    text = (CODE_DIR / "deploy" / "install_pi.sh").read_text(encoding="utf-8")
    assert "si_console.smoke --minimal" in text
    assert "minimal smoke check failed" in text


def test_install_pi_installs_audio_curl_chromium():
    """H8: the installer installs arecord, curl and Chromium: a Lite
    image ships none of them."""
    text = (CODE_DIR / "deploy" / "install_pi.sh").read_text(encoding="utf-8")
    assert "alsa-utils" in text
    assert "curl" in text
    assert "chromium" in text


def test_install_pi_lgpio_is_fatal_when_gpio_enabled():
    """H9: a missing lgpio with GPIO enabled dies at install time
    instead of restart-looping the bridge on the first pin use."""
    text = (CODE_DIR / "deploy" / "install_pi.sh").read_text(encoding="utf-8")
    assert "SI_GPIO_ENABLED=(1|true|yes)" in text
    assert "lgpio not importable in the venv with SI_GPIO_ENABLED=1" in text


def test_install_pi_renders_coordinator_pane_units():
    """H10: the installer renders the pane B and C units too."""
    text = (CODE_DIR / "deploy" / "install_pi.sh").read_text(encoding="utf-8")
    assert "coordinator-b" in text
    assert "coordinator-c" in text


def test_coordinator_pane_units_verify(tmp_path):
    """H10: the pane B/C templates render and pass systemd-analyze
    verify, each selecting its pane by environment, not by .env."""
    if shutil.which("systemd-analyze") is None:
        pytest.skip("systemd-analyze not installed")
    code = tmp_path / "code"
    (code / ".venv" / "bin").mkdir(parents=True)
    (code / ".venv" / "bin" / "python3").write_text("#!/bin/sh\n", encoding="utf-8")
    (code / ".venv" / "bin" / "python3").chmod(0o755)
    _render_unit("bridge.service", tmp_path)
    for name, pane in (("coordinator-b.service", "B"), ("coordinator-c.service", "C")):
        unit = _render_unit(name, tmp_path)
        assert f"SI_COORDINATOR_PANE={pane}" in unit.read_text(encoding="utf-8")
        result = subprocess.run(
            ["systemd-analyze", "verify", str(unit)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, f"{name}: {result.stdout} {result.stderr}"


def test_bridge_stop_uses_safe_state_script(tmp_path):
    """H6: bridge.service ExecStopPost calls gpio_safe_state.py,
    which keeps the red button LED on when the console was frozen.
    The old one-liner turned every LED off."""
    text = (CODE_DIR / "systemd" / "bridge.service").read_text(encoding="utf-8")
    assert "deploy/gpio_safe_state.py" in text
    assert "ExecStopPost=-" in text
