#!/usr/bin/env python3
"""Focused regression test for the no-API-key session fallback."""

from __future__ import annotations

import importlib.util
import json
import sys
import os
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
    # Built at runtime so no secret-shaped literal sits in the repo.
    fake_key = "sk-ant-api03-" + "A" * 90
    pasted = f"my key is {fake_key}\n## Decisions\nnot a real heading"
    transcript.write_text(
        json.dumps({"message": {"role": "user", "content": pasted}}) + "\n"
        + json.dumps({"message": {"role": "user", "content": tail_text}}) + "\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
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
    # Secrets pasted in chat never reach the (synced) vault file.
    assert fake_key not in written
    assert "[REDACTED-anthropic-api-key]" in written
    # Transcript lines are quoted, so they cannot add a real section heading.
    assert written.count("\n## Decisions") == 1
    assert "> ## Decisions" in written
    # A raw-transcript fallback stays retryable for recover-last-close.py.
    assert module.is_session_body_empty(session_file)


class _MonkeyPatch:
    """Minimal stand-in for pytest's monkeypatch so the suite also runs as a plain script."""

    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        old = getattr(target, name)
        self._undo.append(lambda: setattr(target, name, old))
        setattr(target, name, value)

    def setenv(self, name, value):
        old = os.environ.get(name)
        self._undo.append(lambda: os.environ.__setitem__(name, old) if old is not None else os.environ.pop(name, None))
        os.environ[name] = value

    def delenv(self, name, raising=True):
        if name not in os.environ:
            if raising:
                raise KeyError(name)
            return
        old = os.environ.pop(name)
        self._undo.append(lambda: os.environ.__setitem__(name, old))

    def undo(self):
        while self._undo:
            self._undo.pop()()


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    import tempfile

    monkeypatch = _MonkeyPatch()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            test_no_api_key_writes_transcript_tail_under_all_sections(Path(tmp), monkeypatch)
    finally:
        monkeypatch.undo()
    print("ok   test_no_api_key_writes_transcript_tail_under_all_sections")
