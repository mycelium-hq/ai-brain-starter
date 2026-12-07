#!/usr/bin/env python3
"""Focused regression test for the independent size-ceiling report."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).with_name("drift-detection.py")


def _run(*args: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=True,
    )


def test_ceiling_report_includes_active_claude_file_not_archive(tmp_path):
    vault = tmp_path / "vault"
    meta = vault / "Meta"
    archived = vault / "04 Archive" / "CLAUDE.md"
    active = vault / "CLAUDE.md"
    meta.mkdir(parents=True)
    archived.parent.mkdir()
    oversized = "instruction token " * 20_000
    active.write_text(oversized, encoding="utf-8")
    archived.write_text(oversized, encoding="utf-8")

    _run("git", "init", "-q", cwd=vault)
    _run("git", "add", "CLAUDE.md", "04 Archive/CLAUDE.md", cwd=vault)
    _run(
        "git",
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        "fixture",
        cwd=vault,
    )

    env = os.environ.copy()
    env["VAULT_ROOT"] = str(vault)
    env["VAULT_ROOT_FORCE"] = "1"
    _run(sys.executable, str(SCRIPT), cwd=vault, env=env)

    report = (meta / "Drift Audit.md").read_text(encoding="utf-8")
    ceiling = report.split("## Size-ceiling candidates", maxsplit=1)[1]
    assert "`CLAUDE.md`" in ceiling
    assert "`04 Archive/CLAUDE.md`" not in ceiling


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        test_ceiling_report_includes_active_claude_file_not_archive(Path(tmp))
    print("ok   test_ceiling_report_includes_active_claude_file_not_archive")
