#!/usr/bin/env python3
"""vault_additions.py: the approval gate for a vault's `## Vault additions`.

/journal applies the `## Vault additions` section of the vault's
journal-config.md as extra steps of its own. That lets a file inside the
vault add steps, and scripts, to /journal, so in a shared or team vault it
widens who can make /journal run code. The skill therefore applies a section
only after the user has seen that exact text, and runs an addition's script
only when the file sits inside the vault.

The approved copy is kept outside the vault, in Claude's state folder in the home directory, so someone
who can edit the vault cannot approve a change on the user's behalf.

CLI:
  vault_additions.py status  <journal-config.md>
      JSON {state, section, sha256, diff?}. state is one of:
        none      no section, or only an empty or commented-out one
        approved  the user approved this exact text before
        new       a section the user has not approved yet
        changed   edited since the last approval (diff = what changed)
  vault_additions.py approve <journal-config.md> --sha256 <hash from status>
      Record the section as approved. Refuses (exit 1) when the text changed
      after the user saw it, so an edit in between is never approved unseen.
  vault_additions.py inside  <vault-root> <path>
      Exit 0 when <path> (relative paths are read from the vault root) is an
      existing file inside the vault after symlinks resolve; exit 1 otherwise.

Stdlib only.
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HEADING = "## Vault additions"
DEFAULT_STATE = Path.home() / ".claude" / "state" / "journal-vault-additions.json"

_FENCE = re.compile(r"^\s*(```|~~~)")
_SECTION_END = re.compile(r"^#{1,2} ")
_COMMENT = re.compile(r"<!--.*?-->", re.S)


def extract_section(text: str) -> str:
    """Body of the `## Vault additions` section: outside code fences, up to the
    next level-1 or level-2 heading. '' when there is none or it is empty
    (blank, or only HTML comments), so a commented-out example applies nothing."""
    body: list[str] | None = None
    fence: str | None = None
    for line in text.replace("\r\n", "\n").split("\n"):
        mark = _FENCE.match(line)
        if mark:
            if fence is None:
                fence = mark.group(1)
            elif mark.group(1) == fence:
                fence = None
        elif fence is None:
            if body is None:
                if line.rstrip() == HEADING:
                    body = []
                continue
            if _SECTION_END.match(line):
                break
        if body is not None:
            body.append(line)
    if body is None:
        return ""
    section = "\n".join(body).strip("\n")
    return section if _COMMENT.sub("", section).strip() else ""


def _digest(section: str) -> str:
    return hashlib.sha256(section.encode("utf-8")).hexdigest()


def _key(config: Path) -> str:
    return os.path.realpath(config)


def _load(state_path: Path) -> dict:
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _read_section(config: Path) -> str:
    try:
        return extract_section(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return ""


def status(config: Path, state_path: Path = DEFAULT_STATE) -> dict:
    section = _read_section(config)
    if not section:
        return {"state": "none", "section": "", "sha256": ""}
    digest = _digest(section)
    record = _load(state_path).get(_key(config))
    if not isinstance(record, dict):
        return {"state": "new", "section": section, "sha256": digest}
    if record.get("sha256") == digest:
        return {"state": "approved", "section": section, "sha256": digest}
    before = record.get("text") if isinstance(record.get("text"), str) else ""
    diff = "".join(difflib.unified_diff(
        before.splitlines(keepends=True), (section + "\n").splitlines(keepends=True),
        "approved", "current"))
    return {"state": "changed", "section": section, "sha256": digest, "diff": diff}


def approve(config: Path, shown_sha256: str, state_path: Path = DEFAULT_STATE) -> bool:
    """Record the current section as approved, only if it is the text the user saw."""
    section = _read_section(config)
    if not section or _digest(section) != shown_sha256:
        return False
    data = _load(state_path)
    data[_key(config)] = {
        "sha256": shown_sha256,
        "text": section,
        "approved_at": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(state_path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, state_path)
    return True


def is_inside(vault_root: Path, target: str) -> bool:
    """True when target is an existing file inside vault_root once symlinks resolve."""
    root = os.path.realpath(vault_root)
    path = target if os.path.isabs(target) else os.path.join(root, target)
    real = os.path.realpath(path)
    try:
        return os.path.isfile(real) and os.path.commonpath([root, real]) == root
    except ValueError:  # different drives on Windows
        return False


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE,
                        help="approval record (default: %(default)s)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_status = sub.add_parser("status")
    p_status.add_argument("config", type=Path)
    p_approve = sub.add_parser("approve")
    p_approve.add_argument("config", type=Path)
    p_approve.add_argument("--sha256", required=True)
    p_inside = sub.add_parser("inside")
    p_inside.add_argument("vault_root", type=Path)
    p_inside.add_argument("path")
    args = parser.parse_args(argv)

    if args.cmd == "status":
        print(json.dumps(status(args.config, args.state), indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "approve":
        if approve(args.config, args.sha256, args.state):
            print("approved")
            return 0
        print("not approved: the section changed after it was shown, or there is none. "
              "Run status again and show the user the current text.")
        return 1
    return 0 if is_inside(args.vault_root, args.path) else 1


if __name__ == "__main__":
    sys.exit(main())
