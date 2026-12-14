#!/usr/bin/env python3
"""
Emit the PRE-COMPACT systemMessage as a JSON payload.

Same root cause as session-start-context.py: the original inline
echo '{"continue":true,"systemMessage":"...(by anyone)...(type: discovery)..."}'
contained literal parentheses inside a single-quoted JSON string. When the
hook runner passes the command through certain shell-runner contexts
(notably zsh on some Claude Code versions), those parens get re-interpreted
as subshell syntax and the hook crashes. Moving the JSON content to a
Python script with json.dumps eliminates the shell-quoting surface entirely.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _lib.session_echo import forget  # noqa: E402
except Exception:  # fail-open: the compaction message must still go out
    def forget(session_id):  # type: ignore
        return None


SYSTEM_MESSAGE = (
    "BEFORE COMPACTING: You are about to lose context. Before compaction "
    "proceeds, update Meta/Last Session.md with: what was done, what is "
    "pending, and any decisions made. VERBATIM RULE: For commitments by "
    "anyone, preserve EXACT words used, not summaries. For key decisions, "
    "keep the original reasoning phrasing. Also preserve file paths and "
    "specific details you will need after compaction. Save any non-obvious "
    "technical discoveries as memory files of type discovery."
)


def _session_id() -> str:
    """The session being compacted, from the hook's stdin JSON; "" when there is none."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return ""
        data = json.loads(sys.stdin.read() or "{}")
        return str(data.get("session_id") or "") if isinstance(data, dict) else ""
    except Exception:
        return ""


def main() -> int:
    # tickets#8403 — the prompt hooks add a block once per session (_lib/session_echo). The summary that is about
    # to replace the conversation may drop one, so each may land again once after it.
    forget(_session_id())
    payload = {
        "continue": True,
        "systemMessage": SYSTEM_MESSAGE,
    }
    sys.stdout.write(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
