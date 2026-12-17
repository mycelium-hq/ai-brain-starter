#!/usr/bin/env python3
"""SessionStart: flag claude/* branches whose changes need a closer look (#65).

The shared scanner batches all Git reads. Never merge or prune at startup.
Set ORPHAN_SURFACE_BYPASS=1 to skip the check.
"""

from __future__ import annotations

# utf8-stdout-ok: json.dumps escapes non-ASCII characters before writing.
import json
import os
import subprocess
import sys
from pathlib import Path

from _lib.orphan_branches import inspect_branches, preview_command


def find_vault_root(cwd: Path) -> Path | None:
    """Walk up to find vault root (a directory with .git/ and a Meta-ish folder)."""
    # If we're inside a worktree, reset to main vault first.
    parts = cwd.parts
    if ".claude" in parts:
        idx = parts.index(".claude")
        if idx + 1 < len(parts) and parts[idx + 1] == "worktrees":
            if idx > 0:
                cwd = Path(*parts[:idx])

    p = cwd.resolve()
    for _ in range(8):
        if not p.is_dir():
            break
        # Vault root has .git/ AND a Meta folder (possibly with emoji prefix)
        if (p / ".git").exists():
            for child in p.iterdir():
                if child.is_dir() and child.name.endswith("Meta"):
                    return p
        parent = p.parent
        if parent == p:
            break
        p = parent
    return None


def main() -> int:
    if os.environ.get("ORPHAN_SURFACE_BYPASS"):
        return 0
    vault = find_vault_root(Path.cwd())
    if vault is None:
        return 0
    try:
        scan = inspect_branches(vault)
        pending = [b for b in scan.branches if not b.landed]
        if not pending:
            return 0
        count = len(pending)
        names = ", ".join(b.name for b in pending[:3])
        if count > 3:
            names += f" and {count - 3} more"
        noun = "branch needs" if count == 1 else "branches need"
        msg = f"{count} {noun} review against {scan.base} ({names})."
        if any(b.attached for b in pending):
            msg += " Some work is still checked out."
    except (OSError, subprocess.SubprocessError, ValueError):
        msg = "Could not check local claude/* branches."
    msg += f" Inspect without changing anything: `{preview_command(vault)}`"
    print(json.dumps({"systemMessage": "[orphan-branches] " + msg}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
