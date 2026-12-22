#!/usr/bin/env python3
"""
PreCompact: forget which notes the prompt hooks already added, so each can land
again once after the summary replaces the conversation (tickets#8403).

It says nothing. It used to tell Claude to update Meta/Last Session.md and save
memory files, which nobody asked for in the middle of their work.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _lib.session_echo import forget  # noqa: E402
except Exception:
    def forget(session_id):  # type: ignore
        return None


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
    forget(_session_id())
    sys.stdout.write(json.dumps({"continue": True, "suppressOutput": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
