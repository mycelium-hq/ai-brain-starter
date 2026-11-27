#!/usr/bin/env python3
"""Controls for validate-calendar-timezone.py.

The hook blocks a calendar write whose start/end has no timezone offset,
because the Google Workspace server reads a naive time as UTC and the event
lands hours off. It used to match two exact tool names under the server name
"google-workspace", so the same server registered under another name ("gws")
wrote naive times with no check at all. The guard must fire for the tool under
any server name, and stay silent for other tools and for correct input.

Stdlib only. Exit 0 = all pass.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HOOK = Path(__file__).resolve().parent / "validate-calendar-timezone.py"

PASS = 0
FAIL = 0


def run(tool_name: str, tool_input: dict, env_extra: dict | None = None) -> int:
    env = {k: v for k, v in os.environ.items() if k != "CAL_TZ_BYPASS"}
    env.update(env_extra or {})
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps({"tool_name": tool_name, "tool_input": tool_input}),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, timeout=30,
    )
    return proc.returncode


def check(label: str, got: int, want: int) -> None:
    global PASS, FAIL
    if got == want:
        PASS += 1
        print(f"PASS  {label}")
    else:
        FAIL += 1
        print(f"FAIL  {label} (exit {got}, wanted {want})")


NAIVE = {"start": "2026-11-27T11:00:00", "end": "2026-11-27T12:00:00"}
OFFSET = {"start": "2026-11-27T11:00:00-05:00", "end": "2026-11-27T12:00:00Z"}
ALL_DAY = {"start": "2026-11-27", "end": "2026-11-28"}

# Must FIRE (exit 2): a naive time, under the installer's name and another one.
for name in ("mcp__google-workspace__cal_create_event",
             "mcp__google-workspace__cal_update_event",
             "mcp__gws__cal_create_event",
             "mcp__gws__cal_update_event"):
    check(f"blocks a naive time on {name}", run(name, NAIVE), 2)
check("blocks when only end is naive",
      run("mcp__gws__cal_update_event",
          {"start": "2026-11-27T11:00:00-05:00", "end": "2026-11-27T12:00:00"}), 2)

# Must stay SILENT (exit 0).
check("allows explicit offsets", run("mcp__gws__cal_create_event", OFFSET), 0)
check("allows all-day dates", run("mcp__gws__cal_create_event", ALL_DAY), 0)
check("ignores a read-only calendar tool",
      run("mcp__gws__cal_list_events", NAIVE), 0)
check("ignores another server's differently named tool",
      run("mcp__claude_ai_Google_Calendar__create_event", NAIVE), 0)
check("ignores a non-MCP tool", run("Bash", NAIVE), 0)
check("honours CAL_TZ_BYPASS=1",
      run("mcp__gws__cal_create_event", NAIVE, {"CAL_TZ_BYPASS": "1"}), 0)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
