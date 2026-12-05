#!/usr/bin/env python3
"""
check-rule-conflicts-on-write.py — PostToolUse hook that runs the conflict
detector after Edit/Write to codified-rule paths.

Engram-inspired (github.com/Gentleman-Programming/engram). The full
detector is this skill's own scripts/check-rule-conflicts.py. This hook
wraps it so conflicts auto-surface on every codified-rule edit, without
requiring the user to remember to run --scan-all.

The detector is ALWAYS the copy shipped next to this hook, never a script
found inside the folder being edited (tickets#151). The old lookup walked up
from the edited file and ran `<that folder>/⚙️ Meta/scripts/check-rule-
conflicts.py` with the full environment, so any cloned repo carrying such a
file ran its own code the first time anything wrote its CLAUDE.md (`/init`
does). The edited folder is only ever DATA (VAULT_ROOT for the detector to
read). The child gets a minimal environment and `python -I`, so it cannot
pick up PYTHONPATH or other inherited settings either.

Why PostToolUse, not PreToolUse:
- The detector compares the just-written file against the existing
  corpus. PreToolUse runs BEFORE the write, so the new content isn't
  on disk yet (it's in tool_input, but the detector reads from disk
  to handle frontmatter parsing, multiline content, etc.).
- PostToolUse runs after the write lands. If conflicts surface, the
  user gets a systemMessage and can decide to revert or keep.
- The detector is fast (<1s for keyword-anchor); the hook timeout
  (10s default) is comfortable.

Output: standard hook JSON. systemMessage carries any conflicts
detected. Always exits 0 — never blocks operations on hook errors.
"""

import json
import os
import re
import subprocess
import sys


CODIFIED_RULE_PATTERNS = (
    r"CLAUDE\.md$",
    r"⚙️ Meta/rules/.*\.md$",
    r"⚙️ Meta/Build Standards\.md$",
    r"⚙️ Meta/MCP Build Runbook\.md$",
    r"⚙️ Meta/Critical Failure Inventory\.md$",
    r"/memory/feedback_.*\.md$",
    r"/memory/discovery_.*\.md$",
    r"/memory/project_.*\.md$",
    r"/memory/reference_.*\.md$",
)


def is_codified_rule_path(file_path: str) -> bool:
    if not file_path:
        return False
    for pattern in CODIFIED_RULE_PATTERNS:
        if re.search(pattern, file_path):
            return True
    return False


def find_vault_root(file_path: str) -> str:
    """Walk up from the edited file to find the vault root (contains CLAUDE.md)."""
    if not file_path:
        return ""
    cur = os.path.dirname(os.path.abspath(file_path))
    while cur and cur != "/":
        if os.path.exists(os.path.join(cur, "CLAUDE.md")) and os.path.exists(os.path.join(cur, "⚙️ Meta")):
            return cur
        cur = os.path.dirname(cur)
    return ""


# The detector this skill ships (hooks/../scripts/). Never a repo's own copy.
DETECTOR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "scripts", "check-rule-conflicts.py",
)

# Only what the detector needs. Not os.environ: tokens and keys stay out.
_ENV_KEEP = ("HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "USER")


def _child_env(vault_root: str) -> dict:
    env = {k: os.environ[k] for k in _ENV_KEEP if k in os.environ}
    env["VAULT_ROOT"] = vault_root
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def main():
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError:
        print(json.dumps({}))
        sys.exit(0)

    tool_name = input_data.get("tool_name", "")
    if tool_name not in ("Write", "Edit", "MultiEdit"):
        print(json.dumps({}))
        sys.exit(0)

    tool_input = input_data.get("tool_input", {})
    file_path = tool_input.get("file_path", "")
    if not is_codified_rule_path(file_path):
        print(json.dumps({}))
        sys.exit(0)

    vault_root = find_vault_root(file_path)
    if not vault_root:
        print(json.dumps({}))
        sys.exit(0)

    detector = DETECTOR
    if not os.path.exists(detector):
        print(json.dumps({}))
        sys.exit(0)

    # Run keyword-anchor mode against the just-written file.
    # Skip semantic mode here (would add latency + cost on every edit);
    # semantic runs at session-close --scan-all instead.
    try:
        result = subprocess.run(
            [sys.executable, "-I", detector, file_path, "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            env=_child_env(vault_root),
            cwd=os.path.dirname(detector),
        )
        payload = json.loads(result.stdout)
    except Exception as e:  # never block a write on a hook error
        print(f"rule-conflict detector skipped: {type(e).__name__}", file=sys.stderr)
        print(json.dumps({}))
        sys.exit(0)

    if not isinstance(payload, dict):
        print(json.dumps({}))
        sys.exit(0)

    # The detector prints the list, not a count; reading a missing count key
    # made this hook report nothing on every real conflict.
    conflicts = payload.get("keyword_conflicts") or []
    keyword_count = len(conflicts)
    if keyword_count == 0:
        print(json.dumps({}))
        sys.exit(0)

    # Build a Matuschak/Jackie-style question for each conflict
    msgs = []
    for c in conflicts[:3]:  # Cap at 3 to avoid notification overflow
        new_loc = f"{os.path.basename(c['new']['file'])}:{c['new']['line_no']}"
        old_loc = f"{os.path.basename(c['existing']['file'])}:{c['existing']['line_no']}"
        new_quote = c['new']['line_text'][:150]
        old_quote = c['existing']['line_text'][:150]
        conf = c['confidence']
        msgs.append(
            f"You wrote in `{new_loc}`: \"{new_quote}\". "
            f"You wrote earlier in `{old_loc}`: \"{old_quote}\". "
            f"(confidence {conf:.2f}) Did you mean to revise the earlier rule?"
        )

    extra = ""
    if len(conflicts) > 3:
        extra = f"\n\n+{len(conflicts) - 3} more candidate conflicts. Run `python3 \"{detector}\" --scan-all` for full report."

    system_message = (
        f"**[rule-conflict detector]** {keyword_count} candidate conflict(s) "
        f"in `{os.path.basename(file_path)}`:\n\n"
        + "\n\n".join(msgs)
        + extra
    )

    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": system_message,
        },
        "systemMessage": system_message,
    }))
    sys.exit(0)


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # malformed input: never a traceback, never a block
        print(f"rule-conflict hook skipped: {type(e).__name__}", file=sys.stderr)
        print(json.dumps({}))
        sys.exit(0)
