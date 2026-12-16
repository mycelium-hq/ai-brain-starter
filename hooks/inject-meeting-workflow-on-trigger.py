#!/usr/bin/env python3
"""
UserPromptSubmit hook: detect "I just had a meeting" (and bilingual / phrasing
variants), then inject the user's meeting-workflow.md rule as additionalContext
so the full post-meeting cascade fires automatically.

Pre-fix bug class: ARTIFACT-WITHOUT-AUTOMATION-WIRING. The rule existed in the
user's vault at `⚙️ Meta/rules/meeting-workflow.md` and README/POWER_TOOLS.md
promised "the rule fires" — but no hook surfaced the rule on the trigger
phrase. Claude had only a one-time SessionStart bullet to remember it. Users
reported "I said 'I just had a meeting' and nothing happened" — the cascade
silently no-op'd because the rule was never in context at the moment of need.

Pattern: inject-best-of-best-on-consulting.py + inject-love-language-context.py.
UserPromptSubmit -> regex prompt -> read vault rule -> inject additionalContext
-> exit 0 always (never block).

Vault root auto-detection (in order):
  1. VAULT_ROOT env var
  2. Walk up from cwd looking for `⚙️ Meta/Current Priorities.md`
     (canonical marker) or any `⚙️ Meta/` / `Meta/` folder
  3. Silent exit if not found

Rule file lookup order (first hit wins):
  1. <vault>/⚙️ Meta/rules/meeting-workflow.md (canonical, emoji folder)
  2. <vault>/Meta/rules/meeting-workflow.md (no-emoji fallback)
  3. ~/.claude/skills/ai-brain-starter/templates/rules/meeting-workflow.md
     (template fallback — only fires if the user never ran Phase 4)
  4. Embedded minimal summary (last-resort, keeps the cascade non-silent)

Bypass: set env var MEETING_WORKFLOW_BYPASS=1 (or include the literal token
in the prompt) to suppress the injection on a single prompt.

Wire into settings.json under hooks.UserPromptSubmit:
    {
      "type": "command",
      "command": "python3 ~/.claude/skills/ai-brain-starter/hooks/inject-meeting-workflow-on-trigger.py 2>/dev/null || echo '{\"continue\":true,\"suppressOutput\":true}'"
    }
"""
import json
import os
import re
import sys

# Windows consoles default to cp1252; this file carries non-ASCII (the "⚙️ Meta"
# rule path it echoes back, em-dashes in the injected header), and an
# unreconfigured stream raises UnicodeEncodeError mid-write
# (ai-brain-starter#313). json.dumps escapes the stdout payload, but a
# traceback or any stderr write of the resolved rule path does not.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")  # Python 3.7+
    except (AttributeError, ValueError):
        pass

import unicodedata
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
try:
    from _lib.session_echo import should_emit  # noqa: E402
except Exception:  # fail-open: without it every matching prompt gets the rule, as before
    def should_emit(key, payload, session_id):  # type: ignore
        return True

MAX_RULE_CHARS = 16000  # additionalContext budget is generous; covers the
# canonical template (4.8K) plus most customized rules (typically 8-12K
# once Phase 11 has folded in the user's tool stack + per-vault folder
# conventions). When this cap fires anyway, we prepend a prominent
# TRUNCATED flag so the model reads the file before running the cascade
# (the alternative — silently dropping the tail — buried late steps like
# Decision Log + CRM updates).
BYPASS_ENV = "MEETING_WORKFLOW_BYPASS"
BYPASS_TOKENS = ["MEETING_WORKFLOW_BYPASS=1", "ignore meeting workflow"]

# Trigger regexes. Each requires a temporal "just / done / ended / finished"
# anchor so generic mentions of "meeting" (future / past-week / planning) do
# NOT fire. English first, then Spanish — the public starter is bilingual.
#
# Modifier slot `(?:\w+\s+){0,4}` allows compound noun phrases — "discovery
# call", "kickoff meeting", "team sync", "my client interview" — without
# admitting cross-sentence false positives, because punctuation breaks \w+.

# Noun lists. Hyphens kept inside the compound-modifier slot (so "all-hands",
# "kick-off", "stand-up" survive as a single token). After strip_accents,
# "reunión" → "reunion", "sesión" → "sesion".
NOUN_EN = (
    r"meeting(?:s)?|call(?:s)?|sync(?:s)?|standup(?:s)?|stand-?up(?:s)?|"
    r"1[:\- ]on[:\- ]1|1[:\- ]1|one[:\- ]?on[:\- ]?one|"
    r"interview(?:s)?|huddle(?:s)?|conversation(?:s)?|chat(?:s)?|catch[\-\s]?up(?:s)?|"
    r"check[\-\s]?in(?:s)?|session(?:s)?|demo(?:s)?|kickoff(?:s)?|kick[\-\s]?off(?:s)?|"
    r"retro(?:s)?|retrospective(?:s)?|review(?:s)?|briefing(?:s)?|workshop(?:s)?|"
    r"offsite(?:s)?|alignment(?:s)?|all-?hands"
)
NOUN_ES = (
    r"reunion(?:es)?|llamada(?:s)?|sync(?:s)?|standup(?:s)?|stand-?up(?:s)?|"
    r"entrevista(?:s)?|conversacion(?:es)?|charla(?:s)?|junta(?:s)?|reu|"
    r"demo(?:s)?|kickoff(?:s)?|sesion(?:es)?|check[\-\s]?in(?:s)?|taller(?:es)?|"
    r"meeting(?:s)?|call(?:s)?"  # bilingual users mix EN/ES in the same sentence
)
# The Spanish nouns for the patterns with no «acabo de» in front, as NOUN_EN_CORE is for English: «esta sesión ya
# terminó», «la conversación ya terminó» and «trae las tareas de la sesión» are about a Claude Code session or a chat,
# not a meeting (tickets#2950). A sync or a check-in counts only with someone («el sync con Dana ya terminó»).
NOUN_ES_CORE = (
    r"reunion(?:es)?|llamada(?:s)?|sync(?:s)?(?=\s+con\b)|standup(?:s)?|stand-?up(?:s)?|"
    r"entrevista(?:s)?|junta(?:s)?|reu|demo(?:s)?|kickoff(?:s)?|check-?in(?:s)?(?=\s+con\b)|taller(?:es)?|"
    r"meeting(?:s)?|call(?:s)?"
)

# Determiner classes. Required after a "I just <verb>" anchor so verb-of-action
# usages (e.g. "I just had to call the bank") cannot match — no det between
# "had" and the noun → no fire. Modifier slot uses `[\w\-]+` so hyphenated
# compounds like "all-hands" / "kick-off" / "one-on-one" count as one token.
DET_EN = r"a|an|the|my|our|your|today'?s|that|this|some|another"
DET_ES = r"una|la|mi|nuestra|el|este|esa|esta|nuestro|otro|otra"
MOD = r"(?:[\w\-]+\s+){0,3}"  # 0-3 hyphen-aware adjective tokens

# Adverbs allowed between "is/was" and "done/over/finished". This is an
# ALLOW-list on purpose: a permissive `(?:\w+\s+){0,2}` slot admits NEGATION
# and hedges — "the meeting is not done yet", "the call is almost over",
# "is never over" — each of which fired the full cascade on a meeting that
# had NOT ended. Denylisting negations loses against an open set (not / never
# / almost / nearly / hardly / barely / n't / far from / nowhere near ...);
# enumerating the affirmative adverbs is bounded and cannot silently widen.
ADV_DONE = r"(?:finally|officially|now|all|totally|completely|basically|actually|thankfully|mercifully|already|just)"

# Core meeting nouns — the unambiguous subset. Used ONLY by the bare
# "finished|ended <det> <noun>" trigger, which carries no "just" anchor and so
# would otherwise fire on ordinary work talk ("finished the review of the
# contract", "ended the session"). The ambiguous nouns from NOUN_EN
# (review, session, chat, conversation, catch-up, check-in, alignment) are
# deliberately absent here; they still fire through every anchored pattern.
NOUN_EN_CORE = (
    r"meeting(?:s)?|call(?:s)?|sync(?:s)?|standup(?:s)?|stand-?up(?:s)?|"
    r"1[:\- ]on[:\- ]1|1[:\- ]1|one[:\- ]?on[:\- ]?one|"
    r"interview(?:s)?|huddle(?:s)?|kickoff(?:s)?|kick[\-\s]?off(?:s)?|"
    r"retro(?:s)?|retrospective(?:s)?|briefing(?:s)?|workshop(?:s)?|"
    r"offsite(?:s)?|demo(?:s)?|all-?hands"
)

# Nouns for the UNANCHORED completion patterns (no "I just" in front). Only
# the core nouns: "the session ended", "the review is done", "our chat is
# over" are everyday work talk, and fired the cascade with no meeting
# (tickets#2950). "sync" is also a data word: "the sync is finished" / "the
# sync's done" is usually a file, vault or calendar sync, not a meeting. In
# these patterns it only counts as a meeting when a person follows ("sync
# with Dana is done"). Anchored forms ("I just had a sync", "I just had a
# chat with Sam") still accept every noun. A check-in or a catch-up with
# someone is a meeting ("my check-in with Dana is over"); written as two
# words it is a verb ("check in with Dana when it is done"), so only the
# joined or hyphenated noun counts.
NOUN_EN_UNANCHORED = NOUN_EN_CORE.replace(r"sync(?:s)?|", r"sync(?:s)?(?=\s+with\b)|", 1) + (
    r"|check-?in(?:s)?(?=\s+with\b)|catch-?up(?:s)?(?=\s+with\b)"
)
assert NOUN_EN_UNANCHORED != NOUN_EN_CORE

# Modifier slot for the artifact patterns, where a possessive is common
# ("this morning's meeting", "Dana's call notes").
MOD_POSS = r"(?:[\w\-']+\s+){0,3}"
# What a meeting leaves behind. Transcripts, recordings and Granola notes
# only come from meetings; notes, action items and to-dos come from
# anything ("save notes", "file the to-dos", "process note"), so those need
# a meeting word next to them (tickets#2950).
ARTIFACT_MEETING = r"transcripts?|granola"
ARTIFACT_ANY = r"notes?|transcripts?|recordings?|granola|action\s+items?|to-?dos"
ARTIFACT_GENERIC = r"notes?|action\s+items?|to-?dos"
ARTIFACT_VERB = r"pull|process|file|save|capture|extract"

TRIGGERS_EN = [
    # "I just <verb> <det> [adj×0-3] <noun>" — the standard form.
    rf"\bi\s+just\s+(?:had|did|finished|wrapped(?:\s+up)?|got\s+out\s+of|came\s+out\s+of|ended|got\s+off)\s+"
    rf"(?:{DET_EN})\s+{MOD}({NOUN_EN})\b",
    # "Just <verb> <det> [adj×0-3] <noun>" — terse, no "I".
    rf"\bjust\s+(?:had|did|finished|wrapped(?:\s+up)?|got\s+out\s+of|came\s+out\s+of|ended|got\s+off)\s+"
    rf"(?:{DET_EN})\s+{MOD}({NOUN_EN})\b",
    # "<det> [adj×0-3] <noun> [with X×1-5] just (ended|wrapped|finished|is done)"
    rf"\b(?:{DET_EN})\s+{MOD}({NOUN_EN_UNANCHORED})\s+(?:with\s+(?:[\w\-]+\s+){{1,5}})?(?:just\s+)?"
    rf"(?:ended|wrapped(?:\s+up)?|finished|(?:is|was)\s+(?:{ADV_DONE}\s+){{0,2}}(?:done|over|finished))\b",
    # "<noun> [with X×1-5] just (ended|wrapped|...)"  — no det, e.g. "meeting just ended"
    rf"\b({NOUN_EN_UNANCHORED})\s+(?:with\s+(?:[\w\-]+\s+){{1,5}})?(?:just\s+)?"
    rf"(?:ended|wrapped(?:\s+up)?|(?:is|was)\s+(?:{ADV_DONE}\s+){{0,2}}(?:done|over|finished))\b",
    # "[name]'s [adj×0-2] <noun> (is done|just ended|...)"
    rf"\b[\w\-]+(?:'s|s')\s+(?:[\w\-]+\s+){{0,2}}({NOUN_EN_UNANCHORED})\s+"
    rf"(?:is\s+done|just\s+ended|ended|wrapped|finished)\b",
    # "done|finished with <det> [adj×0-3] <core noun>" — no "just", so only the
    # core nouns: "done with the review" is work talk (tickets#2950).
    rf"\b(?:done|finished)\s+with\s+(?:{DET_EN})\s+{MOD}({NOUN_EN_CORE})\b",
    # "wrapped|finished|ended (up) <det> [adj×0-3] <noun>" — no "just"
    # required; "finished a call with the client" is a completion signal.
    rf"\b(?:wrapped(?:\s+up)?|finished|ended)\s+(?:{DET_EN})\s+{MOD}({NOUN_EN_CORE})\b",
    # Artifact pulls. "pull|process|... [det] [adj×0-3] (transcript|granola)":
    # only a meeting leaves these.
    rf"\b(?:{ARTIFACT_VERB})\s+(?:(?:{DET_EN}|all)\s+)?{MOD_POSS}(?:{ARTIFACT_MEETING})\b",
    # "pull|process|... <det> [adj×0-3] recording" — det REQUIRED: "file before
    # recording" is not about a meeting (tickets#2950).
    rf"\b(?:{ARTIFACT_VERB})\s+(?:{DET_EN}|all)\s+{MOD_POSS}recordings?\b",
    # "pull my meeting notes" / "file the standup note" / "process today's call
    # transcript": the meeting word comes first.
    rf"\b(?:{ARTIFACT_VERB})\s+(?:(?:{DET_EN}|all)\s+)?{MOD_POSS}(?:{NOUN_EN_CORE})\s+(?:{ARTIFACT_ANY})\b",
    # "pull my notes from this morning's meeting" / "extract action items from
    # the sync" / "pull my notes on the Acme call": the meeting word comes after.
    rf"\b(?:{ARTIFACT_VERB})\s+(?:(?:{DET_EN}|all)\s+)?{MOD_POSS}(?:{ARTIFACT_GENERIC})\s+"
    rf"(?:from|of|on|about)\s+(?:(?:{DET_EN})\s+)?{MOD_POSS}(?:{NOUN_EN_CORE})\b",
    # "Pull|process|file|... <det> [adj×0-3] <core noun>" — det REQUIRED so
    # verb-of-action usages can't match ("pull request review" has no det
    # after "pull" → no fire). "process today's meeting" / "file the standup
    # note" → fire; "process the review", "save this session" → no fire.
    rf"\b(?:{ARTIFACT_VERB})\s+(?:{DET_EN})\s+"
    rf"{MOD}({NOUN_EN_CORE})\b",
    # "<noun>'s done" / "the standup's over" — contracted "is". The
    # possessive pattern above catches "[name]'s meeting is done"; this
    # catches the 's riding on the NOUN itself, which is how people type.
    rf"\b({NOUN_EN_UNANCHORED})(?:'s|s')\s+(?:\w+\s+){{0,2}}"
    rf"(?:done|over|finished|ended|wrapped(?:\s+up)?)\b",
    # "had a meeting just now" — postfix temporal anchor. Needs the literal
    # "just now", so bare past tense ("I had a meeting last week") stays out.
    rf"\b(?:had|did|finished|wrapped(?:\s+up)?|got\s+out\s+of)\s+"
    rf"(?:{DET_EN})\s+{MOD}({NOUN_EN})\s+just\s+now\b",
    # "I just got off the phone (with X)" — phone-call end signal.
    r"\b(?:i\s+just\s+)?got\s+off\s+the\s+phone\b",
]

TRIGGERS_ES = [
    # "acabo de (tener|terminar|salir del?|colgar) [det] [adj×0-3] <noun>"
    rf"\bacabo\s+de\s+(?:tener|terminar|salir\s+del?|colgar)\s+"
    rf"(?:(?:{DET_ES})\s+)?{MOD}({NOUN_ES})\b",
    # "(la|mi|...) [adj×0-3] <noun> [con X] (ya|recien) (termino|acabo|...)"
    rf"\b(?:{DET_ES})\s+{MOD}({NOUN_ES_CORE})\s+(?:con\s+(?:[\w\-]+\s+){{1,5}})?"
    rf"(?:ya\s+)?(?:recien\s+)?"
    rf"(?:termino|acabo|se\s+acabo|se\s+termino|fue|ya\s+acabo|ya\s+termino|acabo\s+de\s+terminar)\b",
    # "<noun> con X [ya] (termino|acabo|...)"
    rf"\b({NOUN_ES_CORE})\s+con\s+(?:[\w\-]+\s+){{1,5}}"
    rf"(?:ya\s+)?(?:termino|acabo|se\s+acabo|ended|ya\s+termino|ya\s+acabo)\b",
    # "ya (termine|acabe|sali de) [det] [adj×0-3] <noun>"
    rf"\bya\s+(?:termine|acabe|sali\s+del?)\s+(?:(?:{DET_ES})\s+)?{MOD}({NOUN_ES_CORE})\b",
    # "trae|saca|pull|... [det] (transcript|grabacion|granola) [de [det] [adj×0-3] <noun>]"
    rf"\b(?:trae|saca|pull|busca|consigue|extrae)\s+(?:las|los|mis|el|la|todas?|todos?)?\s*"
    rf"{MOD}(?:transcript|transcripcion|grabacion|granola)"
    rf"(?:\s+del?\s+(?:(?:{DET_ES})\s+)?{MOD}({NOUN_ES}))?\b",
    # "trae|saca|... [det] (notas|tareas|pendientes|to-dos) de [det] [adj×0-3] <noun>":
    # notes and tasks come from anything ("busca las tareas"), so the meeting
    # word is REQUIRED here (tickets#2950).
    rf"\b(?:trae|saca|pull|busca|consigue|extrae)\s+(?:las|los|mis|el|la|todas?|todos?)?\s*"
    rf"{MOD}(?:notas|to-?dos|tareas|pendientes)"
    rf"\s+del?\s+(?:(?:{DET_ES})\s+)?{MOD}({NOUN_ES_CORE})\b",
]


def strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn"
    )


def normalize(s: str) -> str:
    return strip_accents(s).lower()


# Text inside a markup block is not the member's own typing: a task
# notification, another agent's report, a reminder, the notes an app sends
# ahead of the member's words, pasted text. A trigger phrase there fired the
# whole cascade with no meeting ("process note" in a reviewer's report,
# "file before recording", tickets#2950). The one block that holds the
# member's own typing is a slash command's arguments.
MARKUP_TAG = re.compile(r"<(/?)([A-Za-z][\w:\-]*)\b[^<>]*>")
OWN_WORDS_TAGS = {"command-args"}


def members_words(prompt: str) -> str:
    """The prompt without the text inside markup blocks, a slash command's arguments kept.

    One pass over the tags, each closing tag paired with the latest open one of its name, so a long paste full of
    tags that never close (HTML, code) adds no wait before the member's message goes out."""
    opened: dict = {}
    cut = []  # spans left out: whole blocks, or only the tags around a slash command's arguments
    for tag in MARKUP_TAG.finditer(prompt):
        closing, name = tag.group(1), tag.group(2).lower()  # <SYSTEM-REMINDER> closes with </system-reminder>
        if not closing:
            opened.setdefault(name, []).append(tag.span())
        elif opened.get(name):
            start, body = opened[name].pop()
            if name in OWN_WORDS_TAGS:
                cut += [(start, body), tag.span()]
            else:
                cut.append((start, tag.end()))
    words, at = [], 0
    for start, end in sorted(cut):
        if start > at:
            words.append(prompt[at:start])
        at = max(at, end)
    words.append(prompt[at:])
    return " ".join(words)


# A status question ("check if the meeting is finished", "whether the call
# is over") is asking, not reporting that a meeting ended. A match whose
# clause starts with if/whether a few words earlier is skipped. Only the
# text just before the match is read: the lead is at most three words back,
# and reading everything before every skipped match took seconds on a long
# message full of them.
QUESTION_LEAD = re.compile(r"\b(?:if|whether)\s+(?:[\w'\-]+\s+){0,3}$")
QUESTION_LEAD_REACH = 200


def matches_trigger(prompt: str) -> Optional[str]:
    """Return the matched substring if any trigger fires, else None."""
    p = normalize(prompt)
    for regex in TRIGGERS_EN + TRIGGERS_ES:
        for m in re.finditer(regex, p):
            if QUESTION_LEAD.search(p[max(0, m.start() - QUESTION_LEAD_REACH): m.start()]):
                continue
            return m.group(0)
    return None


def find_vault_root() -> Optional[str]:
    """Walk up from cwd looking for the canonical Current Priorities marker
    or a Meta/ folder. VAULT_ROOT env var wins if set."""
    # vault-root-ok: read-only CONTEXT injection, never a write. The env var is
    # honored only after isdir() confirms it, and every miss degrades through a
    # shipped chain (vault rule -> starter template -> FALLBACK_SUMMARY), so a
    # wrong or absent root cannot fail silently open the way a writer would --
    # the worst case is injecting the generic cascade instead of the tuned one.
    env_root = os.environ.get("VAULT_ROOT")
    if env_root and os.path.isdir(env_root):
        return env_root
    cur = os.getcwd()
    for _ in range(8):
        # Canonical marker
        for meta in ("⚙️ Meta", "Meta"):
            if os.path.isfile(os.path.join(cur, meta, "Current Priorities.md")):
                return cur
            if os.path.isdir(os.path.join(cur, meta, "rules")):
                return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def find_rule_file(vault_root: Optional[str]) -> Optional[str]:
    """Locate meeting-workflow.md. First the vault's installed copy
    (preferred — carries Phase 11 per-tool customization), then the
    ai-brain-starter template as a fallback."""
    if vault_root:
        for meta in ("⚙️ Meta/rules", "Meta/rules"):
            path = os.path.join(vault_root, meta, "meeting-workflow.md")
            if os.path.isfile(path):
                return path
    template = os.path.expanduser(
        "~/.claude/skills/ai-brain-starter/templates/rules/meeting-workflow.md"
    )
    if os.path.isfile(template):
        return template
    return None


def read_rule(path: str) -> tuple[str, bool, str]:
    """Read the rule file. Returns (content, truncated, whole).

    truncated=True means we cut the tail at MAX_RULE_CHARS; the caller
    must prepend a prominent flag so the model reads the file BEFORE
    starting the cascade. Without that flag, the model sees only the
    first N chars and runs an incomplete cascade silently.

    whole is the file as read: a change anywhere in it, past the cut too, makes
    the rule land again (tickets#8403).
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            whole = f.read()
    except Exception:
        return "", False, ""
    if len(whole) > MAX_RULE_CHARS:
        content = (
            whole[:MAX_RULE_CHARS]
            + f"\n\n...[remainder of rule omitted from injection — full file at {path}]"
        )
        return content, True, whole
    return whole, False, whole


FALLBACK_SUMMARY = """[meeting-workflow fallback — vault rule file not found]

The user just signaled a meeting ended. Run the standard post-meeting
cascade WITHOUT asking for clarification. The user has NOT yet completed
the conversational `/setup-brain` flow (Phase 11 wires the per-tool
discovery), so probe their tool stack at runtime.

1. Find the transcript. Probe in PARALLEL — do not pick one and ignore
   the rest:
   - **Granola** (macOS): run
     `python3 ~/.claude/skills/ai-brain-starter/scripts/granola_sync.py`
     which pulls transcripts from Granola's Public API and exports them
     to the vault's Meeting Notes folder (needs a Granola API key; the
     script auto-detects paths — do not hard-code anything). Read the
     most recent exported `*Transcript*.md`.
   - **Google Meet + Gemini**: if a Google Drive tool is connected (Claude's
     Google Drive connector or Google's Drive MCP),
     search Drive for a Doc named `<title> - YYYY/MM/DD - Transcript`
     in the user's "Meet Recordings" folder (or whichever folder
     Gemini writes to).
   - **Otter.ai / Fireflies / Zoom / Teams / Notion AI Notetaker**:
     search the user's configured export folder. If unknown, ask once.
   - **Vault Meeting Notes folder**: glob for `*Transcript*.md`,
     `*Meeting*.md`, or any .md modified in the last 24 hours in any
     folder containing "Meeting" or "Meet" or "Granola Notes" (and
     localized variants like "Reuniones/").
   - **Conversation history**: if the user named the meeting or
     attendee, scope the search by that name.
2. Read the transcript in full. Never skim. Verbatim timestamped
   transcripts (Gemini, Otter, Fireflies, Zoom AI, Teams Copilot)
   are the source of truth; post-processed summaries (Granola summary,
   Notion AI notetaker condensed view) are backup, not substitute.
3. Enrich the meeting note in the vault: TL;DR, decisions table,
   action items, verbatim quotes, meta-observations. Wikilink every
   named person to their CRM file (skip if no CRM folder exists).
4. Cascade to canonical docs. Update strategy / vision / target /
   pricing / OKR docs the meeting changed. Rule-consistency scan
   after edits.
5. Update Decision Log if it exists (`Decision Log.md`, typically in
   `⚙️ Meta/` or `Home/`). One entry per high-stakes decision: What /
   Why / Floor / Stakes / Speed. If no log exists, skip — don't create.
6. Update each attendee's CRM file: meeting-note wikilink, refreshed
   `last_interaction` + `next_step` frontmatter. Read 2 adjacent CRM
   files first to confirm the pattern. Preserve any dataview blocks.
   Skip if no CRM folder.
7. Update to-dos. Read the user's to-do file path from CLAUDE.md (it
   varies — `Home/✅ Get to-do.md`, `Team To-dos.md`, scope-specific
   files). Business items → team file; personal items → personal file.
   Never duplicate. Default personal when ambiguous.
8. Humanizer pass on any external-facing prose written.
9. Verify with backlinks: open the CRM file, confirm the meeting note
   shows. Open the to-do file, confirm team embeds render. Fix drifts.
10. Report every file changed. Flag what the user should eyeball.
    State which sources were read with byte counts as evidence of
    completeness.

If step 1 finds NO transcript or notes file anywhere, SAY SO
immediately — do not invent a meeting note from chat context.
Suggest the user run `/setup-brain` to wire their meeting tool.
"""


def main() -> int:
    if os.environ.get(BYPASS_ENV) == "1":
        return 0
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    prompt = payload.get("prompt", "") or ""
    if not prompt.strip():
        return 0
    for token in BYPASS_TOKENS:
        if token in prompt:
            return 0

    match = matches_trigger(members_words(prompt))
    if not match:
        return 0

    vault_root = find_vault_root()
    rule_path = find_rule_file(vault_root)
    rule_body, truncated, rule_whole = read_rule(rule_path) if rule_path else ("", False, "")
    if rule_path:
        if rule_body:
            if truncated:
                # When the rule is too long for the injection budget, put
                # the TRUNCATED flag FIRST so the model reads the file
                # before running the cascade. Burying the flag at the
                # tail (the previous behavior) meant the model started
                # the cascade against the first N chars and silently
                # missed late steps like Decision Log + CRM updates.
                header = (
                    f"[TRUNCATED — the meeting-workflow rule exceeds {MAX_RULE_CHARS} "
                    "chars. The text below is the BEGINNING only. Before running the "
                    "cascade, READ THE FULL FILE: "
                    f"{rule_path} "
                    "— skipping this read will silently drop late steps (Decision Log, "
                    "CRM updates, humanizer pass, backlinks verify, final report).]\n\n"
                    "[meeting-workflow auto-injected — trigger matched: "
                    f"{match!r}]\n"
                    "The user just signaled a meeting ended. Run the FULL cascade — "
                    "from the partial text below plus the full file referenced above — "
                    "WITHOUT asking for clarification. Source rule: "
                    f"{rule_path}\n"
                )
            else:
                header = (
                    "[meeting-workflow auto-injected — trigger matched: "
                    f"{match!r}]\n"
                    "The user just signaled a meeting ended. Run the FULL cascade "
                    "below WITHOUT asking for clarification. Source rule: "
                    f"{rule_path}\n"
                )
            body = header + "\n" + rule_body
        else:
            body = FALLBACK_SUMMARY
    else:
        body = FALLBACK_SUMMARY

    # tickets#8403 — a rule already added in this session, unchanged since, is still in the conversation: each
    # trigger still says to run the cascade, and names the rule instead of adding it again (it was up to 16,000
    # characters on every matching prompt). The rule lands again when its file changes, and once after a compaction
    # (pre-compact-context.py).
    source = rule_path if rule_body else "the built-in meeting-workflow summary"
    if not should_emit(f"meeting-workflow:{source}", rule_whole if rule_body else FALLBACK_SUMMARY,
                       payload.get("session_id")):
        body = (
            "[meeting-workflow auto-injected — trigger matched: "
            f"{match!r}]\n"
            "The user just signaled a meeting ended. Run the FULL cascade WITHOUT asking for clarification, "
            "following the meeting-workflow rule already in this conversation, unchanged since it was added: "
            f"{source}"
            + (". It was cut short when it was added: read the full file before running the cascade." if truncated
               else ".")
        )

    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": body,
        }
    }
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
