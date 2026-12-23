#!/usr/bin/env python3
"""Runs the real bootstrap.sh against a throwaway HOME: uninstall removes the
kit's hooks and nothing the person added, and the options that forward to
another script work with no other option.

On a Mac /bin/bash is 3.2, where an empty list under `set -u` is an error; the
macOS CI job runs this file for that reason."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Each of these looks like something of the kit's and is not.
MINE = [
    "echo my-own-hook",
    "python3 ~/mine/lint-vault-frontmatter.py",
    "bash ~/mine/session-end-hook.sh",
    "python3 ~/.claude/hooks/my-guard.py",
    "python3 ~/code/ai-brain-starter/mytool.py",
    "python3 ~/code/ai-brain-starter/scripts/mine.py",
    "bash ~/.claude/hooks/session-end-hook.sh",
    "python3 ~/code/my-ai-brain-starter/hooks/session-start-context.py",
    "python3 ~/.claude/mine/surface-orphan-claude-branches.py",
]

# Kit hooks in forms older releases wired, or wired by hand.
OLD = [
    """echo '{"hookSpecificOutput":{"hookEventName":"Stop","additionalContext":"""
    """"SESSION ENDING. Before you stop: update Meta/Last Session.md."}}'""",
    """echo '{"continue":true,"systemMessage":"BEFORE COMPACTING: You are about """
    """to lose context. Before compaction proceeds, update it."}'""",
    'bash "/Users/x/Vault/\u2699\ufe0f Meta/scripts/graph-context-hook.sh"',
    "bash '/Users/x/Vault/Meta/scripts/write-hook.sh'",
    "python3 ~/code/ai-brain-starter/hooks/detect-closing-signal.py",
    "touch ~/.claude/.ai-brain-starter-last-update",
]


def copy_kit(dest: Path) -> None:
    """The tracked files: the kit as a student has it."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True,
                            text=True, encoding="utf-8", check=True)
    for name in filter(None, listed.stdout.split("\0")):
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / name, dest / name)


def commands(settings: dict) -> list[str]:
    return [
        h.get("command", "")
        for groups in settings.get("hooks", {}).values()
        for g in groups
        for h in g.get("hooks", [])
    ]


@unittest.skipIf(os.name == "nt", "bootstrap.sh is the macOS and Linux installer")
class Bootstrap(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / "home"
        self.kit = self.home / ".claude" / "skills" / "ai-brain-starter"
        copy_kit(self.kit)
        self.settings = self.home / ".claude" / "settings.json"
        self.env = {
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "PATH": os.environ["PATH"],
            "AI_BRAIN_PYTHON": sys.executable,
            # Never schedule the daily job on the machine running the tests.
            "ABS_NO_AUTO_GC": "1",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def bootstrap(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["/bin/bash", str(self.kit / "bootstrap.sh"), *args],
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False, timeout=240,
        )

    def install_hooks(self, *extra: str) -> dict:
        """Install the kit's hooks, then add the person's own beside them."""
        self.settings.write_text(
            json.dumps({"model": "opus"}), encoding="utf-8"
        )
        result = self.bootstrap("--install-hooks-user-level", *extra)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        settings = json.loads(self.settings.read_text(encoding="utf-8"))
        settings["hooks"].setdefault("Stop", []).append(
            {"hooks": [{"type": "command", "command": c} for c in MINE + OLD]}
        )
        settings["hooks"]["Notification"] = []
        self.settings.write_text(json.dumps(settings), encoding="utf-8")
        return settings

    def test_install_hooks_with_no_other_option(self):
        installed = self.install_hooks()
        self.assertGreater(len(commands(installed)), len(MINE + OLD) + 40)

    def test_restore_with_no_other_option(self):
        result = self.bootstrap("--restore")
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertNotIn("unbound variable", out)
        self.assertIn("Nothing to restore", out)

    def test_uninstall_removes_the_kit_hooks_and_keeps_mine(self):
        # A vault path wires the hooks that run from the vault too.
        vault = self.home / "My Vault"
        vault.mkdir()
        self.install_hooks("--vault-path", str(vault))

        result = self.bootstrap("--uninstall", "--force")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        after = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(sorted(commands(after)), sorted(MINE))
        self.assertEqual(after["model"], "opus")
        self.assertEqual(after["hooks"]["Notification"], [])
        self.assertFalse(self.kit.exists())

    def test_uninstall_works_with_an_old_claude_code(self):
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        claude = bin_dir / "claude"
        claude.write_text("#!/bin/sh\necho '2.0.0 (Claude Code)'\n", encoding="utf-8")
        claude.chmod(0o755)
        self.env["PATH"] = f"{bin_dir}{os.pathsep}{self.env['PATH']}"

        result = self.bootstrap("--uninstall", "--force")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.kit.exists())

    def test_uninstall_stops_before_deleting_when_settings_cannot_be_read(self):
        for broken in (b"{ not json", b"\xff\xfe\x00", b"[1, 2]", b'{"hooks": {"Stop": 3}}'):
            with self.subTest(broken=broken):
                self.settings.write_bytes(broken)
                result = self.bootstrap("--uninstall", "--force")
                out = result.stdout + result.stderr
                self.assertEqual(result.returncode, 1, out)
                self.assertIn("Nothing was deleted", out)
                self.assertTrue((self.kit / "bootstrap.sh").is_file())
                self.assertEqual(self.settings.read_bytes(), broken)

    def test_uninstall_dry_run_changes_nothing(self):
        self.install_hooks()
        before = self.settings.read_bytes()
        result = self.bootstrap("--uninstall", "--dry-run", "--force")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertTrue(self.kit.is_dir())

    def test_uninstall_with_nothing_left_to_delete(self):
        copy_kit(self.home / "clone")
        shutil.rmtree(self.kit)
        result = subprocess.run(
            ["/bin/bash", str(self.home / "clone" / "bootstrap.sh"), "--uninstall", "--force"],
            env=self.env, cwd=self.home, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            check=False, timeout=240,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("unbound variable", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
