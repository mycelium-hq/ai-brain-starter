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


# A hook phase 5 once wrote into the notes folder; only its hash identifies it.
OLD_UPDATER = (
    'cd ~/.claude/skills/ai-brain-starter 2>/dev/null && git fetch origin main --quie'
    't 2>/dev/null && if [ "$(git rev-parse HEAD 2>/dev/null)" != "$(git rev-parse or'
    'igin/main 2>/dev/null)" ]; then echo \'{"hookSpecificOutput":{"hookEventName":"Us'
    'erPromptSubmit","additionalContext":"AI Brain Starter skill has an update availa'
    'ble. Tell the user: There is a newer version of the AI Brain Starter skill. Want'
    ' me to update? If yes, run git pull in ~/.claude/skills/ai-brain-starter and rea'
    'd CHANGELOG.md to tell them what is new."}}\'; else echo \'{"continue":true,"suppr'
    'essOutput":true}\'; fi'
)


def copy_kit(dest: Path) -> None:
    """The tracked files: the kit as a student has it."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True,
                            text=True, encoding="utf-8", check=True)
    for name in filter(None, listed.stdout.split("\0")):
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, dest / name)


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
        copy_kit(self.kit)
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

    def notes_folder_hooks(self) -> tuple[Path, list[str]]:
        """What setup writes into the notes folder, plus two hooks of the person's."""
        (self.vault / "\u2699\ufe0f Meta" / "scripts").mkdir(parents=True)
        kit_wrote = [OLD_UPDATER] + [
            f"bash '{self.vault}/\u2699\ufe0f Meta/scripts/{name}.sh'"
            for name in ("session-end-hook", "write-hook", "graph-context-hook")
        ]
        theirs = [f"bash '{self.vault}/\u2699\ufe0f Meta/scripts/my-own.sh'", "echo my-own-hook"]
        in_vault = self.vault / ".claude" / "settings.local.json"
        self.add(in_vault, *kit_wrote, *theirs)
        return in_vault, theirs

    def record_the_vault(self) -> None:
        (self.home / ".claude" / ".ai-brain-starter-vault").write_text(
            f"{self.vault}\n", encoding="utf-8")

    def test_the_hooks_setup_adds_to_the_notes_folder(self):
        self.install()
        in_vault, theirs = self.notes_folder_hooks()
        self.record_the_vault()

        self.run_installer("--uninstall")

        self.assertEqual(sorted(commands(in_vault)), sorted(theirs))

    def test_a_preview_or_another_settings_file_leaves_the_notes_folder_alone(self):
        self.install()
        in_vault, _ = self.notes_folder_hooks()
        self.record_the_vault()
        before = in_vault.read_bytes()
        other = self.tmp / "other-settings.json"
        other.write_bytes(self.settings.read_bytes())

        self.run_installer("--uninstall", "--dry-run")
        self.assertEqual(in_vault.read_bytes(), before)
        self.settings = other
        self.run_installer("--uninstall")
        self.assertEqual(in_vault.read_bytes(), before)

    def test_a_vault_root_that_moved_does_not_hide_the_notes_folder(self):
        self.install()
        in_vault, theirs = self.notes_folder_hooks()
        self.env["VAULT_ROOT"] = str(self.tmp / "moved-away")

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
