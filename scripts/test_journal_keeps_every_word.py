#!/usr/bin/env python3
"""Every message typed while journaling is in the entry, exactly as typed, before the answer.

Each case runs the installed hook the way Claude Code does (one process per event,
the event as JSON on stdin) in a throwaway home and vault, then reads the entry
back and compares it with what was typed, character by character. The AI is never
part of the save, so it is played here only by what it can do to the file.

Every word in here is invented.

Run: python3 scripts/test_journal_keeps_every_word.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "hooks"))
from _lib.safe_read import safe_read_bytes  # noqa: E402
HOOK = REPO / "hooks" / "keep-journal-words.py"
STOP_HOOK = REPO / "hooks" / "coach-auto-prescribe-on-journal.py"

FIRST = "/daily-journal Hoy fui al mercado con Marta y compramos mangos.  Se me cayó la bolsa — y nos reímos."
SECOND = "La verdad es q me quedé pensando en lo del alquiler.\n\nNo le dije nada a Marta...  zorzal-4471 "
THIRD = "bueno, y otra cosa: mañana llamo al dentista “sí o sí” (ya van 3 veces) 🌱\n# no es un título\n> ni una cita\n---\n  colibrí-9920"
CRISIS = "ya no quiero estar aquí. no puedo más"


def quotes(text: str) -> list[str]:
    """Every blockquote in the note, as the text that was quoted. Written here on its own,
    so a mistake in the hook's own reader can't hide a mistake in its writer."""
    out: list[list[str]] = []
    inside = False
    for line in text.split("\n"):
        if line.startswith(">"):
            if not inside:
                out.append([])
            out[-1].append(line[2:] if line.startswith("> ") else line[1:])
            inside = True
        else:
            inside = False
    return ["\n".join(q) for q in out]


def text_of(path: Path) -> str:
    """A file as it is on disk, its line ends too."""
    got = safe_read_bytes(path, max_bytes=32_000_000)
    return got.data.decode("utf-8") if got.ok else ""


class Journal(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="journal-words-"))
        self.addCleanup(self._clean)
        self.home = self.tmp / "home"
        self.vault = self.tmp / "vault"
        (self.home / ".claude").mkdir(parents=True)
        (self.vault / "⚙️ Meta").mkdir(parents=True)
        self.journals = self.vault / "📓 Journals"
        self.journals.mkdir()
        self.now = "2026-12-26T21:10"
        self.session = "s-1"
        self.logs = self.tmp / "logs"
        self.logs.mkdir()

    def _clean(self) -> None:
        for p in [self.tmp, *self.tmp.rglob("*")]:
            if p.is_dir():
                os.chmod(p, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- Claude Code's side -------------------------------------------------
    def _run(self, script: Path, payload: dict, *args: str, code: int = 0) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in ("VAULT_ROOT", "COACH_AUTO_PRESCRIBE_BYPASS")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), JOURNAL_WORDS_NOW=self.now)
        body = {"session_id": self.session, "cwd": str(self.vault), **payload}
        done = subprocess.run([sys.executable, str(script), *args], input=json.dumps(body).encode("utf-8"),
                              capture_output=True, env=env, timeout=60)
        self.assertEqual(done.returncode, code, (done.stdout + done.stderr).decode("utf-8", "replace"))
        out = done.stdout.decode("utf-8").strip()
        return json.loads(out) if out.startswith("{") else {"text": out}

    def record(self, **row) -> None:
        """One line of the chat's own record, which Claude Code writes."""
        with open(self.log(), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def log(self) -> Path:
        return self.logs / f"{self.session}.jsonl"

    def type(self, prompt: str, **more) -> dict:
        said = self._run(HOOK, {"hook_event_name": "UserPromptSubmit", "prompt": prompt,
                                "transcript_path": str(self.log()), **more})
        self.record(type="user", message={"role": "user", "content": prompt})
        return said

    def opens(self, skill: str = "daily-journal", **more) -> dict:
        return self._run(HOOK, {"hook_event_name": "PreToolUse", "tool_name": "Skill", "tool_input": {"skill": skill},
                                "transcript_path": str(self.log()), **more})

    def ai_writes(self, path: Path, text: str) -> None:
        self.record(type="assistant", message={"role": "assistant", "content": [
            {"type": "tool_use", "name": "Write", "input": {"file_path": str(path), "content": text}}]})
        self.hand_writes(path, text)

    def hand_writes(self, path: Path, text: str) -> None:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def without(self, words: str) -> str:
        block = "\n".join("> " + line for line in words.split("\n")) + "\n"
        self.assertIn(block, self.entry())
        return self.entry().replace(block, "")

    def remembered(self) -> str:
        return "".join(text_of(p) for p in self.home.rglob("*") if p.is_file())

    def answered(self) -> dict:
        return self._run(STOP_HOOK, {"hook_event_name": "Stop", "transcript_path": str(self.log())})

    def ask(self, name: str, fails: bool = False) -> str:
        return self._run(HOOK, {}, name, "--session", self.session, code=int(fails)).get("text", "")

    # -- the vault's side ---------------------------------------------------
    def entries(self) -> list[Path]:
        return sorted(self.journals.rglob("*.md"))

    def entry(self) -> str:
        found = self.entries()
        self.assertEqual(len(found), 1, f"one entry a day, found {[p.name for p in found]}")
        return text_of(found[0])

    def assertKept(self, *typed: str) -> None:
        self.assertEqual(quotes(self.entry()), list(typed))

    # -- cases --------------------------------------------------------------
    def test_three_messages_and_the_window_closes(self):
        for i, words in enumerate((FIRST, SECOND, THIRD)):
            self.type(words)  # no Stop ever comes: the window closed before the answer
            self.assertKept(*(FIRST, SECOND, THIRD)[: i + 1])
        self.assertRegex(self.entry(), r"(?s)\A---\ntype: journal\ncreationDate: 2026-12-26T21:10\nentry_status: captured\n---\n")
        self.assertEqual(self.entries()[0].parent.name, "December 2026")

    def test_a_crisis_night_is_kept_like_any_other(self):
        self.type("/journal")
        self.type(CRISIS)
        self.assertKept("/journal", CRISIS)

    def test_a_resumed_day_grows_the_same_entry(self):
        self.type(FIRST)
        self.answered()
        self.session, self.now = "s-2", "2026-12-26T23:50"
        self.type("/journal otra vez por aquí")
        self.now = "2026-12-27T01:20"  # before 3:45 it is still the same day
        self.type(SECOND)
        self.assertKept(FIRST, "/journal otra vez por aquí", SECOND)

    def test_an_entry_written_before_this_existed_keeps_everything_it_had(self):
        month = self.journals / "December 2026"
        month.mkdir()
        old = ("---\ntype: journal\ncreationDate: 2026-12-26T09:00\nfloor: Hope\n---\n\n## Journal — Lucía's voice\nTexto.\n\n"
               "### My responses to the panel (verbatim, every message I typed back in this session)\n\n*Al empezar:*\n> buenos días\n\n"
               "**Gym:** 2 this week\n\n---\n\n## Panel dialogue\n\n**Una Voz** (un libro)\nUn párrafo.\n\n---\n\n*Floor: [[Hope]]*\n")
        (month / "Mango Day.md").write_text(old, encoding="utf-8")
        self.type(FIRST)
        self.assertKept("buenos días", FIRST)
        without = self.entry().replace("*21:10*\n" + "\n".join("> " + x for x in FIRST.split("\n")) + "\n\n", "")
        self.assertEqual(without, old, "nothing else in the entry changed")

    def test_a_very_long_paste(self):
        paste = "\n".join(f"línea {i}: " + "palabra " * 40 + "ñ" for i in range(3000))
        self.type(FIRST)
        self.type(paste)
        self.assertKept(FIRST, paste)

    def test_a_paste_claude_code_marked_is_kept_without_the_marks(self):
        self.type(FIRST)
        self.type('mira esto:\n<pasted_content id="a1">\nuna línea\notra\n</pasted_content id="a1">\ny ya')
        self.assertKept(FIRST, "mira esto:\nuna línea\notra\ny ya")

    def test_the_ai_rewrites_the_entry_and_changes_the_words(self):
        self.type(FIRST)
        self.type(SECOND)
        path = self.entries()[0]
        self.ai_writes(path, "---\ntype: journal\ncreationDate: 2026-12-26T21:10\nfloor: Fear\nentry_status: enriched\n---\n\n"
                       "## Journal — Lucía's voice\nUn día de mercado.\n\n### My responses to the panel (verbatim, every message I typed "
                       "back in this session)\n\n*Al empezar:*\n> Hoy fui al mercado con Marta.\n\n---\n\n## Panel dialogue\nUna voz.\n")
        self.answered()
        # The AI's own line stays (this can't know whose it is); every message typed is back.
        self.assertKept("Hoy fui al mercado con Marta.", FIRST, SECOND)
        self.assertIn("Un día de mercado.", self.entry())
        self.assertIn("floor: Fear", self.entry())
        self.assertLess(self.entry().index("> /daily-journal"), self.entry().index("## Panel dialogue"))

    def test_the_ai_leaves_the_words_out_and_the_app_dies_before_the_turn_ends(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        said = self.type(SECOND)  # no Stop in between: who dropped it can't be known, so it is said
        self.assertRegex(said["systemMessage"], r"(?s)One of your earlier .*«/daily-journal Hoy fui al mercado con Ma…».*put it back.*ya no está .*ponlo otra vez")
        self.ask("restore")
        self.assertKept(SECOND, FIRST)
        self.answered()
        self.assertNotIn("systemMessage", self.type(THIRD))

    def test_the_ai_renames_the_entry(self):
        self.type(FIRST)
        path = self.entries()[0]
        path.rename(path.with_name("Mercado Con Marta.md"))
        self.answered()
        self.type(SECOND)
        self.assertKept(FIRST, SECOND)

    def test_the_ai_starts_a_second_file_instead(self):
        self.type(FIRST)
        (self.entries()[0].parent / "Mercado Con Marta.md").write_text(
            "---\ntype: journal\ncreationDate: 2026-12-26T21:11\nfloor: Joy\n---\n\n## Journal — Lucía's voice\nTexto.\n", encoding="utf-8")
        self.answered()
        self.assertKept(FIRST)
        self.assertEqual(self.entries()[0].name, "Mercado Con Marta.md")

    def test_the_person_edits_their_entry_between_messages(self):
        self.type(FIRST)
        self.type(SECOND)
        self.answered()
        path = self.entries()[0]
        text = self.entry()
        path.write_text(text.replace("\n".join(("> " + x) for x in SECOND.split("\n")), "> (lo quité)"), encoding="utf-8")
        self.assertNotIn("systemMessage", self.type(THIRD), "their own edit is no news to them")
        self.answered()
        self.assertKept(FIRST, "(lo quité)", THIRD)

    def test_the_person_asks_for_words_to_be_taken_out(self):
        self.type(FIRST)
        self.type(SECOND)
        self.answered()
        self.type("quita lo del alquiler")
        self.ai_writes(self.entries()[0], self.without(SECOND))
        self.ask("accept")
        self.answered()
        self.assertNotIn("alquiler.", self.entry())
        self.assertNotIn("zorzal", self.remembered())

    def test_a_skip_line_is_never_written_anywhere(self):
        self.type(FIRST)
        said = self.type("una cosa\n__SKIP el secreto gorrión-77\notra cosa")
        self.assertKept(FIRST, "una cosa\notra cosa")
        self.type("  __SKIP solo esto gorrión-77")
        self.assertKept(FIRST, "una cosa\notra cosa")
        self.assertIn("__SKIP", json.dumps(said))
        self.assertNotIn("gorrión-77", self.remembered())
        self.assertNotIn("gorrión-77", self.entry())

    def test_the_same_word_twice_is_there_twice(self):
        for words in (FIRST, "sí", "sí"):
            self.type(words)
        self.answered()
        self.assertKept(FIRST, "sí", "sí")

    def test_opening_the_journal_and_saying_nothing_makes_no_entry(self):
        self.type("/journal")
        self.answered()
        self.assertEqual(self.entries(), [])
        self.type(SECOND)
        self.assertKept("/journal", SECOND)

    def test_a_journal_that_starts_without_the_command(self):
        for row in (
            {"type": "user", "message": {"role": "user", "content": "quiero escribir en mi diario: " + SECOND}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Read"}]}},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]}},
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": "nota de la app"}},
        ):
            self.record(**row)
        out = self.opens()
        self.assertNotIn("permissionDecision", json.dumps(out))
        self.type(THIRD)
        self.assertKept("quiero escribir en mi diario: " + SECOND, THIRD)

    def test_nothing_is_written_when_nobody_is_journaling(self):
        self.type("arregla la hoja de cálculo")
        self.type("/journaling-app-idea qué tal")
        self.type("/mycelium:daily-journal lo guarda Studio")
        self.answered()
        self.assertEqual(self.entries(), [])
        self.assertEqual([p for p in self.home.rglob("*") if p.is_file()], [])

    def test_what_other_programs_send_is_not_the_persons(self):
        self.type(FIRST)
        for sent in ("<task-notification>\nlisto\n</task-notification>", '<cross-session-message from="x">hola</cross-session-message>',
                     "[SYSTEM NOTIFICATION - NOT USER INPUT]\nalgo"):
            self.type(sent)
        self.assertKept(FIRST)

    def test_leaving_the_journal_takes_that_message_back_out(self):
        self.type(FIRST)
        self.answered()
        self.type("ahora arregla mi hoja de cálculo")
        self.ask("leave")
        self.answered()
        self.type("la columna B")
        self.assertKept(FIRST)
        self.type("/journal ya volví")
        self.assertKept(FIRST, "/journal ya volví")

    def test_another_day_in_a_chat_left_open(self):
        self.type(FIRST)
        self.answered()
        self.now = "2026-12-28T10:00"
        said = self.type("arregla la hoja de cálculo del trabajo")
        self.answered()
        self.assertKept(FIRST)  # it may be about anything, so it is not put in a diary
        self.assertIn("NOT put in the journal", said["hookSpecificOutput"]["additionalContext"])
        self.type(SECOND)
        self.assertRegex(self.ask("join"), "in the entry")
        self.type(THIRD)
        self.assertEqual([quotes(text_of(p)) for p in self.entries()], [[FIRST], [SECOND, THIRD]])

    def test_the_command_on_another_day_in_the_same_chat_starts_that_day(self):
        self.type(FIRST)
        self.answered()
        self.now = "2026-12-27T21:00"
        self.type("/journal hoy sí")
        self.assertEqual([quotes(text_of(p)) for p in self.entries()], [[FIRST], ["/journal hoy sí"]])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "folder permissions don't bind here")
    def test_a_save_that_fails_is_said_plainly_and_nothing_is_lost(self):
        self.type(FIRST)
        month = self.entries()[0].parent
        os.chmod(self.entries()[0], 0o444)
        os.chmod(month, 0o555)
        said = self.type(SECOND)
        self.assertRegex(said.get("systemMessage", ""), r"(?i)not in your journal")
        self.assertRegex(said.get("systemMessage", ""), r"(?i)no está")
        self.assertIn("this folder can't be written to: " + os.path.realpath(month), said["systemMessage"])
        self.assertNotIn("Errno", said["systemMessage"])
        self.assertIn("tell them", said["hookSpecificOutput"]["additionalContext"].lower())
        os.chmod(month, 0o755)
        os.chmod(self.entries()[0], 0o644)
        self.type(THIRD)
        self.assertKept(FIRST, SECOND, THIRD)

    def test_no_notes_folder_is_said_plainly(self):
        self.vault = self.tmp / "elsewhere"
        self.vault.mkdir()
        said = self.type(FIRST)
        self.assertRegex(said.get("systemMessage", ""), r"(?i)not in your journal")
        self.assertEqual([p.name for p in self.home.iterdir()], [".claude"], "no journal made in the home folder")

    def test_a_chat_opened_somewhere_else_finds_the_vault_setup_recorded(self):
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (self.home / ".claude" / ".ai-brain-starter-vault").write_text(str(self.vault) + "\n", encoding="utf-8")
        self.type(FIRST, cwd=str(elsewhere))
        self.assertKept(FIRST)

    def test_panel_setup_first_and_the_journal_after(self):
        self.type("/journal")
        self.type("agrega a Esther Perel a mi panel")
        self.ask("leave")
        self.answered()
        self.assertEqual(self.entries(), [])
        self.type(SECOND)
        self.ask("join")
        self.type(THIRD)
        self.assertKept(SECOND, THIRD)

    def test_a_journal_in_spanish_keeps_its_folder(self):
        self.journals.rename(self.vault / "📓 Diarios")
        self.journals = self.vault / "📓 Diarios"
        self.type(FIRST)
        self.assertEqual(self.entries()[0].parent.name, "diciembre de 2026")

    def test_an_entry_kept_in_step_with_a_phone_is_left_alone(self):
        phone = self.journals / "Telefono.md"
        text = "---\ntype: journal\ncreationDate: 2026-12-26T09:00\n---\n\nHola.\n<!-- mycelium-journal x v1 -->\n"
        phone.write_text(text, encoding="utf-8")
        self.type(FIRST)
        self.assertEqual(text_of(phone), text)
        self.assertEqual([quotes(text_of(p)) for p in self.entries() if p != phone], [[FIRST]])

    # -- found by the independent review of this change ----------------------
    def test_an_entry_that_arrives_from_another_computer_keeps_its_words(self):
        self.type(FIRST)
        self.hand_writes(self.entries()[0].parent / "Mañana.md",
                         "---\ntype: journal\ncreationDate: 2026-12-26T08:00\n---\n\n### My responses to the panel (verbatim)\n\n"
                         "*08:00*\n> palabras de la mañana\n")
        self.answered()
        self.assertKept("palabras de la mañana", FIRST)

    def test_two_chats_on_one_day(self):
        self.type(FIRST)
        self.session = "s-2"
        self.type("/journal desde el otro chat")
        self.session = "s-1"
        path = self.entries()[0]
        self.ai_writes(path, self.entry().replace("\n", "\r\n"))  # as Python on Windows writes it
        self.answered()
        self.session = "s-2"
        self.type(SECOND)
        self.assertEqual(quotes(self.entry().replace("\r\n", "\n")), [FIRST, "/journal desde el otro chat", SECOND])
        self.assertNotRegex(self.entry(), r"[^\r]\n", "the file keeps its own line ends")

    def test_the_ai_drops_the_other_chats_words(self):
        self.type(FIRST)
        self.answered()
        self.session = "s-2"
        self.type("/journal desde el otro chat")
        self.session = "s-1"
        self.type(SECOND)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.answered()
        self.assertKept(FIRST, "/journal desde el otro chat", SECOND)

    def test_the_other_chat_writes_while_this_one_is_being_answered(self):
        self.type(FIRST)
        self.session = "s-2"
        self.type("/journal desde el otro chat")
        self.answered()
        self.session = "s-1"
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.answered()
        self.assertKept(FIRST, "/journal desde el otro chat")

    def test_edits_nobody_can_recognise_lose_nothing(self):
        self.type(FIRST)
        self.type(SECOND)
        # A script of its own, another app's tool, a path spelled some other way: only the file shows it.
        self.hand_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.answered()
        self.assertKept(FIRST, SECOND)

    def test_small_differences_do_not_double_a_message(self):
        for words in (FIRST, SECOND, "sí", "sí"):
            self.type(words)
        text = self.entry().replace("\n", "\r\n") + "\nUna línea de otro programa.\n"  # mixed line ends
        self.hand_writes(self.entries()[0], text.replace("zorzal-4471 ", "zorzal-4471"))
        self.answered()
        self.assertEqual(self.entry().count("zorzal"), 1)
        self.assertEqual(self.entry().count("> sí"), 2)
        self.assertEqual(self.entry().count("mangos"), 1)

    def test_two_entries_on_one_day_and_the_one_in_use_is_renamed(self):
        self.type(FIRST)
        used = self.entries()[0]
        self.answered()
        other = used.with_name("Aparte.md")
        self.hand_writes(used, self.entry() + "\nTexto.\n")
        self.type(SECOND)
        self.hand_writes(other, "---\ntype: journal\ncreationDate: 2026-12-26T09:00\n---\n\nOtra cosa.\n")
        used.rename(used.with_name("Mercado.md"))
        self.answered()
        self.type(THIRD)
        self.assertNotIn(">", text_of(other))
        self.assertEqual(quotes(text_of(used.with_name("Mercado.md"))), [FIRST, SECOND, THIRD])

    def test_an_entry_the_ai_dates_after_midnight_is_still_the_one(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], self.entry().replace("2026-12-26T21:10", "2026-12-27T00:30"))
        self.answered()
        self.now = "2026-12-27T00:40"
        self.type(SECOND)
        self.assertKept(FIRST, SECOND)

    def test_an_answer_cut_off_on_another_day_is_said(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.now = "2026-12-27T21:00"
        self.assertRegex(self.type("/journal hoy sí")["systemMessage"], "put it back")
        self.ask("restore")
        self.assertEqual([quotes(text_of(p)) for p in self.entries()], [[FIRST], ["/journal hoy sí"]])

    def test_a_cut_off_answer_is_said_in_whichever_chat_comes_next(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.session, self.now = "s-3", "2026-12-26T21:12"
        self.assertNotIn("systemMessage", self.type("/journal rápido"), "the other chat may still be answering")
        self.answered()
        self.session, self.now = "s-2", "2026-12-27T18:00"
        self.type("arregla la hoja de cálculo")
        self.answered()  # clears old copies, not this one
        self.assertRegex(self.type("/journal ya volví")["systemMessage"], "One of your earlier")
        self.ask("restore")
        self.assertEqual(sorted(quotes(text_of(p)) for p in self.entries()), [["/journal rápido", FIRST], ["/journal ya volví"]])
        self.answered()
        self.session = "s-4"
        self.assertNotIn("systemMessage", self.type("/journal otro"), "said once")

    def test_two_cut_off_answers_and_a_later_day(self):
        gone = "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n"
        self.type(FIRST)
        self.type(SECOND)
        self.ai_writes(self.entries()[0], gone)
        self.assertRegex(self.type("sí")["systemMessage"], "(?s)2 of your .*put them back.*ya no están.*ponlos")
        self.ai_writes(self.entries()[0], gone)
        self.now = "2026-12-28T10:00"
        self.type("y otra cosa")
        self.ask("join")
        self.ask("restore")
        self.assertEqual(sorted(quotes(text_of(p)) for p in self.entries()), [[FIRST, SECOND, "sí"], ["y otra cosa"]])

    def test_a_hook_killed_halfway_loses_and_doubles_nothing(self):
        self.type(FIRST)
        self.answered()
        waiting = self.home / ".claude" / "journal-words" / "waiting"
        note = {"day": "2026-12-26", "at": "21:11", "cwd": str(self.vault), "entry": str(self.entries()[0])}
        (waiting / "1.json").write_text(json.dumps({**note, "words": ["sin llegar"]}), encoding="utf-8")  # before the entry
        (waiting / "2.json").write_text(json.dumps({**note, "words": [FIRST], "over": []}), encoding="utf-8")  # after it
        self.type(SECOND)
        self.assertKept(FIRST, "sin llegar", SECOND)
        self.assertEqual(list(waiting.iterdir()), [])

    def test_leaving_after_a_message_that_was_all_skip_takes_out_nothing(self):
        self.type("/journal esto importa")
        self.type("__SKIP nada de esto")
        self.ask("leave")
        self.assertKept("/journal esto importa")

    def test_leaving_puts_back_what_the_ai_dropped_first(self):
        self.type(FIRST)
        self.type("la hoja de cálculo")
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.ask("leave")
        self.assertKept(FIRST)

    def test_a_section_the_ai_put_in_spanish_is_still_the_section(self):
        self.type(FIRST)
        text = self.entry().replace("### My responses to the panel (verbatim, every message I typed back in this session)",
                                    "### Mis respuestas al panel (literales, cada mensaje de esta sesión)")
        self.ai_writes(self.entries()[0], text)
        self.answered()
        self.assertEqual(self.entry(), text)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "folder permissions don't bind here")
    def test_when_nothing_can_be_written_both_things_are_said(self):
        (self.home / ".claude" / "journal-words").write_text("no es una carpeta", encoding="utf-8")
        os.chmod(self.journals, 0o555)
        said = self.type(FIRST)["systemMessage"]
        self.assertRegex(said, "(?s)NOT in your journal yet.*no other copy.*won't let the journal remember")

    def test_a_vault_that_moved_is_not_started_again_at_its_old_place(self):
        self.type(FIRST)
        self.vault.rename(self.tmp / "otro nombre")
        self.assertNotIn("no longer in", json.dumps(self.type(SECOND)), "nobody can tell what is in it now")
        self.assertRegex(self.answered().get("systemMessage", ""), "may not be in your journal")
        self.assertFalse(self.vault.exists())
        (self.tmp / "otro nombre").rename(self.vault)
        self.answered()
        self.assertKept(FIRST, SECOND)

    def test_a_hook_that_takes_too_long_is_not_overtaken(self):
        self.type(FIRST)
        self.answered()
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        said = self.type(SECOND)
        self.assertRegex(said["systemMessage"], "(?s)NOT in your journal yet.*another chat is saving.*A copy is kept")
        self.assertKept(FIRST)
        lock.unlink()
        self.answered()
        self.assertKept(FIRST, SECOND)

    def test_a_journal_that_opens_while_another_chat_is_saving(self):
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.parent.mkdir()
        lock.write_text("", encoding="utf-8")
        said = self.type("/journal")
        self.assertIn("[journal words]", said["hookSpecificOutput"]["additionalContext"])
        self.assertRegex(self.type(SECOND)["systemMessage"], "A copy is kept")
        self.assertRegex(self.ask("leave", fails=True), "run this again")
        lock.unlink()
        self.type(THIRD)
        self.assertKept("/journal", SECOND, THIRD)

    def test_words_that_waited_are_looked_after_once_another_chat_puts_them_in(self):
        blank = "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n"
        for first in (True, False):  # the chat's first words, and later ones
            with self.subTest(first=first):
                self.setUp()
                lock = self.home / ".claude" / "journal-words" / ".lock"
                lock.parent.mkdir()
                if not first:
                    self.type(FIRST)
                    self.answered()
                lock.write_text("", encoding="utf-8")
                self.type("/journal " + SECOND)
                lock.unlink()
                self.session = "s-2"
                self.type("/journal desde el otro chat")
                self.session = "s-1"
                self.ai_writes(self.entries()[0], blank)  # its answer never saw them in the entry
                self.answered()
                kept = [*([] if first else [FIRST]), "/journal " + SECOND, "/journal desde el otro chat"]
                self.assertCountEqual(quotes(self.entry()), kept)
                self.answered()
                self.assertCountEqual(quotes(self.entry()), kept)

    def test_what_the_ai_wrote_before_a_second_message_is_never_deleted(self):
        self.type(FIRST)
        used = self.entries()[0]
        self.ai_writes(used, self.entry() + "\nTexto de la respuesta.\n")
        self.type(SECOND)  # while that answer is still running
        self.hand_writes(used.with_name("Aparte.md"), "---\ntype: journal\ncreationDate: 2026-12-26T09:00\n---\n\nOtra cosa.\n")
        self.answered()
        self.assertIn("Texto de la respuesta.", text_of(used))
        self.assertEqual(quotes(text_of(used)), [FIRST, SECOND])

    def test_two_chats_in_two_entries_of_one_day_keep_apart(self):
        self.session = "s-2"
        self.type("/journal desde el otro chat")
        first = self.entries()[0]
        self.ai_writes(first, self.entry() + "\nTexto.\n")
        second = first.with_name("2026-12-26 2.md")
        self.hand_writes(second, "---\ntype: journal\ncreationDate: 2026-12-26T21:20\n---\n\nTexto.\n")
        self.session = "s-1"
        self.type("/journal " + FIRST)  # the day's newest entry
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        self.type(SECOND)
        lock.unlink()
        self.session = "s-2"
        self.assertNotIn("systemMessage", self.type(THIRD), "nothing of this chat's was lost")
        self.answered()
        self.session = "s-1"
        self.ask("leave")
        self.session = "s-2"
        self.answered()
        self.assertEqual(quotes(text_of(first)), ["/journal desde el otro chat", THIRD])
        self.assertEqual(quotes(text_of(second)), ["/journal " + FIRST])

    def test_a_cut_off_answer_is_still_said_after_a_busy_moment(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        self.assertRegex(self.type(SECOND)["systemMessage"], "(?s)A copy is kept.*put it back")
        lock.unlink()
        self.assertNotIn("systemMessage", self.type(THIRD), "said once")
        self.ask("restore")
        self.assertKept(SECOND, THIRD, FIRST)  # what comes back goes at the end

    def test_a_cut_off_answer_is_still_said_on_a_busy_next_day(self):
        self.type(FIRST)
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.now = "2026-12-27T21:00"
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        self.assertRegex(self.type("/journal hoy sí")["systemMessage"], "put it back")

    def test_what_they_took_out_of_a_cut_off_answer_does_not_come_back_unasked(self):
        self.type(FIRST)
        self.answered()
        self.type(SECOND)  # its answer is cut off
        self.hand_writes(self.entries()[0], self.without(SECOND))
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        self.assertRegex(self.type(THIRD)["systemMessage"], "If you took that out, there is nothing to do")
        lock.unlink()
        self.answered()
        self.assertKept(FIRST, THIRD)

    def test_what_they_took_out_stays_out_after_a_busy_moment(self):
        for words in (FIRST, SECOND):
            self.type(words)
            self.answered()
        lock = self.home / ".claude" / "journal-words" / ".lock"
        self.hand_writes(self.entries()[0], self.without(SECOND))
        lock.write_text("", encoding="utf-8")
        self.type(THIRD)
        lock.unlink()
        self.assertNotIn("systemMessage", self.type("sí"), "they took it out: nothing was lost")
        self.answered()
        self.assertKept(FIRST, THIRD, "sí")

    def test_another_day_while_another_chat_is_saving(self):
        self.type(FIRST)
        self.answered()
        self.now = "2026-12-28T10:00"
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.write_text("", encoding="utf-8")
        said = self.type("arregla la hoja de cálculo del trabajo")
        self.assertIn("NOT put in the journal", said["hookSpecificOutput"]["additionalContext"])
        self.type("/journal hoy sí")
        lock.unlink()
        self.answered()
        self.assertEqual([quotes(text_of(p)) for p in self.entries()], [[FIRST], ["/journal hoy sí"]])

    def test_leaving_in_one_chat_while_the_other_answers(self):
        self.type(FIRST)
        self.session = "s-2"
        self.type("/journal la hoja de cálculo")
        self.session = "s-1"
        self.type(SECOND)
        self.session = "s-2"
        self.type("<task-notification>\nlisto\n</task-notification>")
        self.assertRegex(self.ask("leave"), "out of the journal")
        self.session = "s-1"
        self.answered()
        self.assertKept(FIRST, SECOND)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "folder permissions don't bind here")
    def test_leaving_after_a_save_that_failed_leaves_nothing_waiting(self):
        self.type("/journal")
        os.chmod(self.journals, 0o555)
        said = self.type("agrega a Esther Perel a mi panel")
        self.assertIn("waiting", said["hookSpecificOutput"]["additionalContext"])
        self.ask("leave")
        os.chmod(self.journals, 0o755)
        self.answered()
        self.assertEqual(self.entries(), [])

    def test_the_persons_own_vault_is_away(self):
        (self.home / ".claude" / ".ai-brain-starter-vault").write_text(str(self.tmp / "disco" / "Notas") + "\n", encoding="utf-8")
        self.journals.rmdir()  # this chat is in a team's vault, which has no journal
        self.assertRegex(self.type(FIRST).get("systemMessage", ""), "can't be reached")
        self.assertFalse(self.journals.exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no such file here")
    def test_a_file_that_never_answers_does_not_hold_up_the_words(self):
        os.mkfifo(self.journals / "Atascado.md")  # reads like a note that is only in the cloud: for ever
        self.type(FIRST)
        used = next(p for p in self.entries() if p.name != "Atascado.md")
        self.assertEqual(quotes(text_of(used)), [FIRST])
        self.answered()
        used.unlink()
        os.mkfifo(used)
        os.unlink(self.journals / "Atascado.md")
        self.type(SECOND)  # the entry in use is gone, and what is there can't be read
        self.assertIn("zorzal", self.remembered() + "".join(
            text_of(p) for p in self.entries()))

    def test_half_an_emoji_does_not_keep_the_rest_out(self):
        self.type("/journal hola \ud83d fin 🌱")
        self.assertKept("/journal hola \ufffd fin 🌱")

    def test_the_ai_goes_on_working_after_its_answer(self):
        self.type(FIRST)
        self.answered()
        self.type("<task-notification>\nlisto\n</task-notification>")
        self.ai_writes(self.entries()[0], "---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n")
        self.answered()
        self.assertKept(FIRST)
        self.ai_writes(self.entries()[0], self.without(FIRST))  # another Stop hook sent it back to work
        self.answered()
        self.assertKept(FIRST)

    def test_what_the_person_deletes_by_hand_stays_out(self):
        self.type(FIRST)
        self.type(SECOND)  # the window closed: no Stop
        self.hand_writes(self.entries()[0], self.without(SECOND))
        self.type(THIRD)
        self.answered()
        self.assertKept(FIRST, THIRD)

    def test_what_the_person_deletes_after_the_ai_edited_stays_out_too(self):
        self.type(FIRST)
        self.type(SECOND)
        self.ai_writes(self.entries()[0], self.entry() + "\nTexto de la IA.\n")
        self.hand_writes(self.entries()[0], self.without(SECOND))  # Esc, then by hand
        self.type(THIRD)
        self.answered()
        self.assertKept(FIRST, THIRD)

    def test_words_taken_out_in_one_chat_stay_out_in_the_other(self):
        self.type(FIRST)
        self.type(SECOND)  # this chat is still being answered
        self.session = "s-2"
        self.type("/journal quita lo del alquiler")
        self.ai_writes(self.entries()[0], self.without(SECOND))
        self.ask("accept")
        self.answered()
        self.session = "s-1"
        self.ai_writes(self.entries()[0], self.entry() + "\nMás texto.\n")
        self.type(THIRD)
        self.assertNotIn("alquiler.", self.entry())
        self.assertNotIn("zorzal", self.remembered())

    def test_the_working_copy_of_the_words_is_cleared(self):
        self.type(FIRST)
        self.session, self.now = "s-2", "2026-12-27T10:00"
        self.type("arregla la hoja de cálculo")
        self.answered()
        self.assertNotIn("mangos", self.remembered())

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "folder permissions don't bind here")
    def test_words_that_could_not_be_saved_go_in_from_any_chat_on_their_own_day(self):
        self.type(FIRST)
        self.answered()
        month = self.entries()[0].parent
        os.chmod(month, 0o555)
        self.type(SECOND)
        self.ask("accept")
        self.assertIn("zorzal", self.remembered(), "still waiting, not forgotten")
        self.assertRegex(self.answered().get("systemMessage", ""), "may not be in your journal")
        os.chmod(month, 0o755)
        self.session, self.now = "s-2", "2026-12-28T21:00"
        self.type("/journal otro día")
        self.assertEqual([quotes(text_of(p)) for p in self.entries()], [[FIRST, SECOND], ["/journal otro día"]])
        self.answered()
        self.assertNotIn("zorzal", self.remembered())

    def test_one_message_that_can_never_go_in_does_not_hold_up_the_rest(self):
        waiting = self.home / ".claude" / "journal-words" / "waiting"
        waiting.mkdir(parents=True)
        (self.journals / "November 2026").write_text("un archivo donde iría la carpeta", encoding="utf-8")
        (waiting / "1.json").write_text(json.dumps({"day": "2026-11-02", "at": "21:00", "words": ["vieja"], "cwd": str(self.vault)}),
                                        encoding="utf-8")
        self.type(FIRST)
        self.assertKept(FIRST)
        self.assertIn("vieja", self.remembered())

    def test_a_computer_that_cannot_remember_says_so(self):
        (self.home / ".claude" / "journal-words").write_text("no es una carpeta", encoding="utf-8")
        said = self.type(FIRST)
        self.assertKept(FIRST)
        self.assertRegex(said.get("systemMessage", ""), r"(?i)won't let the journal remember")

    def test_a_damaged_memory_does_not_stop_the_journal(self):
        self.type(FIRST)
        self.answered()
        for state in (self.home / ".claude" / "journal-words").glob("*.json"):
            state.write_text("{rot", encoding="utf-8")
        self.answered()
        self.type(SECOND)
        self.assertKept(FIRST, SECOND)

    def test_an_opening_message_that_cannot_be_read_is_handed_to_the_ai(self):
        said = self.opens()
        self.assertIn("add it to the entry yourself", said["hookSpecificOutput"]["additionalContext"])
        self.type(SECOND)
        self.assertKept(SECOND)

    def test_what_an_editor_adds_to_the_message_is_not_theirs(self):
        opened = "<ide_opened_file>The user opened /Users/x/notas.md in the IDE.</ide_opened_file>\n"
        self.type(opened + FIRST)
        self.type(opened + SECOND)
        self.assertKept(FIRST, SECOND)

    def test_a_journal_opened_by_the_ai_saves_only_the_message_it_is_answering(self):
        self.record(type="user", message={"role": "user", "content": "arregla la hoja de cálculo del trabajo"})
        self.record(type="user", message={"role": "user", "content":
                    "<command-message>rise</command-message>\n<command-name>/rise</command-name>\n<command-args>hoy me siento rara</command-args>"})
        self.record(type="user", isCompactSummary=True, message={"role": "user", "content": "This session is being continued"})
        self.opens(agent_id="a-1")  # a helper's own call opens nothing
        self.assertEqual(self.entries(), [])
        self.opens()
        self.assertKept("/rise hoy me siento rara")

    def test_leaving_never_says_done_when_the_message_is_still_there(self):
        self.type(FIRST)
        self.type("la hoja de cálculo")
        self.ai_writes(self.entries()[0], self.entry().replace("*21:10*\n> la hoja", "*Sobre el trabajo:*\n\n> la hoja"))
        self.assertRegex(self.ask("leave"), "out of the journal")
        self.assertKept(FIRST)
        self.type("/journal otra")
        self.answered()
        self.hand_writes(self.entries()[0], self.entry().replace("> /journal otra", "> /journal otra, cambiada"))
        self.type("<task-notification>\nlisto\n</task-notification>")
        self.assertRegex(self.ask("leave", fails=True), "Not done")

    def test_headings_that_only_look_like_the_section(self):
        self.hand_writes(self.journals / "Hoy.md", "---\ntype: journal\ncreationDate: 2026-12-26T09:00\n---\n\n## Contextual notes\nx\n\n"
                         "```\n## Panel\n```\n\nFin.\n")
        before = self.entry()
        self.type(FIRST)
        self.assertTrue(self.entry().startswith(before), "added after what was there, not inside it")
        self.assertKept(FIRST)

    @unittest.skipIf(os.name == "nt", "links need rights on Windows")
    def test_an_entry_that_is_a_link_stays_one(self):
        real = self.tmp / "real.md"
        self.hand_writes(real, "\ufeff---\ntype: journal\ncreationDate: 2026-12-26T09:00\n---\n\nHola.\n")
        (self.journals / "Hoy.md").symlink_to(real)
        self.type(FIRST)
        self.assertTrue((self.journals / "Hoy.md").is_symlink())
        self.assertEqual(quotes(text_of(real)), [FIRST])

    def test_two_messages_at_the_same_moment(self):
        env = {k: v for k, v in os.environ.items() if k != "VAULT_ROOT"}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), JOURNAL_WORDS_NOW=self.now)
        running = []
        for i in range(8):
            body = {"session_id": f"c-{i}", "cwd": str(self.vault), "hook_event_name": "UserPromptSubmit", "prompt": f"/journal voz {i}"}
            one = subprocess.Popen([sys.executable, str(HOOK)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
            one.stdin.write(json.dumps(body).encode("utf-8"))
            one.stdin.close()
            running.append(one)
        for one in running:
            one.stdout.read()
            one.stdout.close()
            self.assertEqual(one.wait(60), 0)
        self.assertEqual(sorted(quotes(self.entry())), [f"/journal voz {i}" for i in range(8)])

    def test_a_second_message_waits_for_the_first_to_be_written(self):
        lock = self.home / ".claude" / "journal-words" / ".lock"
        lock.parent.mkdir()
        lock.write_text("", encoding="utf-8")  # another chat's hook is writing now
        seen: list[int] = []

        def other_chat_finishes():
            seen.append(len(self.entries()))
            lock.unlink()

        timer = threading.Timer(1.5, other_chat_finishes)
        timer.start()
        self.type(FIRST)
        timer.join()
        self.assertEqual(seen, [0], "it wrote while another chat was writing")
        self.assertKept(FIRST)
        self.assertFalse(lock.exists())

    def test_the_ai_is_told_where_the_words_are(self):
        said = self.type(FIRST)["hookSpecificOutput"]
        self.assertEqual(said["hookEventName"], "UserPromptSubmit")
        self.assertIn(str(self.entries()[0]), said["additionalContext"])


class Wired(unittest.TestCase):
    """The hook only works where the installer puts it."""

    def test_registered_and_owned(self):
        hooks = json.loads((REPO / "hooks.json").read_text(encoding="utf-8"))
        hooks = hooks.get("hooks", hooks)

        def commands(event, matcher=None):
            return [h["command"] for g in hooks[event] if matcher is None or g.get("matcher") == matcher for h in g["hooks"]]

        self.assertTrue(any("keep-journal-words.py" in c for c in commands("UserPromptSubmit")))
        self.assertTrue(any("keep-journal-words.py" in c for c in commands("PreToolUse", "Skill")))
        for command in commands("UserPromptSubmit") + commands("PreToolUse", "Skill"):
            if "keep-journal-words.py" in command:  # a path here breaks on Windows, and on an apostrophe
                self.assertNotIn("VAULT_PATH", command)
        self.assertGreaterEqual((REPO / "scripts/install-hooks-user-level.py").read_text(encoding="utf-8").count("keep-journal-words.py"), 2)

    def test_the_instructions_say_it(self):
        skill = (REPO / "skills/daily-journal/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("before you answer it", skill)
        self.assertNotIn("regenerate the verbatim appendix", skill)
        self.assertNotIn("since the last save", skill)


if __name__ == "__main__":
    unittest.main(verbosity=1)
