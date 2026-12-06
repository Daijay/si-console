# install_pi.sh idempotency tests. Two kinds of checks, kept honest:
#
# STATIC checks: parse install_pi.sh and assert the idempotency
# guards exist in the script text (unit rendering is deterministic,
# kiosk defaults are created only when missing, no unconditional
# tee overwrites a hand-edited file). These run in this file.
#
# LIVE double-run: test_install_runs_twice_in_sandbox really runs
# install_pi.sh --kiosk twice in a sandbox with stubbed sudo, apt,
# systemctl, git, timedatectl, chromium and python3/venv on PATH,
# and asserts the second run changes nothing it should not. The
# stubs log every call, so the second run is checked against the
# first run's log, not against a guess.
#
# No hardware, no network, no model keys. No real sudo, apt or
# systemctl is ever called.
"""install_pi.sh idempotency tests: static checks plus a live double-run."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

CODE_DIR = Path(__file__).resolve().parent.parent
DEPLOY_DIR = CODE_DIR / "deploy"
INSTALL = DEPLOY_DIR / "install_pi.sh"
SYSTEMD_DIR = CODE_DIR / "systemd"
UNITS = ("bridge", "coordinator", "coordinator-b", "coordinator-c", "kiosk-mini", "kiosk-monitor")


def _require_install():
    if not INSTALL.is_file():
        pytest.fail("install_pi.sh does not exist yet in code/deploy/")
    return INSTALL.read_text(encoding="utf-8")


def _render_unit(unit, user, code_dir):
    template = SYSTEMD_DIR / f"{unit}.service"
    if not template.is_file():
        pytest.skip(f"systemd template {unit}.service does not exist yet")
    proc = subprocess.run(
        [
            "sed",
            "-e", f"s|@USER@|{user}|g",
            "-e", f"s|@CODE_DIR@|{code_dir}|g",
            str(template),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


# --- Static checks -------------------------------------------------------


def test_unit_rendering_twice_is_identical():
    """Rendering a systemd unit twice with the same user and path
    produces identical output, with no template placeholders left."""
    for unit in UNITS:
        first = _render_unit(unit, "pi", "/home/pi/si-console/code")
        second = _render_unit(unit, "pi", "/home/pi/si-console/code")
        assert first == second, f"{unit}.service renders differently on repeat"
        assert "@USER@" not in first and "@CODE_DIR@" not in first, (
            f"{unit}.service still has unrendered placeholders"
        )


def test_kiosk_defaults_created_only_when_missing():
    text = _require_install()
    assert "/etc/default/si-kiosk-" in text, (
        "install_pi.sh never writes /etc/default/si-kiosk-* defaults"
    )
    assert "if [[ ! -f /etc/default/si-kiosk-" in text, (
        "install_pi.sh has no only-when-missing guard around the "
        "kiosk defaults; a re-run would clobber a hand edit"
    )


def test_no_unconditional_tee_overwrites_hand_edited_file():
    """Every tee to /etc/default/si-kiosk-* must sit inside the
    only-when-missing guard, and no plain redirect may write there."""
    text = _require_install()
    lines = text.splitlines()
    assert not any(
        re_match := (">" in line and "/etc/default/si-kiosk-" in line and "tee" not in line)
        for line in lines
    ), "install_pi.sh redirects into /etc/default/si-kiosk-* without tee"
    for i, line in enumerate(lines):
        if "tee" in line and "/etc/default/si-kiosk-" in line:
            guard = "\n".join(lines[max(0, i - 5) : i + 1])
            assert "! -f /etc/default/si-kiosk-" in guard, (
                f"line {i + 1} tees a kiosk default outside the "
                "only-when-missing guard: " + line.strip()
            )


def test_systemd_units_rendered_not_copied_raw():
    """Units are rendered through sed with @USER@/@CODE_DIR@
    substitution, so a second run with the same inputs is a no-op
    change, not a stale copy."""
    text = _require_install()
    assert "sed" in text and "@USER@" in text and "@CODE_DIR@" in text
    assert "systemd/$unit.service" in text or "systemd/${unit}.service" in text


def test_install_review_guards():
    """Review fixes: unknown flags are rejected, the OS release is
    detected and warned about, the Chromium package name differs by
    release (chromium-browser on Bookworm, chromium on Trixie), a
    nearly full card fails early, and Ctrl+C prints a plain
    re-run message instead of dying silently mid-apt."""
    text = _require_install()
    assert "unknown flag" in text
    assert "VERSION_CODENAME" in text
    assert "chromium-browser" in text and "chromium" in text
    assert "less than 500 MB free" in text
    assert "trap" in text and "Interrupted" in text
    assert "apt update failed" in text
    assert "x11-xserver-utils" in text
    assert "pipewire-alsa" in text


# --- Live double-run in a sandbox ----------------------------------------


_STUB_SUDO = """#!/usr/bin/env bash
echo "sudo $*" >> "$SI_STUB_LOG"
if [[ "$1" == "tee" ]]; then
  target="${@: -1}"
  case "$target" in
    /etc/*) dest="$SI_ROOT$target"; mkdir -p "$(dirname "$dest")"; cat > "$dest" ;;
    *) cat > "$target" ;;
  esac
  exit 0
fi
exit 0
"""

_STUB_PYTHON3 = """#!/usr/bin/env bash
echo "python3 $*" >> "$SI_STUB_LOG"
if [[ "$1" == "-m" && "$2" == "venv" ]]; then
  venv_dir="${@: -1}"
  mkdir -p "$venv_dir/bin"
  cp "$0" "$venv_dir/bin/python"
  chmod +x "$venv_dir/bin/python"
  printf '#!/usr/bin/env bash\\nexit 0\\n' > "$venv_dir/bin/pip"
  chmod +x "$venv_dir/bin/pip"
  exit 0
fi
exit 0
"""

_STUB_GIT = """#!/usr/bin/env bash
echo "git $*" >> "$SI_STUB_LOG"
exit 0
"""

_STUB_TIMEDATECTL = """#!/usr/bin/env bash
echo "timedatectl $*" >> "$SI_STUB_LOG"
echo yes
exit 0
"""

_STUB_SIMPLE = """#!/usr/bin/env bash
echo "{name} $*" >> "$SI_STUB_LOG"
exit 0
"""

# install_pi.sh refuses to run as root, and this VM runs as root.
# The id stub reports a normal user; the script only calls id -un.
_STUB_ID = """#!/usr/bin/env bash
echo pi
exit 0
"""


def _write_stub(path, content):
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _hash_tree(root):
    out = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _run_install(sandbox_code, bin_dir, root, log_path):
    """Run install_pi.sh --kiosk inside a private mount namespace
    where the sandbox etc dirs are bind-mounted over /etc/default
    and /etc/systemd. Without this, the script's [[ ! -f
    /etc/default/si-kiosk-* ]] guard reads the real root filesystem
    and the second run would re-tee in the sandbox even though the
    guard works on a real Pi. Skips when unshare is unavailable."""
    if shutil.which("unshare") is None:
        pytest.skip("unshare is not available; cannot sandbox /etc for the live double-run")
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["SI_STUB_LOG"] = str(log_path)
    env["SI_ROOT"] = str(root)
    env["HOME"] = str(root / "home")
    install = str(sandbox_code / "deploy" / "install_pi.sh")
    proc = subprocess.run(
        [
            "unshare", "-rm", "bash", "-c",
            'mount --bind "$SI_ROOT/etc/default" /etc/default '
            '&& mount --bind "$SI_ROOT/etc/systemd" /etc/systemd '
            '&& exec bash "$1" --kiosk',
            "_", install,
        ],
        cwd=sandbox_code,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    return proc


def test_install_runs_twice_in_sandbox(tmp_path):
    """LIVE double-run. Runs install_pi.sh --kiosk twice with stubbed
    sudo/apt/systemctl/git/timedatectl/chromium/python3 on PATH.
    Second run must not recreate the venv, must not re-tee the kiosk
    defaults, and must leave the rendered units byte-identical."""
    if not INSTALL.is_file():
        pytest.fail("install_pi.sh does not exist yet in code/deploy/")
    root = tmp_path / "root"
    (root / "home").mkdir(parents=True)
    (root / "etc" / "default").mkdir(parents=True)
    (root / "etc" / "systemd" / "system").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub(bin_dir / "sudo", _STUB_SUDO)
    _write_stub(bin_dir / "python3", _STUB_PYTHON3)
    _write_stub(bin_dir / "git", _STUB_GIT)
    _write_stub(bin_dir / "timedatectl", _STUB_TIMEDATECTL)
    _write_stub(bin_dir / "chromium", _STUB_SIMPLE.format(name="chromium"))
    _write_stub(bin_dir / "id", _STUB_ID)

    sandbox_code = root / "code"
    deploy = sandbox_code / "deploy"
    deploy.mkdir(parents=True)
    shutil.copy(INSTALL, deploy / "install_pi.sh")
    shutil.copy(DEPLOY_DIR / "kiosk.sh", deploy / "kiosk.sh")
    shutil.copy(DEPLOY_DIR / "sync_env.py", deploy / "sync_env.py")
    (sandbox_code / "si_console").symlink_to(CODE_DIR / "si_console", target_is_directory=True)
    (sandbox_code / "systemd").symlink_to(SYSTEMD_DIR, target_is_directory=True)
    (sandbox_code / "requirements.txt").symlink_to(CODE_DIR / "requirements.txt")
    (sandbox_code / ".env").write_text("SI_GPIO_ENABLED=0\nSI_MODE=booth\n", encoding="utf-8")

    log1 = tmp_path / "run1.log"
    proc1 = _run_install(sandbox_code, bin_dir, root, log1)
    assert proc1.returncode == 0, (
        f"first install run failed: {proc1.stdout}\n{proc1.stderr}"
    )
    units_after_run1 = _hash_tree(root / "etc" / "systemd" / "system")
    defaults_after_run1 = _hash_tree(root / "etc" / "default")
    assert defaults_after_run1, "first run created no /etc/default/si-kiosk-* files"
    assert (sandbox_code / ".venv" / "bin" / "python").is_file(), "first run created no venv"
    log1_text = log1.read_text(encoding="utf-8")
    assert log1_text.count("si-kiosk-") == 2, (
        f"first run should tee exactly 2 kiosk defaults, log says:\n{log1_text}"
    )
    assert "python3 -m venv" in log1_text, "first run should create the venv"

    log2 = tmp_path / "run2.log"
    proc2 = _run_install(sandbox_code, bin_dir, root, log2)
    assert proc2.returncode == 0, (
        f"second install run failed: {proc2.stdout}\n{proc2.stderr}"
    )
    assert _hash_tree(root / "etc" / "systemd" / "system") == units_after_run1, (
        "rendered systemd units changed on the second run"
    )
    assert _hash_tree(root / "etc" / "default") == defaults_after_run1, (
        "kiosk defaults changed on the second run; a hand edit would be lost"
    )
    log2_text = log2.read_text(encoding="utf-8")
    assert "si-kiosk-" not in log2_text, (
        f"second run re-teed a kiosk default:\n{log2_text}"
    )
    assert "python3 -m venv" not in log2_text, (
        "second run recreated the venv instead of reusing it"
    )
