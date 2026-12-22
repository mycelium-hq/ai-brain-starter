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
    "python3 ~/.claude/mine/surface-orphan-claude-branches.py",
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
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def install(self, account: str = "robin", windows_form: bool = os.name == "nt"):
        home = self.tmp / account
        self.kit = home / ".claude" / "skills" / "ai-brain-starter"
        shutil.copytree(
            REPO, self.kit, ignore=shutil.ignore_patterns(".git", "node_modules", "__pycache__")
        )
        self.home, self.vault = home, home / "My Vault"
        self.vault.mkdir()
        self.settings = home / ".claude" / "settings.json"
        self.settings.write_text("{}", encoding="utf-8")
        self.env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home),
                    # Never schedule the daily job on the machine running the tests.
                    "ABS_NO_AUTO_GC": "1"}
        self.env.pop("ABS_FORCE_WINDOWS", None)
        self.env.pop("VAULT_ROOT", None)
        if windows_form:
            self.env["ABS_FORCE_WINDOWS"] = "1"
        self.run_installer("--vault-path", str(self.vault))
        self.assertGreater(len(commands(self.settings)), 40)

    def run_installer(self, *args: str) -> None:
        result = subprocess.run(
            [sys.executable, str(self.kit / "scripts" / "install-hooks-user-level.py"),
             "--settings", str(self.settings), *args],
            env=self.env, cwd=self.home, capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=240,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def add(self, settings: Path, *added: str) -> None:
        data = json.loads(settings.read_text(encoding="utf-8")) if settings.exists() else {}
        data.setdefault("hooks", {}).setdefault("Stop", []).append(
            {"hooks": [{"type": "command", "command": c} for c in added]}
        )
        settings.parent.mkdir(exist_ok=True)
        settings.write_text(json.dumps(data), encoding="utf-8")

    def round_trip(self, *args, **kwargs) -> None:
        self.install(*args, **kwargs)
        self.add(self.settings, *MINE)
        self.run_installer("--uninstall")
        self.assertEqual(sorted(commands(self.settings)), sorted(MINE))

    def test_posix_commands(self):
        if os.name == "nt":
            self.skipTest("Windows writes only its own command form")
        self.round_trip(windows_form=False)

    def test_windows_commands(self):
        self.round_trip(windows_form=True)

    def test_an_account_with_an_accent(self):
        self.round_trip("Joaquín")

    def test_the_hooks_setup_adds_to_the_notes_folder(self):
        self.install()
        # What phases/phase-05-context-layer.md has setup write.
        phase_five = [
            f"bash '{self.vault}/\u2699\ufe0f Meta/scripts/{name}.sh'"
            for name in ("session-end-hook", "write-hook", "graph-context-hook")
        ]
        theirs = [f"bash '{self.vault}/\u2699\ufe0f Meta/scripts/my-own.sh'", "echo my-own-hook"]
        in_vault = self.vault / ".claude" / "settings.local.json"
        self.add(in_vault, *phase_five, *theirs)

        self.run_installer("--uninstall")

        self.assertEqual(sorted(commands(in_vault)), sorted(theirs))

    @unittest.skipUnless(os.name == "nt", "8.3 short paths exist only on Windows")
    def test_commands_an_older_release_wrote_wholly_in_short_form(self):
        self.install("Joaquín")

        def short(path: Path) -> str:
            buf = ctypes.create_unicode_buffer(1024)
            ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
            return buf.value

        hook = short(self.kit / "hooks" / "detect-closing-signal.py")
        runner = short(self.kit / "scripts" / "hook_runner.py")
        if "ai-brain-starter" in hook:
            self.skipTest("this volume does not create 8.3 names")
        self.add(self.settings, f'python "{hook}"', f'python "{runner}" "{hook}"')

        self.run_installer("--uninstall")

        self.assertEqual(commands(self.settings), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
