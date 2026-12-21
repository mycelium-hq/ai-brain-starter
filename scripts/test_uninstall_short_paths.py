#!/usr/bin/env python3
"""Uninstall recognises a kit hook written with Windows 8.3 short paths.

The installer writes them when the user name is not ASCII."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "install_hooks", Path(__file__).resolve().parent / "install-hooks-user-level.py"
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


@unittest.skipUnless(os.name == "nt", "8.3 short paths exist only on Windows")
class ShortPaths(unittest.TestCase):
    def test_a_short_path_is_recognised(self):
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
