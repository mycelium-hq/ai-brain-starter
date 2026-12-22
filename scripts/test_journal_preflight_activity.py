#!/usr/bin/env python3
"""The journal preflight says today's activity was read only when `git log` worked."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent


class TodaysActivity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.tmp = Path(tmp).resolve()
        self.vault = self.tmp / "vault"
        meta = self.vault / "Meta"
        (meta / "scripts").mkdir(parents=True)
        for name in ("journal-preflight.py", "_meta_resolver.py"):
            shutil.copy2(SCRIPTS / name, meta / "scripts" / name)
        (meta / "journal-config.md").write_bytes(
            b"---\ndata_sources:\n  todays_activity: on\n  rescuetime: off\n  session_captures: off\n---\n")
        # The ceiling keeps git from finding a repository above the temp folder.
        # No inherited GIT_DIR and the like (git sets it inside its own hooks):
        # it would send this test's commit into a real repository.
        clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env = {**clean, "HOME": str(self.tmp), "USERPROFILE": str(self.tmp),
                    "GIT_CEILING_DIRECTORIES": str(self.tmp), "PYTHONUTF8": "1"}

    def marker(self) -> dict:
        done = subprocess.run([sys.executable, str(self.vault / "Meta/scripts/journal-preflight.py"), "--json"],
                              env=self.env, cwd=self.tmp, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return json.loads(done.stdout)

    def test_a_folder_with_no_history_is_reported_failed_not_read(self):
        marker = self.marker()
        self.assertIn("todays_activity", marker["sources_failed"])
        self.assertNotIn("todays_activity", marker["sources_pulled"])

    def test_a_folder_with_a_commit_is_reported_read(self):
        for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "a note"]):
            subprocess.run(["git", "-C", str(self.vault), "-c", "user.email=t@example.invalid",
                            "-c", "user.name=t", "-c", "commit.gpgsign=false",
                            "-c", "core.hooksPath=none", *args], env=self.env, check=True,
                           capture_output=True)
        marker = self.marker()
        self.assertIn("todays_activity", marker["sources_pulled"])
        self.assertNotIn("todays_activity", marker["sources_failed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
