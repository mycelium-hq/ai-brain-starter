#!/usr/bin/env python3
"""
UserPromptSubmit hook: when consulting/pricing/packaging keywords appear in
the user's prompt, inject the "best of the best" lockout rule as
additionalContext BEFORE the assistant responds.

Use case: founders/operators who don't want capacity-gated decision trees
("Option A vs B based on Q3 capacity", "depending on your bandwidth")
when they ask about pricing, scoping, or packaging their work. The pattern
is: they want a pick + execute synthesis, not a menu they have to choose
from.

Pattern: vault-context.py. UserPromptSubmit → check prompt → optionally
inject additionalContext → exit 0 always (never block).

Bypass: prompt contains "BOB_BYPASS=1" or "ignore best-of-best".

Register in ~/.claude/settings.json under hooks.UserPromptSubmit:
    {
      "type": "command",
      "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/inject-best-of-best-on-consulting.py"
    }
"""
import json
import os
import re
import sys

# utf8-stdout-ok: the one console write is print(json.dumps(out)) with the default
# ensure_ascii=True, so the rule's non-ASCII reaches the stream escaped (tickets#8403).

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
try:
    from _lib.session_echo import should_emit  # noqa: E402
except Exception:  # fail-open: without it every matching prompt gets the rule, as before
    def should_emit(key, payload, session_id):  # type: ignore
        return True

KEYWORDS = [
    r"\bconsulting\b",
    r"\bpricing\b",
    r"\bprice\b",
    r"\bpackage\b",
    r"\bpackaging\b",
    r"\btier\b",
    r"\btiering\b",
    r"\boffer\b",
    r"\boffering\b",
    r"\bsprint\b",
    r"\bscope\b",
    r"\bscoping\b",
    r"\bdeliverable\b",
    r"\bfee\b",
    r"\brate\b",
    r"\bretainer\b",
    r"\bproposal\b",
]

BYPASS_TOKENS = ["BOB_BYPASS=1", "ignore best-of-best"]

LOCKOUT_BLOCK = """[best-of-best lockout — auto-injected]
Consulting/pricing/packaging context detected. The "best of the best"
rule is in force:

- Cost, build time, calendar time, effort, install complexity are
  EXPLICITLY OUT OF FRAME. Never named, not even as caveat.
- Banned closes: "Option A vs B", "two paths", "either works",
  "want me to do X or Y?", "based on your Q3 capacity",
  "depending on sequencing", any capacity-gated decision tree.
- Pick + execute. ONE clarifying question allowed if an operational
  fact is missing. Synthesis ends with the pick, not the user's decision.
- Legitimate blockers only: technical infeasibility, security/safety,
  ethics, codified-rule conflict, external-party dependency.
  NOT capacity. NOT "later."

If you're drafting "Option A" / "two paths" / "capacity" /
"sequencing" / "Q3" / "based on your bandwidth" / "let me know
if you want" — stop, pick, ship."""

# tickets#8403 — the rule is added once per session and named after that (and once more after a compaction,
# pre-compact-context.py). Words like "offer", "rate" or "scope" matched most prompts of a working session.
STILL_IN_FORCE = ("[best-of-best lockout] Still in force: the rule added earlier in this conversation. "
                  "Pick + execute; no capacity-gated options.")


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    prompt = payload.get("prompt", "") or ""

    for token in BYPASS_TOKENS:
        if token in prompt:
            sys.exit(0)

    p = prompt.lower()
    if not any(re.search(kw, p) for kw in KEYWORDS):
        sys.exit(0)

    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": LOCKOUT_BLOCK if should_emit("best-of-best", LOCKOUT_BLOCK, payload.get("session_id"))
            else STILL_IN_FORCE,
        }
    }
    print(json.dumps(out))
    sys.exit(0)


if __name__ == "__main__":
    main()
