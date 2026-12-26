#!/usr/bin/env python3
"""Every message typed while journaling goes into the entry before the AI answers.

UserPromptSubmit: from `/journal` on, adds the message, exactly as typed, to today's
entry. PreToolUse (Skill): the same for a journal that opened without the command.
The turn's end is checked by coach-auto-prescribe-on-journal.py, the Stop hook a
journal already has. How it works: hooks/_lib/journal_words.py.

If a save fails, the person is told on screen and the AI is told to say it too. This
hook never blocks a message and never answers a permission question.

The AI runs three commands itself (it is told how in the note this hook adds):
  keep-journal-words.py accept --session ID   words were taken out because they asked
  keep-journal-words.py leave  --session ID   the last message was not for the journal
  keep-journal-words.py join   --session ID   they are journaling after all, from their last message on
"""
from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent / "_lib"))

QUIET = {"continue": True, "suppressOutput": True}


def option(name: str) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv[:-1] else None


def note(result: dict, session: str) -> dict:
    """What the person sees (only when a save failed) and what the AI is told."""
    out: dict = {}
    if result["error"]:
        copy = ("A copy is kept on this computer and goes in as soon as the entry can be written." if result["copy"]
                else "There is no other copy: keep this window open, or copy your words somewhere safe.")
        copia = ("Queda una copia en este computador y entra apenas se pueda escribir la entrada." if result["copy"]
                 else "No hay otra copia: deja esta ventana abierta o copia tus palabras en otro lado.")
        out["systemMessage"] = (f"Your last message is NOT in your journal yet ({result['error']}). {copy}\n"
                                f"Tu último mensaje todavía NO está en tu diario. {copia}")
        told = (f"[journal words] NOT SAVED: {result['error']}. Tell them so plainly, first thing in your answer, in "
                f"their language, and never say «saved». {copy} If you can fix the cause, do.")
    elif result["path"] is None:
        told = ("[journal words] The journal is open. Their messages go into today's entry by themselves, as they "
                "type them; there is no entry yet.")
    else:
        told = f"[journal words] Their message is already in the entry, exactly as typed: {result['path']}"
        if result["first"]:
            me = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))}"
            told += (
                "\nEvery message goes in this way, before you answer it, so the section with their words is not yours to "
                "write: add everything else around it with small edits to this file, never by writing the whole file "
                "again. If the entry holds only that section, you are starting it, not resuming a day: complete its "
                "frontmatter and body here, and rename it if their filename rule asks for a title."
                f"\nIf they ask for words to be taken out, take them out, then run: {me} accept --session {shlex.quote(session)}"
                f"\nIf a message is not for the journal (setting up their panel, changing a journal setting, or other work they moved on "
                f"to), run: {me} leave --session {shlex.quote(session)}\nIf they then journal in this chat without the command, run "
                f"the same with join.")
    if result["skipped"]:
        told += f"\n{result['skipped']} __SKIP line(s) were left out. Confirm each one as the journal's instructions say."
    out["told"] = told
    return out


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in ("accept", "leave", "join"):
        import journal_words
        try:
            print(getattr(journal_words, sys.argv[1])(option("--session") or ""))
        except (journal_words.NotSaved, OSError) as why:
            print(f"Not done: {why}. Tell them plainly.")
            return 1
        return 0
    try:
        event = json.load(sys.stdin)
    except ValueError:
        print(json.dumps(QUIET))
        return 0
    name, session = event.get("hook_event_name", ""), str(event.get("session_id") or "")
    opening = name == "PreToolUse"
    result = None
    if session:
        try:
            import journal_words as words
            if not opening:
                result = words.keep(session, str(event.get("prompt") or ""), event.get("cwd"), option("--vault"),
                                    transcript=event.get("transcript_path"))
            elif words.opens_journal(event.get("tool_input") or {}):
                before = words.load(session)
                if before is None or before.get("left"):  # typed `/journal`: that message is already in
                    result = words.keep(session, words.last_prompt(event.get("transcript_path")), event.get("cwd"),
                                        option("--vault"), opening=True, transcript=event.get("transcript_path"))
        except Exception as why:  # noqa: BLE001 - a bug here must be said, not swallowed
            result = {"error": f"{type(why).__name__}: {why}", "copy": False, "path": None, "first": False, "skipped": 0}
            try:
                import journal_words as words
                if not (words.starts(str(event.get("prompt") or "")) or words.load(session)):
                    result = None
            except Exception:  # noqa: BLE001
                result = None
    if result is None:
        print(json.dumps(QUIET))
        return 0
    out = note(result, session)
    answer = {"continue": True, "hookSpecificOutput": {"hookEventName": name, "additionalContext": out["told"]}}
    if out.get("systemMessage"):
        answer["systemMessage"] = out["systemMessage"]
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
