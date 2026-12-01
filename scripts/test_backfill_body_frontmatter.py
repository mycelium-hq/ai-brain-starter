#!/usr/bin/env python3
"""Controls for the body-metric frontmatter the body backfill writes.

The backfill appended a prose "Body track" section only, which Dataview cannot
query, while a journal written live by daily-journal carried the numbers as
frontmatter. Now the backfill writes the same fields, with the names in the
"health-mcp fields" block of skills/daily-journal/SKILL.md. Asserted here:
the fields land in the frontmatter with those names, a missing value is left
out (never a fake zero), a --force re-run replaces its own values instead of
adding lines, and nothing else in the note changes.

Pure function only: nothing reads health data or a real vault.
Run: python3 scripts/test_backfill_body_frontmatter.py
"""
import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "backfill_body", HERE / "backfill-journal-body-context.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
inject = getattr(mod, "_inject_body_frontmatter", None)

FAILS = 0


def check(label: str, ok: bool) -> None:
    global FAILS
    print(("PASS  " if ok else "FAIL  ") + label)
    if not ok:
        FAILS += 1


def frontmatter(text: str) -> str:
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    return m.group(1) if m else ""


NOTE = "---\ntype: journal\nfloor: Hope\n---\n\nThe day.\n\n## Body track (health-mcp)\n- prose\n"
BODY = {"hrv_ms": 42.36, "rhr_bpm": 53.4, "sleep_asleep_min": 412,
        "steps_total": 8123, "workout_count": 1}

if inject is None:
    check("the backfill writes body metrics as frontmatter", False)
    sys.exit(1)

out = inject(NOTE, BODY, {"score": 71}, {"score": 80})
fm = frontmatter(out)
want = {"hrv": "42.4", "rhr": "53", "sleep_h": "6.9", "steps": "8123",
        "workouts": "1", "recovery": "71", "sleep_score": "80"}
got = dict(re.findall(r"(?m)^(\w+): (.*)$", fm))
check("every metric lands under the SKILL.md field name",
      all(got.get(k) == v for k, v in want.items()))
check("existing keys are kept", got.get("type") == "journal" and got.get("floor") == "Hope")
check("the note body is untouched", out.split("\n---", 1)[1] == NOTE.split("\n---", 1)[1])

sparse = inject(NOTE, {"hrv_ms": None, "rhr_bpm": None, "sleep_asleep_min": 0,
                       "steps_total": 0, "workout_count": 0}, None, None)
check("missing values are left out, never written as zero", sparse == NOTE)

again = inject(out, dict(BODY, hrv_ms=50.0), {"score": 60}, {"score": 80})
fm2 = frontmatter(again)
check("a re-run replaces its own values",
      re.findall(r"(?m)^hrv: (.*)$", fm2) == ["50.0"]
      and re.findall(r"(?m)^recovery: (.*)$", fm2) == ["60"])

check("a note without frontmatter is returned unchanged",
      inject("no frontmatter\n", BODY, None, None) == "no frontmatter\n")

listed = "---\ntype: journal\nworkouts:\n  - run\n  - yoga\n---\n\nThe day.\n"
kept = inject(listed, BODY, None, None)
check("a key the person wrote as a list is left whole, and the rest still land",
      "workouts:\n  - run\n  - yoga\n" in kept and "workouts: 1" not in kept
      and re.search(r"(?m)^hrv: 42.4$", frontmatter(kept)) is not None)

typed = "---\nworkouts: [run, yoga]\nsteps: lots\n---\n\nThe day.\n"
kept2 = frontmatter(inject(typed, BODY, None, None))
check("a value the person typed is kept, never overwritten by a count",
      "workouts: [run, yoga]" in kept2 and "steps: lots" in kept2)

empty = "---\n---\n\nThe day.\n\n---\n\nAfter a divider.\n"
filled = inject(empty, BODY, None, None)
check("an empty frontmatter gets the fields, and a divider in the body is untouched",
      filled.startswith("---\nhrv: 42.4\n") and filled.endswith("\n---\n\nAfter a divider.\n"))

print()
sys.exit(1 if FAILS else 0)
