#!/usr/bin/env python3
"""Print the folder of every vault Obsidian knows, one per line, so setup never asks for a path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
from _lib.worktree_safety import obsidian_vault_paths  # noqa: E402

if __name__ == "__main__":
    out = "".join(f"{p}\n" for p in obsidian_vault_paths())
    sys.stdout.buffer.write(out.encode("utf-8", "surrogateescape"))
