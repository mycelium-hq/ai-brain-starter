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
import unittest
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

REPO = Path(__file__).resolve().parent.parent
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

    def _clean(self) -> None:
        for p in [self.tmp, *self.tmp.rglob("*")]:
            if p.is_dir():
                os.chmod(p, 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- Claude Code's side -------------------------------------------------
    def _run(self, script: Path, payload: dict, *args: str) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in ("VAULT_ROOT", "COACH_AUTO_PRESCRIBE_BYPASS")}
        env.update(HOME=str(self.home), USERPROFILE=str(self.home), JOURNAL_WORDS_NOW=self.now)
        body = {"session_id": self.session, "cwd": str(self.vault), **payload}
        done = subprocess.run([sys.executable, str(script), *args], input=json.dumps(body).encode("utf-8"),
                              capture_output=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        out = done.stdout.decode("utf-8").strip()
        return json.loads(out) if out.startswith("{") else {"text": out}

    def type(self, prompt: str, **more) -> dict:
        return self._run(HOOK, {"hook_event_name": "UserPromptSubmit", "prompt": prompt, **more})

    def answered(self) -> dict:
        return self._run(STOP_HOOK, {"hook_event_name": "Stop"})

    def ask(self, *args: str) -> str:
        return self._run(HOOK, {}, *args, "--session", self.session).get("text", "")

    # -- the vault's side ---------------------------------------------------
    def entries(self) -> list[Path]:
        return sorted(self.journals.rglob("*.md"))

    def entry(self) -> str:
        found = self.entries()
        self.assertEqual(len(found), 1, f"one entry a day, found {[p.name for p in found]}")
        with open(found[0], encoding="utf-8", newline="") as f:
            return f.read()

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
        path.write_text("---\ntype: journal\ncreationDate: 2026-12-26T21:10\nfloor: Fear\nentry_status: enriched\n---\n\n"
                        "## Journal — Lucía's voice\nUn día de mercado.\n\n### My responses to the panel (verbatim, every message I typed "
                        "back in this session)\n\n*Al empezar:*\n> Hoy fui al mercado con Marta.\n\n---\n\n## Panel dialogue\nUna voz.\n",
                        encoding="utf-8")
        self.answered()
        self.assertKept(FIRST, SECOND)
        self.assertIn("Un día de mercado.", self.entry())
        self.assertIn("floor: Fear", self.entry())
        self.assertLess(self.entry().index("> /daily-journal"), self.entry().index("## Panel dialogue"))

    def test_the_ai_leaves_the_words_out_and_the_app_dies_before_the_turn_ends(self):
        self.type(FIRST)
        self.entries()[0].write_text("---\ntype: journal\ncreationDate: 2026-12-26T21:10\n---\n\nTexto.\n", encoding="utf-8")
        self.type(SECOND)  # no Stop in between
        self.assertKept(FIRST, SECOND)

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
        self.type(THIRD)
        self.answered()
        self.assertKept(FIRST, "(lo quité)", THIRD)

    def test_the_person_asks_for_words_to_be_taken_out(self):
        self.type(FIRST)
        self.type(SECOND)
        self.answered()
        self.type("quita lo del alquiler")
        path = self.entries()[0]
        path.write_text(self.entry().replace("\n".join(("> " + x) for x in SECOND.split("\n")) + "\n", ""), encoding="utf-8")
        self.ask("accept")
        self.answered()
        self.assertNotIn("alquiler.", self.entry())
        self.assertNotIn("zorzal", "".join(p.read_text(encoding="utf-8") for p in self.home.rglob("*") if p.is_file()))

    def test_a_skip_line_is_never_written_anywhere(self):
        self.type(FIRST)
        said = self.type("una cosa\n__SKIP el secreto gorrión-77\notra cosa")
        self.assertKept(FIRST, "una cosa\notra cosa")
        self.type("  __SKIP solo esto gorrión-77")
        self.assertKept(FIRST, "una cosa\notra cosa")
        self.assertIn("__SKIP", json.dumps(said))
        for p in self.tmp.rglob("*"):
            if p.is_file():
                self.assertNotIn("gorrión-77", p.read_text(encoding="utf-8"), p)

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
        log = self.tmp / "log.jsonl"
        log.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in (
            {"type": "user", "message": {"role": "user", "content": "quiero escribir en mi diario: " + SECOND}},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "name": "Read"}]}},
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]}},
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": "nota de la app"}},
        )) + "\n", encoding="utf-8")
        out = self._run(HOOK, {"hook_event_name": "PreToolUse", "tool_name": "Skill",
                               "tool_input": {"skill": "daily-journal"}, "transcript_path": str(log)})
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

    def test_the_next_evening_in_the_same_chat_is_a_new_entry(self):
        self.type(FIRST)
        self.answered()
        self.now = "2026-12-27T21:00"
        self.type(SECOND)
        self.assertEqual([quotes(p.read_text(encoding="utf-8")) for p in self.entries()], [[FIRST], [SECOND]])

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "folder permissions don't bind here")
    def test_a_save_that_fails_is_said_plainly_and_nothing_is_lost(self):
        self.type(FIRST)
        month = self.entries()[0].parent
        os.chmod(self.entries()[0], 0o444)
        os.chmod(month, 0o555)
        said = self.type(SECOND)
        self.assertRegex(said.get("systemMessage", ""), r"(?i)not in your journal")
        self.assertRegex(said.get("systemMessage", ""), r"(?i)no está")
        self.assertIn("tell them", said["hookSpecificOutput"]["additionalContext"].lower())
        os.chmod(month, 0o755)
        os.chmod(self.entries()[0], 0o644)
        self.type(THIRD)
        self.assertKept(FIRST, SECOND, THIRD)

    def test_no_notes_folder_is_said_plainly(self):
        self.vault = self.tmp / "elsewhere"
        self.vault.mkdir()
        said = self._run(HOOK, {"hook_event_name": "UserPromptSubmit", "prompt": FIRST}, "--vault", str(self.home))
        self.assertRegex(said.get("systemMessage", ""), r"(?i)not in your journal")
        self.assertEqual([p.name for p in self.home.iterdir()], [".claude"], "no journal made in the home folder")

    def test_a_chat_opened_somewhere_else_finds_the_vault_setup_recorded(self):
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self._run(HOOK, {"hook_event_name": "UserPromptSubmit", "prompt": FIRST, "cwd": str(elsewhere)}, "--vault", str(self.vault))
        self.assertKept(FIRST)

    def test_panel_setup_first_and_the_journal_after(self):
        log = self.tmp / "log.jsonl"
        self.type("/journal agrega a Esther Perel a mi panel", transcript_path=str(log))
        self.ask("leave")
        self.answered()
        self.assertEqual(self.entries(), [])
        self.type(SECOND, transcript_path=str(log))
        log.write_text(json.dumps({"type": "user", "message": {"role": "user", "content": SECOND}}) + "\n", encoding="utf-8")
        self.ask("join")
        self.type(THIRD, transcript_path=str(log))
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
        self.assertEqual(phone.read_text(encoding="utf-8"), text)
        self.assertEqual([quotes(p.read_text(encoding="utf-8")) for p in self.entries() if p != phone], [[FIRST]])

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
        self.assertGreaterEqual((REPO / "scripts/install-hooks-user-level.py").read_text(encoding="utf-8").count("keep-journal-words.py"), 2)

    def test_the_instructions_say_it(self):
        skill = (REPO / "skills/daily-journal/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("before you answer it", skill)
        self.assertNotIn("regenerate the verbatim appendix", skill)
        self.assertNotIn("since the last save", skill)


if __name__ == "__main__":
    unittest.main(verbosity=1)
