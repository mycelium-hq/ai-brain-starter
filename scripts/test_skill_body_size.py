#!/usr/bin/env python3
"""Runs scripts/check-skill-body-size.py against this repo and throwaway folders.

One skill body over the limit stops the sync that serves every skill to members.
It has happened twice."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent / "check-skill-body-size.py"
LIMIT = 96 * 1024


def run(body: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        skill = Path(tmp) / "skills" / "demo"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(f"---\nname: demo\n---\n{body}\n".encode("utf-8"))
        return subprocess.run(
            [sys.executable, str(CHECK), tmp], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False
        )


class SkillBodySize(unittest.TestCase):
    def test_every_skill_in_this_repo_fits(self):
        result = subprocess.run(
            [sys.executable, str(CHECK)], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_a_body_at_the_limit_passes(self):
        self.assertEqual(run("a" * (LIMIT - 1)).returncode, 0)

    def test_one_byte_over_fails_and_names_the_skill(self):
        result = run("a" * LIMIT)
        self.assertEqual(result.returncode, 1)
        self.assertIn("skills/demo/SKILL.md", result.stderr)

    def test_bytes_are_counted_not_characters(self):
        self.assertEqual(run("é" * (LIMIT // 2)).returncode, 1)

    def test_vault_only_blocks_do_not_count(self):
        hidden = "<!-- vault-only -->\n" + "v" * LIMIT + "\n<!-- /vault-only -->\n"
        self.assertEqual(run("short\n" + hidden).returncode, 0)

    def test_an_unclosed_vault_only_block_fails(self):
        self.assertEqual(run("<!-- vault-only -->\nnever closed").returncode, 1)

    def test_a_misspelled_marker_fails(self):
        for wrong in ("<!-- vault only -->", "<!--vault-only-->", "<!- vault-only -->"):
            self.assertEqual(run(f"a\n{wrong}\nb").returncode, 1, wrong)


if __name__ == "__main__":
    unittest.main()
