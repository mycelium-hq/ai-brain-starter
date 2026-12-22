#!/usr/bin/env python3
"""Install the kit's hooks into a throwaway home, add the student's own, uninstall:
none of the kit's stays and all of the student's do.

On Windows the commands are the Windows form, and a home folder with an accent in
its name gets 8.3 short paths."""

from __future__ import annotations

import ctypes
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "install_hooks", REPO / "scripts" / "install-hooks-user-level.py"
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

# Each of these looks like something of the kit's and is not.
MINE = [
    "echo my-own-hook",
    "python3 ~/mine/lint-vault-frontmatter.py",
    "bash ~/mine/session-end-hook.sh",
    "python3 ~/.claude/hooks/my-guard.py",
    "python3 ~/code/ai-brain-starter/scripts/mine.py",
    "bash ~/.claude/hooks/session-end-hook.sh",
    "python3 ~/code/my-ai-brain-starter/hooks/session-start-context.py",
    "python3 ~/.claude/mine/agent-briefing-check.py",
    'python "C:\\Users\\robin\\mine\\detect-closing-signal.py"',
]


def commands(settings: Path) -> list[str]:
    data = json.loads(settings.read_text(encoding="utf-8"))
    return [
        h.get("command", "")
        for groups in data.get("hooks", {}).values()
        for g in groups
        for h in g.get("hooks", [])
    ]


class RoundTrip(unittest.TestCase):
    def round_trip(self, account: str, windows_form: bool) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / account
            kit = home / ".claude" / "skills" / "ai-brain-starter"
            shutil.copytree(
                REPO, kit, ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__")
            )
            vault = home / "My Vault"
            vault.mkdir()
            settings = home / ".claude" / "settings.json"
            settings.write_text("{}", encoding="utf-8")
            env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
                   # Never schedule the daily job on the machine running the tests.
                   "ABS_NO_AUTO_GC": "1"}
            env.pop("ABS_FORCE_WINDOWS", None)
            if windows_form:
                env["ABS_FORCE_WINDOWS"] = "1"

            def run(*args: str) -> None:
                result = subprocess.run(
                    [sys.executable, str(kit / "scripts" / "install-hooks-user-level.py"),
                     "--settings", str(settings), *args],
                    env=env, cwd=home, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", check=False, timeout=240,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            run("--vault-path", str(vault))
            installed = commands(settings)
            self.assertGreater(len(installed), 40)
            data = json.loads(settings.read_text(encoding="utf-8"))
            data["hooks"].setdefault("Stop", []).append(
                {"hooks": [{"type": "command", "command": c} for c in MINE]}
            )
            settings.write_text(json.dumps(data), encoding="utf-8")

            run("--uninstall")

            self.assertEqual(sorted(commands(settings)), sorted(MINE))

    def test_posix_commands(self):
        if os.name == "nt":
            self.skipTest("Windows writes only its own command form")
        self.round_trip("robin", windows_form=False)

    def test_windows_commands(self):
        self.round_trip("robin", windows_form=True)

    def test_an_account_with_an_accent(self):
        self.round_trip("Joaquín", windows_form=os.name == "nt")

    @unittest.skipUnless(os.name == "nt", "8.3 short paths exist only on Windows")
    def test_a_command_written_wholly_in_short_form(self):
        """Older releases shortened the script's name too."""
        with tempfile.TemporaryDirectory() as tmp:
            hook = (Path(tmp) / ".claude" / "skills" / "ai-brain-starter" / "hooks"
                    / "lint-vault-frontmatter.py")
            hook.parent.mkdir(parents=True)
            hook.write_text("", encoding="utf-8")
            buf = ctypes.create_unicode_buffer(1024)
            ctypes.windll.kernel32.GetShortPathNameW(str(hook), buf, len(buf))
            short = buf.value
            if "ai-brain-starter" in short:
                self.skipTest("this volume does not create 8.3 names")
            self.assertTrue(installer.is_kit_command(
                f'python "{short}"', [], {"lint-vault-frontmatter.py"}
            ), short)


if __name__ == "__main__":
    unittest.main(verbosity=2)
