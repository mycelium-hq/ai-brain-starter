"""Exercise the actual hook and recovery tool against disposable Git repositories."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "hooks/surface-orphan-claude-branches.py"
TOOL = ROOT / "scripts/recover-orphan-claude-branches.py"


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "Vault's notes"
        (self.repo / "Meta").mkdir(parents=True)
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.env.pop("ORPHAN_SURFACE_BYPASS", None)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.invalid")
        self.commit("notes", "initial")
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-c", "claude/topic")
        self.commit("notes", "first change")
        self.commit("second file", "second change")
        self.tip = self.git("rev-parse", "HEAD")
        self.git("switch", "main")

    def call(self, *args, cwd=None, check=True):
        return subprocess.run(args, cwd=cwd or self.repo, env=self.env, input="{}",
                              encoding="utf-8", capture_output=True, check=check)

    def git(self, *args):
        return self.call("git", *args).stdout.strip()

    def commit(self, name, contents):
        (self.repo / name).write_text(contents + "\n", encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-qm", "same subject")

    def hook(self):
        return self.call(sys.executable, HOOK).stdout

    def tool(self, *args):
        return self.call(sys.executable, TOOL, "--vault", self.repo, *args, check=False)

    def squash(self):
        self.commit("unrelated", "unrelated edit before squash")
        self.git("merge", "--squash", "claude/topic")
        self.git("commit", "-qm", "landed together")
        return self.git("rev-parse", "HEAD")

    def test_squash_after_divergence_with_subsequent_edits(self):
        landed = self.squash()
        self.commit("notes", "first change\nlater edit")
        self.assertEqual(self.hook(), "")
        result = self.tool("--dry-run")
        self.assertEqual(result.returncode, 0)
        self.assertIn(landed[:10], result.stdout)
        self.assertIn("claude/topic", result.stdout)
        self.assertEqual(self.git("rev-parse", "claude/topic"), self.tip)

    def test_reverted_squash_stays_visible(self):
        landed = self.squash()
        self.git("revert", "--no-edit", landed)
        self.assertIn("claude/topic", json.loads(self.hook())["systemMessage"])
        self.assertNotIn("No replay needed", self.tool("--dry-run").stdout)

    def test_partial_match_and_new_work_remain_visible(self):
        # Distinct ancestry even when all commits have the same timestamp.
        self.commit("unrelated", "unrelated edit before partial integration")
        self.commit("notes", "first change")
        self.assertTrue(self.hook())
        self.assertNotEqual(self.tool("--apply", "claude/topic").returncode, 0)
        self.commit("second file", "second change")
        self.git("switch", "claude/topic")
        self.commit("extra", "unpublished")
        self.git("switch", "main")
        self.assertTrue(self.hook())

    def test_full_squash_does_not_hide_an_extended_branch(self):
        self.git("branch", "claude/extended", self.tip)
        self.squash()
        self.git("switch", "claude/extended")
        self.commit("extra", "unpublished")
        self.git("switch", "main")
        message = json.loads(self.hook())["systemMessage"]
        self.assertIn("claude/extended", message)
        self.assertNotIn("claude/topic", message)

    def test_preview_command_runs_from_any_folder_without_changing_refs(self):
        message = json.loads(self.hook())["systemMessage"]
        command = next(part for part in message.split(chr(96)) if "--dry-run" in part)
        result = self.call(*shlex.split(command), cwd=self.root, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("claude/topic", result.stdout)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)

    def test_default_preview_and_targeted_fast_forward(self):
        self.git("branch", "claude/other", self.tip)
        self.assertEqual(self.tool().returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertNotEqual(self.tool("--apply", "claude/missing").returncode, 0)
        self.assertEqual(self.tool("--apply", "claude/topic").returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.tip)
        self.assertEqual(self.git("rev-parse", "claude/topic"), self.tip)
        self.assertEqual(self.hook(), "")

    def test_dirty_or_attached_branches_are_never_recovered(self):
        (self.repo / "notes").write_text("unsaved", encoding="utf-8")
        self.assertNotEqual(self.tool("--apply", "claude/topic").returncode, 0)
        self.git("restore", "notes")
        checkout = self.root / "active worktree"
        self.git("worktree", "add", str(checkout), "claude/topic")
        self.assertNotEqual(self.tool("--apply", "claude/topic").returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertTrue(self.hook())
        self.assertEqual(self.call(sys.executable, TOOL, "--dry-run", cwd=checkout).returncode, 0)

    def test_failed_read_cannot_pass_as_empty(self):
        shim = self.root / "git"
        shim.write_text('#!/bin/sh\ncase " $* " in *" rev-list "*) exit 42;; esac\n'
                        'exec ' + shlex.quote(shutil.which("git")) + ' "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
        self.env["PATH"] = str(self.root) + os.pathsep + self.env["PATH"]
        self.assertNotEqual(self.tool("--dry-run").returncode, 0)
        self.assertNotEqual(self.tool("--apply", "claude/topic").returncode, 0)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertTrue(json.loads(self.hook())["systemMessage"])


if __name__ == "__main__":
    unittest.main()
