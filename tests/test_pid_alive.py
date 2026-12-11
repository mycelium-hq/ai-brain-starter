#!/usr/bin/env python3
"""Tests for hooks/_lib/pid_alive.py and the no-bare-os.kill(pid, 0) lint.

Run: python3 tests/test_pid_alive.py   (stdlib only, exits non-zero on failure)

Why: on Windows os.kill(pid, 0) TERMINATES the process instead of probing it.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
from _lib.pid_alive import pid_alive  # noqa: E402

# Files allowed to call os.kill(pid, 0): each is POSIX-gated or Windows-branched.
ALLOWED = {
    "hooks/_lib/pid_alive.py",
    "scripts/gh-safe.py",  # gated on os.name == "posix"
    "scripts/relocate-machinery-sidecar.sh",  # branches on os.name == "nt" first
    "scripts/test_hook_runner_single_interpreter.py",  # test returns early on Windows
}
BARE = re.compile(r"os\.kill\(\s*[\w.]+\s*,\s*0\s*\)")


def test_live_process_survives_check():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert pid_alive(p.pid) is True
        time.sleep(0.3)
        assert p.poll() is None, "pid_alive killed a live process"
        assert pid_alive(p.pid) is True
    finally:
        p.kill()
        p.wait()


def test_dead_process_is_not_alive():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert pid_alive(p.pid) is False


def test_bad_pids():
    for bad in (0, -1, None, "12", True):
        assert pid_alive(bad) is False


def _tracked_py_and_sh():
    """The repo's tracked .py/.sh files, as git lists them (no tree walk)."""
    proc = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "--cached", "-z", "--", "*.py", "*.sh"],
        capture_output=True, timeout=30,
    )
    assert proc.returncode == 0, "git ls-files failed: " + proc.stderr.decode("utf-8", "replace")[:200]
    return sorted({os.fsdecode(item) for item in proc.stdout.split(b"\0") if item})


def test_bare_pattern_catches_the_unsafe_call():
    # Positive control: the repo scan below only means something if the pattern can fire.
    assert BARE.search("    os.kill(pid, 0)")
    assert BARE.search("os.kill( self.pid , 0 )")
    assert not BARE.search("os.kill(pid, signal.SIGTERM)")


def test_no_new_bare_os_kill_zero():
    files = _tracked_py_and_sh()
    assert len(files) > 20, f"git ls-files gave {len(files)} files: the scan would prove nothing"
    offenders = []
    for rel in files:
        if rel in ALLOWED or "node_modules" in rel or rel.startswith("tests/test_pid_alive"):
            continue
        try:
            text = (ROOT / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if BARE.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{rel}:{n}")
    assert not offenders, "bare os.kill(pid, 0) kills on Windows; use hooks/_lib/pid_alive.py: " + ", ".join(offenders)


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok", name)
            except AssertionError as e:
                fails += 1
                print("FAIL", name, e)
    sys.exit(1 if fails else 0)
