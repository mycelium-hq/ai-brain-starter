#!/usr/bin/env python3
# exit-contract: ENFORCING
"""Fail when a skill's body is too big to be served.

The skills in this repo are also served to members through a sync that refuses
any body over MAX_BODY_BYTES, and one oversized skill stops the sync for every
skill. This measures a body the way that sync does: without the frontmatter and
without the `<!-- vault-only -->` blocks, in UTF-8 bytes.

To get back under the limit, move long steps into the skill's `references/`
files and keep a pointer in SKILL.md that says when to read them.

    python3 scripts/check-skill-body-size.py [repo-root]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

MAX_BODY_BYTES = 96 * 1024
_OPEN = "<!-- vault-only -->"
_CLOSE = "<!-- /vault-only -->"
# Anything that looks like a marker. The sync refuses one typed wrong.
_MARKERISH = re.compile(r"<!-{0,2}\s*/?\s*vault[ _-]?only\s*-{0,2}>?", re.I)


def _without_frontmatter(text: str) -> str:
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "\n".join(lines[i + 1 :])
    return text


def _without_vault_only(text: str) -> str:
    """Drop each vault-only block. A block whose markers each sit on a line of
    their own takes those lines with it."""
    for found in _MARKERISH.finditer(text):
        if not text.startswith((_OPEN, _CLOSE), found.start()):
            raise ValueError(f"misspelled vault-only marker: {found.group(0)!r}")
    out: list[str] = []
    pos = 0
    while True:
        start = text.find(_OPEN, pos)
        stray = text.find(_CLOSE, pos)
        if start == -1:
            if stray != -1:
                raise ValueError(f"{_CLOSE} with no opening marker")
            out.append(text[pos:])
            return "".join(out)
        end = text.find(_CLOSE, start + len(_OPEN))
        nested = text.find(_OPEN, start + len(_OPEN))
        if -1 < stray < start or end == -1 or -1 < nested < end:
            raise ValueError("a vault-only marker has no partner")
        end += len(_CLOSE)
        line_start = text.rfind("\n", 0, start) + 1
        line_end = text.find("\n", end)
        line_end = len(text) if line_end == -1 else line_end
        if not text[line_start:start].strip() and not text[end:line_end].strip():
            start, end = line_start, min(line_end + 1, len(text))
        out.append(text[pos:start])
        pos = end


def body_bytes(skill_md: Path) -> int:
    body = _without_vault_only(_without_frontmatter(skill_md.read_text(encoding="utf-8")))
    return len((body.strip("\n") + "\n").encode("utf-8"))


def main(argv: list[str]) -> int:
    root = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    skills = sorted((root / "skills").glob("*/SKILL.md"))
    if not skills:
        print(f"no skills/*/SKILL.md under {root}", file=sys.stderr)
        return 1
    failed = False
    largest = (0, "")
    for skill_md in skills:
        slug = skill_md.parent.name
        try:
            size = body_bytes(skill_md)
        except ValueError as exc:
            print(f"FAIL skills/{slug}/SKILL.md: {exc}", file=sys.stderr)
            failed = True
            continue
        largest = max(largest, (size, slug))
        if size > MAX_BODY_BYTES:
            print(
                f"FAIL skills/{slug}/SKILL.md: body is {size} bytes, the limit is "
                f"{MAX_BODY_BYTES}. Move long steps into its references/ files.",
                file=sys.stderr,
            )
            failed = True
    if failed:
        return 1
    print(
        f"{len(skills)} skill bodies fit; largest is {largest[1]} at "
        f"{largest[0]} of {MAX_BODY_BYTES} bytes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
