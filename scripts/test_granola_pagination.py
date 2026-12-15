#!/usr/bin/env python3
"""Offline REST traversal/CLI controls: incomplete reach never commits a watermark."""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import granola_core as core
import granola_sync as sync


class GranolaPagination(unittest.TestCase):
    def cli(self, pages, state=None, health=False, failure=None):
        """Keep the real CLI, state serializer and list loop; stub HTTP and sleeping only."""
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            state_file = core.state_path_for(vault)
            previous = state or {"exported": ["already-kept"], "last_sync": "2026-01-01T00:00:00Z"}
            core.save_state(state_file, previous)
            before = state_file.read_bytes()
            requests = []
            answers = iter(pages)

            def http(path, _key, **_kwargs):
                requests.append(path)
                if path.startswith("/notes/note-one?"):
                    if failure == "get":
                        raise SystemExit("FATAL: fixture note Get failed")
                    return {"id": "note-one", "title": "Planning", "created_at": "2026-01-02T12:00:00Z",
                            "summary_markdown": "Agreed next step.", "transcript": [
                                {"text": "Next step", "speaker": {"source": "microphone"},
                                 "start_time": "2026-01-02T12:00:01Z"}]}
                try:
                    return copy.deepcopy(next(answers))
                except StopIteration:
                    self.fail("the traversal requested a page past the supplied terminal/cap")

            arguments = ["granola_sync.py", "--vault-root", str(vault), "--meeting-dir", "Meetings"]
            if health:
                arguments.append("--health")
            output = io.StringIO()
            writer = sync.write_transcript_md

            def write(*args):
                if failure == "write":
                    raise OSError("fixture disk write failed")
                return writer(*args)

            with patch.object(sys, "argv", arguments), patch.object(sync, "load_api_key", return_value="fixture"), \
                    patch.object(core, "api_get", side_effect=http), patch.object(sync, "api_get", side_effect=http), \
                    patch.object(core.time, "sleep"), patch.object(sync, "write_transcript_md", side_effect=write), \
                    contextlib.redirect_stdout(output):
                try:
                    sync.main()
                    code = 0
                except SystemExit as stopped:
                    code = stopped.code
                except OSError:
                    self.assertEqual(before, state_file.read_bytes())
                    self.assertNotIn("Done.", output.getvalue())
                    raise
            return code, before, state_file.read_bytes(), output.getvalue(), requests

    def test_valid_terminal_empty_advances_successfully(self):
        code, before, after, output, _ = self.cli([{"notes": [], "hasMore": False, "cursor": None}])
        self.assertEqual(code, 0)
        self.assertNotEqual(before, after)
        self.assertEqual(json.loads(after)["exported"], ["already-kept"])
        self.assertIn("Done.", output)

    def test_empty_nonterminal_continues_then_gets_and_keeps_the_note(self):
        code, _, after, _, requests = self.cli([
            {"notes": [], "hasMore": True, "cursor": "second-page"},
            {"notes": [{"id": "note-one"}], "hasMore": False, "cursor": None},
        ])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(after)["exported"], ["already-kept", "note-one"])
        self.assertIn("cursor=second-page", requests[1])
        self.assertTrue(all("page_size=30" in r for r in requests[:2]))
        self.assertEqual(requests[2], "/notes/note-one?include=transcript")

    def test_incomplete_or_malformed_pages_leave_persisted_state_unchanged(self):
        cases = {
            "missing continuation": [{"notes": [], "hasMore": True, "cursor": None}],
            "empty continuation": [{"notes": [], "hasMore": True, "cursor": ""}],
            "missing terminal flag": [{"notes": [], "cursor": None}],
            "untyped terminal flag": [{"notes": [], "hasMore": "false", "cursor": None}],
            "missing notes": [{"hasMore": False, "cursor": None}],
            "notes object": [{"notes": {}, "hasMore": False, "cursor": None}],
            "unidentified note": [{"notes": [{}], "hasMore": False, "cursor": None}],
            "repeated cursor": [{"notes": [], "hasMore": True, "cursor": "same"}] * 50,
            "page cap before terminal": [
                {"notes": [], "hasMore": True, "cursor": "page-" + str(n)} for n in range(50)],
        }
        for name, pages in cases.items():
            with self.subTest(name=name):
                code, before, after, output, _ = self.cli(pages)
                with self.subTest(boundary="state"):
                    self.assertEqual(before, after, "an incomplete listing moved the watermark/exported IDs")
                with self.subTest(boundary="status"):
                    self.assertNotEqual(code, 0, "incomplete reach was called successful")
                    self.assertNotIn("Done.", output)

    def test_terminal_at_the_existing_page_cap_is_still_successful(self):
        pages = [{"notes": [], "hasMore": True, "cursor": "page-" + str(n)} for n in range(49)]
        pages.append({"notes": [], "hasMore": False, "cursor": None})
        code, _, _, _, requests = self.cli(pages)
        self.assertEqual(code, 0)
        self.assertEqual(len(requests), 50)

    def test_health_refuses_malformed_page_instead_of_healthy_zero(self):
        code, before, after, output, _ = self.cli([{}], health=True)
        self.assertNotEqual(code, 0)
        self.assertEqual(before, after)
        self.assertNotIn("HEALTH OK", output)

    def test_failed_note_get_already_stops_before_the_watermark(self):
        code, before, after, output, _ = self.cli([
            {"notes": [{"id": "note-one"}], "hasMore": False, "cursor": None}], failure="get")
        self.assertNotEqual(code, 0)
        self.assertEqual(before, after)
        self.assertNotIn("Done.", output)

    def test_failed_note_write_already_propagates_without_saving_state(self):
        with self.assertRaises(OSError):
            self.cli([{"notes": [{"id": "note-one"}], "hasMore": False, "cursor": None}], failure="write")


if __name__ == "__main__":
    unittest.main()
