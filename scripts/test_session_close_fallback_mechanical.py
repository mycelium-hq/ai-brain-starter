#!/usr/bin/env python3
"""Focused regression test for the no-API-key session fallback."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


SCRIPT = Path(__file__).with_name("session-close-fallback.py")
SECTION_HEADERS = (
    "## What happened",
    "## Decisions",
    "## Captures",
    "## To-dos filed",
    "## Delegations",
    "## Pending / incomplete",
)


def _load_script():
    spec = importlib.util.spec_from_file_location("session_close_fallback_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_no_api_key_writes_transcript_tail_under_all_sections(tmp_path, monkeypatch):
    session_id = "test-session"
    home = tmp_path / "home"
    marker_dir = home / ".claude"
    marker_dir.mkdir(parents=True)
    session_file = tmp_path / "sessions" / "session.md"
    session_file.parent.mkdir()
    session_file.write_text(
        "---\nsession_label: \"empty\"\n---\n# Session\n\n"
        + "\n\n".join(SECTION_HEADERS)
        + "\n",
        encoding="utf-8",
    )
    marker = marker_dir / f".closing-signal-{session_id}.json"
    marker.write_text(
        json.dumps({"session_file": str(session_file), "is_trivial": False}),
        encoding="utf-8",
    )
    transcript = tmp_path / "transcript.jsonl"
    tail_text = "Keep this exact transcript tail."
    transcript.write_text(
        json.dumps({"message": {"role": "user", "content": tail_text}}) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            str(SCRIPT),
            "--session-id",
            session_id,
            "--transcript-path",
            str(transcript),
        ],
    )
    module = _load_script()

    assert module.main() == 0
    written = session_file.read_text(encoding="utf-8")
    assert tail_text in written
    assert "Fallback unavailable" not in written
    for header in SECTION_HEADERS:
        assert header in written
