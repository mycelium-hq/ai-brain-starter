"""Shared Meta folder resolver for vault scripts.

Background:
    Vaults can have two folders ending in "Meta":
        - "⚙️ Meta"  human-readable rules + decisions (Decisions/, RESOLVER.md, etc.)
        - "Meta"     closed-loop machine memory (Learnings/, Promotion-Candidates/)
    Naive `for child in sorted(vault_root.iterdir()): if child.name.endswith("Meta")`
    picks plain "Meta" first because "M" sorts before emoji codepoints. Scripts
    that walk Decisions/ then silently return zero rules.

Fix:
    Each caller passes the subfolder it actually reads from. The resolver picks
    whichever Meta variant contains that subfolder. If none has it, the decorated
    folder wins over plain "Meta" (single-Meta vaults still work).

Usage:
    from _meta_resolver import find_meta_dir
    meta = find_meta_dir(vault_root)                            # default: Decisions
    meta = find_meta_dir(vault_root, ("graphify-out",))         # graphify scripts
    meta = find_meta_dir(vault_root, ("Workflows", "Exceptions", "Facts", "Decisions"))

Learnings/ follows the same rule: pass ("Learnings",) and a vault that already
keeps it in plain Meta stays there, while any other vault uses the Meta folder
it has. Never create a second one.
"""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path


def find_meta_dir(
    vault_root: Path,
    prefer_subfolders: tuple[str, ...] = ("Decisions",),
) -> Path | None:
    """Auto-detect the Meta folder, preferring the variant containing
    `prefer_subfolders`.

    Returns the matching Meta path, else the decorated one ("⚙️ Meta") before a
    plain "Meta", or None if none exist.
    """
    if not vault_root.is_dir():
        return None
    candidates = sorted(
        (c for c in vault_root.iterdir()
         if c.is_dir() and c.name.endswith("Meta")),
        key=lambda c: (c.name == "Meta", c.name),
    )
    for c in candidates:
        if any((c / sub).exists() for sub in prefer_subfolders):
            return c
    return candidates[0] if candidates else None


# Setup names the folders in the person's own language (phase 1), with or without an emoji.
JOURNAL_DIR_NAMES = ("Journals", "Journal", "Diarios", "Diario", "Diários", "Diário",
                     "Journaux", "Tagebücher", "Tagebuch")
# The order the scripts have always used: a vault with two of these keeps the one it had.
_JOURNAL_DIRS_FIRST = ("📓 Journals", "Journals", "📔 Journal", "Journal", "📓 Diarios", "Diarios",
                       "📓 Diario", "Diario", "📓 Diário", "Diário")


def find_journal_dir(vault_root: Path | str) -> Path | None:
    """The vault's journal folder, or None. The one lookup every script uses.

    The name as setup writes it ("📓 Journals") wins, then the bare name, and only then
    one with another symbol: "🗄️ Journals" can be an archive. A word before the name is
    another folder: "Travel Journals" never matches.
    """
    try:
        found = {unicodedata.normalize("NFC", c.name): c for c in sorted(Path(vault_root).iterdir())
                 if c.is_dir() and not c.name.startswith(".")}
    except OSError:
        return None
    for spelled in (*_JOURNAL_DIRS_FIRST, *(e + n for n in JOURNAL_DIR_NAMES for e in ("📓 ", "", "📔 "))):
        if spelled in found:
            return found[spelled]
    for name in JOURNAL_DIR_NAMES:
        for spelled, folder in found.items():
            if spelled.endswith(name) and not any(ch.isalnum() for ch in spelled[:-len(name)]):
                return folder
    return None


def _cli(argv: list[str]) -> int:
    """CLI shim so shell scripts share this ONE resolver instead of
    re-implementing the glob (which sorts plain "Meta" before "⚙️ Meta").

        meta=$(python3 _meta_resolver.py "$VAULT" Sessions Decisions) || meta="$VAULT/Meta"

    Prints the resolved Meta dir and exits 0; exits 1 with no output when the
    vault has no Meta-suffixed folder at all (caller applies its own fallback);
    exits 2 on a usage error.
    """
    # The resolved path usually contains the "⚙️ Meta" emoji. On a Windows
    # cp1252 console (or a C-locale pipe) print() raises UnicodeEncodeError, and
    # the caller then sees an empty result and misreads it as "no Meta folder".
    # Force UTF-8 on the CLI streams so the path always round-trips; PowerShell
    # and POSIX shell callers decode UTF-8 on their side.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    if not argv:
        print("usage: _meta_resolver.py VAULT_ROOT [SUBFOLDER ...]", file=sys.stderr)
        return 2
    prefer = tuple(argv[1:]) or ("Decisions",)
    resolved = find_meta_dir(Path(argv[0]), prefer)
    if resolved is None:
        return 1
    print(resolved)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli(sys.argv[1:]))
