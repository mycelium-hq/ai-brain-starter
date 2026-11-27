#!/usr/bin/env python3
"""Controls for backfill-journal-body-context.py: where it finds health-mcp,
and which notes it treats as daily entries.

1. The script looked for health-mcp only in ~/.claude/health-mcp and one
   maintainer path, never in the copy this repo ships and a normal install runs
   (services/health-mcp). On a machine where ~/.claude/health-mcp holds only
   data, it stopped with "health-mcp install not found".
2. Every dated .md under Journals/ was a candidate, so a weekly or monthly
   insight note got a one-day body track appended as if it were a daily entry.

Pure functions only: nothing reads health data or a real vault.
Run: python3 scripts/test_backfill_journal_body_context.py
"""
import importlib.util
import sys
import tempfile
from datetime import date
from pathlib import Path

SCRIPT = Path(__file__).with_name("backfill-journal-body-context.py")
spec = importlib.util.spec_from_file_location("backfill_body", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILS = 0


def check(label: str, ok: bool) -> None:
    global FAILS
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        FAILS += 1


# ---- 1. the bundled service is found first ----
bundled = SCRIPT.resolve().parent.parent / "services" / "health-mcp"
check("the bundled services/health-mcp is the first candidate",
      getattr(mod, "_BUNDLED_HEALTH_MCP", None) == bundled)
if (bundled / "main.py").exists():
    check("a checkout with the service finds it", mod._find_health_mcp() == bundled)

# ---- 2. only daily entries are candidates ----
with tempfile.TemporaryDirectory() as d:
    vault = Path(d)
    month = vault / "Journals" / "November 2026"
    month.mkdir(parents=True)
    notes = {
        "Daily.md": "---\ntype: journal\ncreationDate: 2026-11-20T21:00\n---\nbody\n",
        "Quoted type.md": "---\ntype: \"journal\"\ncreationDate: 2026-11-21T21:00\n---\nbody\n",
        "No type.md": "---\ncreationDate: 2026-11-22T21:00\n---\nbody\n",
        "Week 47.md": "---\ntype: insight\ncreationDate: 2026-11-23T10:00\n---\nweek\n",
        "November summary.md": "---\ntype: monthly-insight\ncreationDate: 2026-11-30T10:00\n---\nmonth\n",
        "Journal hub.md": "---\ntype: journal-hub\ncreationDate: 2026-11-24T10:00\n---\nhub\n",
        "Outside range.md": "---\ntype: journal\ncreationDate: 2026-10-01T21:00\n---\nold\n",
    }
    for name, text in notes.items():
        (month / name).write_text(text, encoding="utf-8")
    found = {p.name for p in mod._find_journals(vault, date(2026, 11, 1), date(2026, 11, 30))}
    check("daily entries are found (type: journal, quoted, or no type)",
          {"Daily.md", "Quoted type.md", "No type.md"} <= found)
    check("weekly, monthly and hub notes are skipped",
          not ({"Week 47.md", "November summary.md", "Journal hub.md"} & found))
    check("a 'journal-...' type is not mistaken for a daily entry", "Journal hub.md" not in found)
    check("the date range still applies", "Outside range.md" not in found)

print()
sys.exit(1 if FAILS else 0)
