#!/usr/bin/env python3
"""Inspect local claude/* branches. The default is always read-only.

A squash creates a different Git commit even if it includes every change.
A historical match does not guarantee those files have stayed unchanged.
Review the diff and confirm nobody is working on the branch before using
--apply BRANCH. This tool never switches, deletes or pushes branches.
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
from _lib.orphan_branches import Scan, git, inspect_branches


def preview(vault: Path, scan: Scan) -> None:
    print(f"Read-only review against {scan.base} ({scan.head[:12].decode()}) in {vault}")
    if not scan.branches:
        print(f"All local claude/* branch tips are reachable from {scan.base}.")
    for branch in scan.branches:
        label = f"{branch.name} ({branch.tip[:12].decode()})"
        if branch.attached:
            label += " [checked out]"
        if branch.landed:
            print(f"{label}  Exact changes found in {scan.base} commit "
                  f"{branch.landed[:12].decode()}. No replay needed.")
            continue
        if branch.attached:
            reason = "Check with the person working on this branch."
        elif branch.fork == scan.head:
            reason = "Fast-forward possible after review."
        elif branch.fork:
            reason = "History diverged. Check for changes already included."
        else:
            reason = "Could not establish a linear history. Review manually."
        print(f"{label}  {reason}")
        revision = f"{scan.head.decode()}...{branch.tip.decode()}"
        print("  " + shlex.join(["git", "-C", str(vault), "diff", "--stat", revision, "--"]))


def apply(vault: Path, scan: Scan, name: str) -> None:
    branch = next((b for b in scan.branches if b.name == name), None)
    if not branch or branch.attached or branch.landed or branch.fork != scan.head:
        raise ValueError("Choose one unchecked-out claude/* branch that can fast-forward the base.")
    if git(vault, "status", "--porcelain", "--untracked-files=normal"):
        raise ValueError("Review pending changes in the base checkout first.")
    tip = branch.tip.decode("ascii")
    if (git(vault, "symbolic-ref", "HEAD").strip() != f"refs/heads/{scan.base}".encode()
            or git(vault, "rev-parse", "HEAD").strip() != scan.head
            or git(vault, "rev-parse", "refs/heads/" + name).strip() != branch.tip):
        raise ValueError(f"Run a fresh preview from the clean {scan.base} checkout.")
    git(vault, "merge", "--ff-only", "--no-edit", "--no-autostash", "--no-overwrite-ignore",
        tip, timeout=None)
    if git(vault, "rev-parse", "refs/heads/" + scan.base).strip() != branch.tip:
        raise ValueError("Could not confirm the final base revision. Check Git status.")
    print(f"Fast-forwarded {scan.base} to {name} ({tip[:12]}).")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default).")
    mode.add_argument("--apply", metavar="BRANCH", help="Fast-forward one reviewed branch.")
    parser.add_argument("--vault", type=Path, help="Checkout to inspect (default: current repo).")
    args = parser.parse_args()
    try:
        vault = args.vault.expanduser().resolve() if args.vault else Path(os.fsdecode(
            git(Path.cwd(), "rev-parse", "--show-toplevel").rstrip(b"\n")))
        if not (vault / ".git").exists():
            raise ValueError("Select a Git checkout root with --vault.")
        scan = inspect_branches(vault)
        if args.apply is not None:
            apply(vault, scan, args.apply)
        else:
            preview(vault, scan)
    except subprocess.CalledProcessError as exc:
        print(f"Git failed ({exc.returncode}): {os.fsdecode(exc.stderr).strip()}", file=sys.stderr)
        return 1
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"Could not complete the branch check: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
