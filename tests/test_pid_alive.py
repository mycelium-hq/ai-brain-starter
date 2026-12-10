#!/usr/bin/env python3
"""Tests for hooks/_lib/pid_alive.py and the no-bare-os.kill(pid, 0) lint.

Run: python3 tests/test_pid_alive.py   (stdlib only, exits non-zero on failure)

Why: on Windows os.kill(pid, 0) TERMINATES the process instead of probing it.
"""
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


def test_no_new_bare_os_kill_zero():
    offenders = []
    for path in list(ROOT.rglob("*.py")) + list(ROOT.rglob("*.sh")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED or ".git/" in rel or "node_modules" in rel or rel.startswith("tests/test_pid_alive"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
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
