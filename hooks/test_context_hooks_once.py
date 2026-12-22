#!/usr/bin/env python3
"""The prompt hooks add each block once per session (tickets#8403).

THE DEFECT. The four prompt-context hooks (vault-context.py,
inject-love-language-context.py, inject-meeting-workflow-on-trigger.py and
inject-best-of-best-on-consulting.py) added their block again on every prompt
that matched, though the same block was already in the conversation. Measured on
12 real sessions (sizes and hashes only): the same 3,246-character priorities
block landed up to 15 times in one session; the meeting rule is up to 16,000
characters each time.

THE CONTRACT. Each block lands the first time a prompt needs it; a later matching
prompt in the same session gets only a one-line pointer to it; it lands again when
the file behind it changes, in another session, and once after a compaction
(pre-compact-context.py forgets what the session was given).

Runs the real hooks as Claude Code does, with a made-up vault in a sandbox HOME.
Run: python3 hooks/test_context_hooks_once.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HOOKS = Path(__file__).resolve().parent
VAULT_CONTEXT = HOOKS / "vault-context.py"
LOVE_LANGUAGE = HOOKS / "inject-love-language-context.py"
PRE_COMPACT = HOOKS / "pre-compact-context.py"
MEETING = HOOKS / "inject-meeting-workflow-on-trigger.py"
CONSULTING = HOOKS / "inject-best-of-best-on-consulting.py"

failures = []


def check(label: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"PASS  {label}")
    else:
        print(f"FAIL  {label}{(' - ' + detail) if detail else ''}")
        failures.append(label)


def run(hook: Path, payload: dict, home: Path, cwd: Path) -> str:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home),
               VAULT_CONTEXT_SIGNALS_FILE=str(home / "none.json"))
    for name in ("VAULT_ROOT", "SESSION_ECHO_BYPASS", "LOVE_LANGUAGE_HOOK_DISABLE", "CRM_DIR_NAME",
                 "MEETING_WORKFLOW_BYPASS"):
        env.pop(name, None)
    done = subprocess.run(
        [sys.executable, str(hook)], input=json.dumps(payload), capture_output=True, text=True,
        env=env, cwd=str(cwd), encoding="utf-8", errors="replace", timeout=60,
    )
    return done.stdout


def context(stdout: str) -> str:
    if not stdout.strip():
        return ""
    try:
        return json.loads(stdout)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError, TypeError):
        return ""


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp) / "home"
    vault = Path(tmp) / "Brain"
    meta = vault / "⚙️ Meta"
    meta.mkdir(parents=True)
    home.mkdir()
    priorities = meta / "Current Priorities.md"
    priorities.write_text("- MADE-UP PRIORITY ONE\n", encoding="utf-8")
    (meta / "Open Loops.md").write_text("- MADE-UP LOOP\n", encoding="utf-8")
    ask = "what should i prioritize this week"

    def vc(session: str) -> str:
        return context(run(VAULT_CONTEXT, {"cwd": str(vault), "prompt": ask, "session_id": session}, home, vault))

    first = vc("s-1")
    check("vault-context: the first matching prompt gets both files",
          "MADE-UP PRIORITY ONE" in first and "MADE-UP LOOP" in first, first[:300])
    again = vc("s-1")
    check("vault-context: the same session's next matching prompt does not get them again",
          "MADE-UP PRIORITY ONE" not in again and "MADE-UP LOOP" not in again, again[:300])
    check("vault-context: it is told they are already in the conversation",
          "Already in this conversation" in again and "Current Priorities.md" in again, again[:300])
    check("vault-context: another session gets them", "MADE-UP PRIORITY ONE" in vc("s-2"))

    priorities.write_text("- MADE-UP PRIORITY TWO\n", encoding="utf-8")
    changed = vc("s-1")
    check("vault-context: a changed file lands again, alone",
          "MADE-UP PRIORITY TWO" in changed and "MADE-UP LOOP" not in changed, changed[:300])

    run(PRE_COMPACT, {"session_id": "s-1", "hook_event_name": "PreCompact", "trigger": "auto"}, home, vault)
    after = vc("s-1")
    check("vault-context: after a compaction both files land once more",
          "MADE-UP PRIORITY TWO" in after and "MADE-UP LOOP" in after, after[:300])
    check("vault-context: and then not again", "MADE-UP LOOP" not in vc("s-1"))

    # A file longer than the 4,000-character cut: an edit past the cut is a change too.
    long_head = "- MADE-UP LONG PRIORITY\n" + "x" * 4100 + "\n"
    priorities.write_text(long_head + "- MADE-UP TAIL ONE\n", encoding="utf-8")
    check("vault-context: a file past the cut lands cut short", "MADE-UP LONG PRIORITY" in vc("s-4"))
    check("vault-context: and is named, not added, while unchanged", "MADE-UP LONG PRIORITY" not in vc("s-4"))
    priorities.write_text(long_head + "- MADE-UP TAIL TWO\n", encoding="utf-8")
    past_cut = vc("s-4")
    check("vault-context: an edit past the cut lands it again", "MADE-UP LONG PRIORITY" in past_cut, past_cut[:300])

    quiet = context(run(VAULT_CONTEXT, {"cwd": str(vault), "prompt": "fix the date parser", "session_id": "s-3"},
                        home, vault))
    check("vault-context: a prompt that does not match stays quiet", quiet == "", quiet[:200])
    no_session = context(run(VAULT_CONTEXT, {"cwd": str(vault), "prompt": ask}, home, vault))
    no_session_again = context(run(VAULT_CONTEXT, {"cwd": str(vault), "prompt": ask}, home, vault))
    check("vault-context: with no session id it adds the files every time, as before",
          "MADE-UP LOOP" in no_session and "MADE-UP LOOP" in no_session_again)

    compact_out = run(PRE_COMPACT, {"session_id": "s-1"}, home, vault)
    check("pre-compact: says nothing", json.loads(compact_out) == {"continue": True, "suppressOutput": True},
          compact_out[:200])

    crm = vault / "👤 CRM"
    crm.mkdir()
    card = crm / "Zorbelle Quintavane.md"
    card.write_text("# Zorbelle Quintavane\n\n## [[5 Love Languages]]\n- MADE-UP QUALITY TIME\n\n## Notes\n- x\n",
                    encoding="utf-8")

    def ll(session: str) -> str:
        return context(run(LOVE_LANGUAGE, {"prompt": "draft a note to Zorbelle Quintavane", "session_id": session},
                           home, vault))

    first = ll("p-1")
    check("love-language: the first prompt naming someone gets their section", "MADE-UP QUALITY TIME" in first,
          first[:300])
    again = ll("p-1")
    check("love-language: the same session's next prompt does not get it again",
          "MADE-UP QUALITY TIME" not in again and "Already in this conversation" in again, again[:300])
    check("love-language: the pointer names the card, for a conversation rewound to before it",
          "Zorbelle Quintavane.md" in again, again[:300])
    card.write_text("# Zorbelle Quintavane\n\n## [[5 Love Languages]]\n- MADE-UP GIFTS\n", encoding="utf-8")
    later = os.stat(card).st_mtime + 5
    os.utime(card, (later, later))
    check("love-language: a changed card lands again", "MADE-UP GIFTS" in ll("p-1"))
    run(PRE_COMPACT, {"session_id": "p-1"}, home, vault)
    check("love-language: after a compaction it lands once more", "MADE-UP GIFTS" in ll("p-1"))

    # The kit's own example card, copied for a real person: its title has no brackets.
    example = (HOOKS.parent / "templates" / "CRM-examples" / "example-author-maintainer.md").read_text(encoding="utf-8")
    copied = crm / "Lucía Ñandú.md"

    def lucia(text: str, step: int) -> str:
        copied.write_text(text, encoding="utf-8")
        os.utime(copied, (later + 5 * step, later + 5 * step))
        return context(run(LOVE_LANGUAGE, {"prompt": "Escríbele a Lucía Ñandú", "session_id": f"p-3{step}"}, home, vault))

    filled = lucia(example.replace("- Quality time — 35%", "- Quality time — 60%"), 1)
    check("love-language: a card copied from the kit's example works once it is filled in",
          "Quality time — 60%" in filled and "How this card auto-populates" not in filled, filled[:300])
    untouched = lucia(example, 2)
    check("love-language: the example's own numbers never pass for a person's", untouched == "", untouched[:300])
    book = "# Lucía Ñandú\n\n## Books\n* 5 Love Languages\n\n## 5 Love Languages book club\n- Tuesdays\n\n"
    both = lucia(book + "## [[5 Love Languages]]\n- MADE-UP WORDS\n\n## Gifts that fit the 5 Love Languages\n- x\n", 3)
    check("love-language: the book of that name does not hide the section",
          "MADE-UP WORDS" in both and "Tuesdays" not in both and "Gifts that fit" not in both, both[:300])
    check("love-language: nor count as one", lucia(book, 4) == "")

    # A session in a worktree checkout of the vault reads the vault's own cards, not the checkout's older copy.
    checkout = vault / ".claude" / "worktrees" / "t8403"
    (checkout / "👤 CRM").mkdir(parents=True)
    (checkout / "👤 CRM" / card.name).write_text(
        "# Zorbelle Quintavane\n\n## [[5 Love Languages]]\n- MADE-UP STALE COPY\n", encoding="utf-8")
    in_checkout = context(run(LOVE_LANGUAGE, {"prompt": "draft a note to Zorbelle Quintavane", "session_id": "p-2"},
                              home, checkout))
    check("love-language: a worktree session gets the vault's card",
          "MADE-UP GIFTS" in in_checkout and "MADE-UP STALE COPY" not in in_checkout, in_checkout[:300])

    rule = meta / "rules" / "meeting-workflow.md"
    rule.parent.mkdir()
    rule.write_text("# Meeting workflow\n\n1. MADE-UP MEETING STEP\n", encoding="utf-8")

    def mw(session: str | None) -> str:
        payload = {"prompt": "I just had a meeting with the design team", "cwd": str(vault)}
        if session:
            payload["session_id"] = session
        return context(run(MEETING, payload, home, vault))

    first = mw("m-1")
    check("meeting-workflow: the first trigger gets the rule", "MADE-UP MEETING STEP" in first, first[:300])
    again = mw("m-1")
    check("meeting-workflow: the same session's next trigger still says to run the cascade, without the rule",
          "MADE-UP MEETING STEP" not in again and "Run the FULL cascade" in again, again[:300])
    check("meeting-workflow: the pointer names the rule's file", str(rule) in again, again[:300])
    check("meeting-workflow: another session gets the rule", "MADE-UP MEETING STEP" in mw("m-2"))
    rule.write_text("# Meeting workflow\n\n1. MADE-UP CHANGED STEP\n", encoding="utf-8")
    check("meeting-workflow: a changed rule lands again", "MADE-UP CHANGED STEP" in mw("m-1"))
    run(PRE_COMPACT, {"session_id": "m-1"}, home, vault)
    check("meeting-workflow: after a compaction it lands once more", "MADE-UP CHANGED STEP" in mw("m-1"))
    check("meeting-workflow: with no session id it lands every time, as before",
          "MADE-UP CHANGED STEP" in mw(None) and "MADE-UP CHANGED STEP" in mw(None))

    # A rule longer than the 16,000-character cut: the pointer says to read it whole, and an edit past the cut is a
    # change too.
    long_rule = "# Meeting workflow\n\n1. MADE-UP LONG STEP\n" + "- filler line\n" * 1300
    rule.write_text(long_rule + "99. MADE-UP LAST STEP ONE\n", encoding="utf-8")
    cut = mw("m-3")
    check("meeting-workflow: a rule past the cut lands cut short, saying so",
          "MADE-UP LONG STEP" in cut and "TRUNCATED" in cut, cut[:300])
    cut_again = mw("m-3")
    check("meeting-workflow: its pointer says to read the whole file before the cascade",
          "MADE-UP LONG STEP" not in cut_again and "read the full file" in cut_again, cut_again[:300])
    rule.write_text(long_rule + "99. MADE-UP LAST STEP TWO\n", encoding="utf-8")
    past_cut = mw("m-3")
    check("meeting-workflow: an edit past the cut lands it again", "MADE-UP LONG STEP" in past_cut, past_cut[:300])

    # No rule file anywhere: the built-in summary lands once, then a pointer to it.
    rule.unlink()
    fallback = mw("m-4")
    check("meeting-workflow: with no rule file the built-in summary lands",
          "meeting-workflow fallback" in fallback, fallback[:300])
    fallback_again = mw("m-4")
    check("meeting-workflow: then a pointer to the summary that still says to run the cascade",
          "meeting-workflow fallback" not in fallback_again and "built-in meeting-workflow summary" in fallback_again
          and "Run the FULL cascade" in fallback_again, fallback_again[:300])

    def bob(session: str | None) -> str:
        payload = {"prompt": "help me set the pricing for this consulting offer"}
        if session:
            payload["session_id"] = session
        return context(run(CONSULTING, payload, home, vault))

    first = bob("c-1")
    check("best-of-best: the first consulting prompt gets the rule", "Banned closes" in first, first[:200])
    again = bob("c-1")
    check("best-of-best: the same session's next one gets a one-line reminder",
          "Banned closes" not in again and "Still in force" in again, again[:200])
    check("best-of-best: another session gets the rule", "Banned closes" in bob("c-2"))
    run(PRE_COMPACT, {"session_id": "c-1"}, home, vault)
    check("best-of-best: after a compaction it lands once more", "Banned closes" in bob("c-1"))
    check("best-of-best: with no session id it lands every time, as before",
          "Banned closes" in bob(None) and "Banned closes" in bob(None))
    quiet = context(run(CONSULTING, {"prompt": "fix the date parser", "session_id": "c-3"}, home, vault))
    check("best-of-best: a prompt that does not match stays quiet", quiet == "", quiet[:200])

if failures:
    print(f"\n{len(failures)} failure(s)")
    sys.exit(1)
print("\nall context-hooks-once checks passed")
