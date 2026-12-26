#!/usr/bin/env python3
"""Every message typed while journaling goes into the entry before the AI answers.

UserPromptSubmit: from `/journal` on, adds the message, exactly as typed, to today's
entry. PreToolUse (Skill): the same for a journal that opened without the command.
The turn's end is checked by coach-auto-prescribe-on-journal.py, the Stop hook a
journal already has. How it works: hooks/_lib/journal_words.py.

If a save fails, the person is told on screen and the AI is told to say it too. This
hook never blocks a message and never answers a permission question.

The AI runs four commands itself (the notes this hook adds say when):
  keep-journal-words.py accept  --session ID   words were taken out because they asked
  keep-journal-words.py restore --session ID   put back what went missing in an answer that never ended
  keep-journal-words.py leave   --session ID   the last message was not for the journal
  keep-journal-words.py join    --session ID   they are journaling after all, from their last message on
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


def note(result: dict, session: str) -> tuple[str, str | None]:
    """What the AI is told, and what the person sees (only when something went wrong)."""
    me = f"{shlex.quote(sys.executable)} {shlex.quote(str(Path(__file__).resolve()))}"
    who = f"--session {shlex.quote(session)}"
    shown = []
    if result["paused"]:
        told = ("[journal words] They journaled in this chat on another day, so this message was NOT put in the journal. "
                f"If it is for the journal, first run: {me} join {who}")
    elif result["error"]:
        copy = ("A copy is kept on this computer and goes in as soon as the entry can be written." if result["copy"]
                else "There is no other copy: keep this window open, or copy your words somewhere safe.")
        copia = ("Queda una copia en este computador y entra apenas se pueda escribir la entrada." if result["copy"]
                 else "No hay otra copia: deja esta ventana abierta o copia tus palabras en otro lado.")
        shown.append(
                 f"Your last message is NOT in your journal yet ({result['error']}). {copy}\n"
                 f"Tu último mensaje todavía NO está en tu diario. {copia}")
        told = (f"[journal words] NOT SAVED: {result['error']}. Tell them so plainly, first thing in your answer, in "
                f"their language, and never say «saved». {copy} If you can fix the cause, do.")
        if result["copy"]:
            told += f" If they take the message back, delete that copy: {result['copy']}"
    elif result["unread"]:
        told = ("[journal words] The journal is open, but the message that opened it could not be read here: add it to the "
                "entry yourself now, exactly as typed. Every message after it goes in by itself.")
    elif result["path"] is None and not result["lost"]:
        told = ("[journal words] The journal is open. Their messages go into today's entry by themselves, as they "
                "type them; there is no entry yet.")
    elif result["path"] is None:
        told = "[journal words]"
    else:
        told = f"[journal words] Their message is already in the entry, exactly as typed: {result['path']}"
        if result["first"]:
            told += (
                "\nEvery message goes in this way, before you answer it, so the section with their words is not yours to "
                "write or rename: add everything else around it with small edits to this file, never by writing the whole file "
                "again. If the entry holds only that section, you are starting it, not resuming a day: complete its "
                "frontmatter and body here, and rename it if their filename rule asks for a title.")
        told += (f"\nThey asked for words to be taken out? Take them out, then run: {me} accept {who}"
                 f"\nNot for the journal (setting up their panel, a journal setting, other work)? Run: {me} leave {who} "
                 "(and the same with join if they come back to it without the command).")
    if result["lost"]:
        one, n = len(result["lost"]) == 1, len(result["lost"])
        starts = [" ".join(words.split()) for words in result["lost"]]
        which = ", ".join(f"«{words[:40]}{'…' if len(words) > 40 else ''}»" for words in starts)
        shown.append(
            ("One of your earlier messages is" if one else f"{n} of your earlier messages are")
            + f" no longer in the journal entry: {which}. If you took that out, there is nothing to do. If you didn't, say "
            + ("«put it back».\n" if one else "«put them back».\n")
            + ("Uno de tus mensajes anteriores ya no está" if one else f"{n} de tus mensajes anteriores ya no están")
            + f" en la entrada del diario: {which}. Si fuiste tú, no tienes que hacer nada. Si no, di "
            + ("«ponlo otra vez»." if one else "«ponlos otra vez»."))
        told += (f"\n{n} earlier message(s) of theirs are no longer in an entry ({which}), and an answer was cut off, so nobody "
                 "can tell whether they took them out. They were told on screen. Don't put anything back by yourself: wait until "
                 f"they ask, then run: {me} restore {who} (it puts back all of them; take out again any they don't want, then accept)")
    if result["forgets"]:
        shown.append(
                 f"This computer won't let the journal remember this chat ({result['forgets']}), so your next messages are "
                 "saved by the AI and not at once.\nEste computador no deja que el diario recuerde este chat, así que tus "
                 "próximos mensajes los guarda la IA y no al instante.")
        told += "\nFrom the next message on there may be no such note: then add each message yourself, before you answer it."
    if result["skipped"]:
        told += f"\n{result['skipped']} __SKIP line(s) were left out. Confirm each one as the journal's instructions say."
    return told, "\n\n".join(shown) or None


def command(name: str, session: str) -> int:
    import journal_words
    try:
        print(getattr(journal_words, name)(session))
    except (journal_words.NotSaved, OSError, ValueError) as why:
        print(f"Not done: {why}")
        return 1
    return 0


def main() -> int:
    if len(sys.argv) > 1:
        session = sys.argv[sys.argv.index("--session") + 1] if "--session" in sys.argv[:-1] else ""
        if sys.argv[1] in ("accept", "restore", "leave", "join") and session:
            return command(sys.argv[1], session)
        print(__doc__)
        return 1
    try:
        event = json.load(sys.stdin)
        name, session = event.get("hook_event_name", ""), str(event.get("session_id") or "")
    except (ValueError, AttributeError):
        print(json.dumps(QUIET))
        return 0
    result = None
    if session and not event.get("agent_id"):  # a helper's own calls are not the person's chat
        prompt, transcript = str(event.get("prompt") or ""), event.get("transcript_path")
        journaling = False
        try:
            import journal_words as words
            if name == "UserPromptSubmit":
                journaling = words.starts(prompt) or words.load(session) is not None
                result = words.keep(session, prompt, event.get("cwd"), transcript)
            elif name == "PreToolUse" and words.opens_journal(event.get("tool_input") or {}):
                journaling = True
                before = words.load(session)
                if before is None or before.get("left"):  # typed `/journal`: that message is already in
                    result = words.keep(session, words.last_prompt(transcript), event.get("cwd"), transcript, opening=True)
        except Exception as why:  # noqa: BLE001 - a bug here must be said, not swallowed
            if journaling:
                result = {"error": f"{type(why).__name__}: {why}", "copy": None, "path": None, "first": False,
                          "skipped": 0, "paused": False, "unread": False, "forgets": None, "lost": []}
    if result is None:
        print(json.dumps(QUIET))
        return 0
    told, shown = note(result, session)
    answer = {"continue": True, "hookSpecificOutput": {"hookEventName": name, "additionalContext": told}}
    if shown:
        answer["systemMessage"] = shown
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
