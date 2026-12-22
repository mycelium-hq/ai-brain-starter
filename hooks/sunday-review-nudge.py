#!/usr/bin/env python3
"""SessionStart hook: nudge /sunday-review on Sundays.

Emits a nudge to stderr (which Claude Code SessionStart hooks treat as
injected context) only when:

  1. Today is Sunday (weekday() == 6)
  2. No `📓 Journals/Reviews/Sunday Review *.md` note was written in the
     last 6 days (the note /sunday-review writes in its last step)

Vault root resolution order:
  1. SUNDAY_NUDGE_VAULT env var (explicit override)
  2. CLAUDE_PROJECT_DIR env var (set by Claude Code in CWD-aware contexts)

If neither is set, the hook silently no-ops (avoids accidental fires
in a project that does not have a vault).

Bypass: SUNDAY_NUDGE_BYPASS=1
Reviews folder override: SUNDAY_NUDGE_REVIEWS_DIR
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent / "scripts"))
try:
    from _meta_resolver import find_journal_dir  # noqa: E402
except ImportError:
    def find_journal_dir(_vault):
        return None

WEEKDAY_SUNDAY = 6
LOOKBACK_DAYS = 6
REVIEW_GLOB = "Sunday Review *.md"


def resolve_reviews_dir() -> Path | None:
    explicit = os.environ.get("SUNDAY_NUDGE_REVIEWS_DIR")
    if explicit:
        return Path(explicit)

    vault_env = os.environ.get("SUNDAY_NUDGE_VAULT") or os.environ.get(
        "CLAUDE_PROJECT_DIR"
    )
    if vault_env:
        journals = find_journal_dir(vault_env)
        return journals / "Reviews" if journals else None

    return None


def reviewed_recently(reviews: Path, cutoff: datetime) -> bool:
    try:
        for note in reviews.glob(REVIEW_GLOB):
            try:
                if datetime.fromtimestamp(note.stat().st_mtime) >= cutoff:
                    return True
            except OSError:
                continue
    except OSError:
        pass
    return False


def main() -> int:
    if os.environ.get("SUNDAY_NUDGE_BYPASS") == "1":
        return 0

    today = datetime.now()
    if today.weekday() != WEEKDAY_SUNDAY:
        return 0

    reviews = resolve_reviews_dir()
    # No journal folder: not a vault (CLAUDE_PROJECT_DIR is set in every
    # project), stay silent. A vault with no Reviews folder yet has never had a
    # review, so it gets the nudge.
    if reviews is None or not reviews.parent.is_dir():
        return 0

    cutoff = today - timedelta(days=LOOKBACK_DAYS)
    if reviews.is_dir() and reviewed_recently(reviews, cutoff):
        return 0

    print(
        "[sunday-nudge] It is Sunday and /sunday-review (or /weekly) has not "
        f"fired in the last {LOOKBACK_DAYS} days. Run /sunday-review to "
        "orchestrate /weekly + /patterns + vault-hygiene + claude-md-drift + "
        "decision-retrospective before drilling into other work.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    # Windows cp1252-console safety (ai-brain-starter#313; hooks/ sweep #314).
    # A hook that print()s non-ASCII raises UnicodeEncodeError on a cp1252
    # console: the gate then fails silently OPEN, or denies the tool call with
    # no legible cause. Idempotent; a no-op on an already-UTF-8 console.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
