#!/usr/bin/env python3
"""
detect-closing-signal.py — UserPromptSubmit hook.

Detects when the user is signaling session close ("bye", "thanks that's all",
"good night", "/wrap-up", emoji-only farewells, multilingual variants), then
runs all FAST deterministic prep work BEFORE the model sees the prompt and
injects a structured system block telling the model exactly what to capture.

Layered defense (this is Layer 1 of 3):
  - Layer 1: this hook (UserPromptSubmit) — pre-execution + signal detection
  - Layer 2: model writes captures using injected paths/inputs
  - Layer 3: session-end-hook.sh (Stop) — aggregators, git, retention, fallback

Why this hook exists: the prior architecture relied entirely on the model
"noticing" closing signals and choosing to read the cascade rule file.
Three brittle steps that failed silently. This hook makes detection
deterministic and pre-resolves all paths so the model only does the
irreducibly creative work (conversation scan + verbatim capture).

Behavior contract:
  - Reads user prompt from stdin (Claude Code hook contract)
  - Detects close signal via language-pack regex + optional Haiku fallback
  - The shared packs' goodbyes only count in SHORT prompts
    (SHORT_PROMPT_MAX_CHARS) and only as a clause of their own (see
    clause_signal); the explicit slash-command tier and the user's custom
    phrases fire at any length
  - A command or custom phrase with a negation just before it in the same
    clause is not a close (see is_negated)
  - Runs FAST prep (timestamp, paths, marker file, decisions-with-empty-outcome
    list, recently-touched-files list, session-file shell pre-build)
  - Returns additionalContext that injects all of the above plus the cascade
    instructions inline (no separate rule-file read needed)
  - Adds Phase 4b when this session set a `/goal`: that installs a
    session-scoped Stop hook which would block the close, and only the user
    can run `/goal clear`
  - Skips entirely if session is trivial (<5 user messages, no captures detected)
  - Fails open: any error returns empty context, never blocks the user

Performance budget: < 500ms total. Heavy work (aggregators, git, retention)
runs in the Stop hook AFTER the model finishes.

Usage in hooks.json:
  "UserPromptSubmit": [{"hooks": [{"type": "command",
    "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/detect-closing-signal.py"
  }]}]

Or via absolute path during install:
  python3 ~/.claude/skills/ai-brain-starter/hooks/detect-closing-signal.py

Environment variables (all optional):
  VAULT_ROOT — fallback vault path, used only when cwd is not inside a repo
               that declares its own Session End/Close cascade (see
               _lib/vault_root.resolve_vault_root). Defaults to cwd.
               Worktree paths are collapsed to the main vault root so
               session artifacts never strand on a worktree.
  CLOSING_SIGNAL_LANGS — comma-separated language packs to load (default: en,es,pt)
  CLOSING_SIGNAL_DETECTION — "regex" (default) or "hybrid" (regex + Haiku fallback)
  CLOSING_SIGNAL_DEBUG — set to 1 for stderr trace
  ANTHROPIC_API_KEY — required only if CLOSING_SIGNAL_DETECTION=hybrid

User config (CLAUDE.md at the resolved vault root, all optional):
  closingSignals.custom: ["...", ...]   — ADD literal phrases that always fire
                                          (highest-authority positive tier).
  closingSignals.suppress: ["...", ...] — SUBTRACT literal phrases that never
                                          fire, even if a pack matches.
  closingSignals.customOnly: true       — fire ONLY on `custom`; skip the shared
                                          packs entirely (deliberate-close-only).

Output marker file:
  ~/.claude/.closing-signal-{session_id}.json
  Contains: timestamp, matched signal, language, confidence, pre-resolved paths
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
import unicodedata
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _lib.vault_root import (  # noqa: E402
        collapse_worktree,
        find_repo_vault_root,
        resolve_vault_root,
    )
except Exception:  # fail-open: if the lib cannot load, behave as before
    def find_repo_vault_root(start: Path) -> Path | None:  # type: ignore
        return None

    def collapse_worktree(path: Path) -> Path:  # type: ignore
        norm = str(path).replace("\\", "/")  # marker must match Windows paths too
        marker = "/.claude/worktrees/"
        if marker in norm:
            return Path(norm.split(marker, 1)[0])
        return Path(path)

    def resolve_vault_root(cwd: Path, env_vault_root: str | None) -> Path:  # type: ignore
        return collapse_worktree(Path(env_vault_root) if env_vault_root else cwd)


# Longest prompt the shared language-pack sign-off tiers will look at. A real
# sign-off is a few words; anything longer is work being pasted in (a brief, a
# spec, a handoff) even when one of its lines happens to end in "listo" or
# "thanks". Only the natural-language tiers are gated by this — the `explicit`
# slash-command tier and the user's own custom phrases fire at any length.
SHORT_PROMPT_MAX_CHARS = 300

# How many words may sit between a negation and the close phrase it cancels:
# "I don't really want to close this session" still counts, a sentence-long gap
# does not.
NEGATION_WINDOW_WORDS = 4


def log_debug(msg: str) -> None:
    if os.environ.get("CLOSING_SIGNAL_DEBUG") == "1":
        print(f"[detect-closing-signal] {msg}", file=sys.stderr)


def read_hook_input() -> dict:
    """Read JSON from stdin (Claude Code hook contract).

    Reads RAW BYTES and decodes UTF-8 explicitly. Claude Code pipes the payload
    as UTF-8, but text-mode ``sys.stdin`` decodes with the locale codepage —
    cp1252 on a default Windows console. Every non-ASCII character in the prompt
    is mangled before the patterns ever see it, so an accented close phrase
    silently never matches: "cerrar sesión" arrives as "cerrar sesiÃ³n" and the
    cascade does not fire. It is a read-side twin of the write-side cp1252 crash
    guarded at ``__main__`` (#314/#483); the guard there reconfigures stdout and
    stderr, not stdin, so this path stayed broken.

    Failure mode is silent and total for the affected users: no crash, no log,
    the hook just returns "no close signal" for every accented phrase. It only
    looked fine on machines where PYTHONUTF8=1 happened to be set.

    ``sys.stdin.buffer`` bypasses the text decoder, so the result is identical
    on every OS and locale. ``errors="replace"`` keeps a malformed byte from
    raising where the old text-mode path would have substituted too.
    """
    try:
        buf = getattr(sys.stdin, "buffer", None)
        if buf is not None:
            raw = buf.read().decode("utf-8", errors="replace")
        else:  # no binary buffer (stdin replaced, e.g. by a test harness)
            raw = sys.stdin.read()
        if not raw.strip():
            return {}
        return json.loads(raw)
    except (json.JSONDecodeError, OSError, UnicodeError) as e:
        log_debug(f"failed to read hook input: {e}")
        return {}


def emit_passthrough() -> None:
    """Return nothing-special — let the model process normally."""
    print(json.dumps({"continue": True, "suppressOutput": True}))


def emit_context(context: str) -> None:
    """Return injected context to the model."""
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }))


def find_repo_root() -> Path:
    """Locate this script's repo root (where templates/ lives)."""
    here = Path(__file__).resolve().parent
    # hooks/ is 1 level deep
    candidate = here.parent
    if (candidate / "templates" / "closing-signals").is_dir():
        return candidate
    # Fall back: walk up looking for templates/closing-signals
    for ancestor in here.parents:
        if (ancestor / "templates" / "closing-signals").is_dir():
            return ancestor
    return candidate


def _plain(text: str) -> str:
    """Small letters, no accents, straight apostrophes: "Hasta MAÑANA" and the
    "hasta manana" people type on a phone are the same words."""
    decomposed = unicodedata.normalize("NFD", text.replace("’", "'").lower())
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def _clauses(text: str) -> list[str]:
    """The message cut at every punctuation mark, emoji, new line and "but"."""
    return [" ".join(part.split())
            for part in re.split(r"[^\w\s']+|\n|\b(?:but|pero)\b", _plain(text))
            if part.strip(" '")]


class Phrases:
    """One language's `close`, `goodbyes`, `maybe` and `courtesies`."""

    LONGEST = 9  # words in the longest phrase of a pack
    KINDS = ("courtesy", "maybe", "goodbye", "close")

    def __init__(self, pack: dict):
        def any_of(phrases: list[str]) -> re.Pattern:
            return re.compile("(?:" + "|".join(map(_strip_marks, phrases or ["(?!)"])) + ")")

        self._ranks = [any_of(pack.get(k, [])) for k in ("courtesies", "maybe", "goodbyes", "close")]
        self.emoji = {p for p in pack.get("maybe", []) if not re.search(r"\w", p)}

    def _read(self, words: list[str], yes: re.Pattern | None = None) -> list[int | None]:
        """For each i, the strongest thing the first i words say when they are
        phrases from end to end (an index of KINDS), else None.

        Word by word on purpose: the same thing as one regex repeats a choice
        between overlapping phrases, which took minutes on "gracias gracias...".
        """
        best: list[int | None] = [0] + [None] * len(words)
        for start, sofar in enumerate(best):
            if sofar is None:
                continue
            for end in range(start + 1, min(len(words), start + self.LONGEST) + 1):
                said = " ".join(words[start:end])
                rank = next((r for r in (3, 2, 1, 0) if self._ranks[r].fullmatch(said)),
                            0 if yes and yes.fullmatch(said) else None)
                if rank is None:
                    continue
                best[end] = max(sofar, rank, best[end] or 0)
        return best

    def kind(self, clause: str) -> str:
        """One of KINDS, "and close" ("send it and close the session") or "work"."""
        if clause in ("no", "nao"):  # "no, eso es todo"; in "no es todo" it negates
            return "courtesy"
        words = clause.split()
        rank = self._read(words)[-1]
        if rank is not None:
            return self.KINDS[rank]
        for i, word in enumerate(words):
            if word in ("and", "then", "y", "e") and self._read(words[i + 1:])[-1] == 3:
                return "and close"
        return "work"

    def agrees(self, clause: str) -> bool:
        return self._read(clause.split(), re.compile(_YES))[-1] is not None


def _strip_marks(pattern: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", pattern)
                   if unicodedata.category(c) != "Mn")


def clause_signal(text: str, languages: list[Phrases]) -> tuple[str | None, str | None]:
    """The goodbye a short message ends in, and the words that say it.

    Only courtesies around it: they are leaving. After anything else a goodbye,
    or "close the session", only might be one, because the rest may be a request
    or a text they want written ("improve this: Hi Tom, thanks. See you
    tomorrow", "if they are idle, end the session"), so Claude asks. A "maybe" counts alone, never after work: "Son tres: Ana,
    Juan y Pedro. Eso es todo" goes on. In a question only "can you close the
    session?" counts, alone.
    """
    clauses = _clauses(text)
    best: tuple[str | None, str | None] = (None, None)
    for phrases in languages:
        if not clauses:
            if text.strip(" \ufe0f") in phrases.emoji:
                return ("ambiguous", text)
            continue
        kinds = [phrases.kind(c) for c in clauses]
        last = next((i for i in reversed(range(len(kinds))) if kinds[i] != "courtesy"), None)
        if last is None or kinds[last] == "work":
            continue
        said, busy = clauses[last], {"work", "and close"} & set(kinds)
        if "?" in text and (busy or kinds[last] != "close"):
            continue
        if kinds[last] == "close" and all(  # "sí, cierra la sesión"
                k == "courtesy" or phrases.agrees(c) for k, c in zip(kinds[:last], clauses)):
            return ("high_confidence", said)
        if not busy and phrases.kind(" ".join(clauses)) in ("goodbye", "close"):
            return ("high_confidence", " ".join(clauses))  # "thanks, that's all"
        if not busy and "goodbye" in kinds:
            return ("high_confidence", clauses[kinds.index("goodbye")])
        if kinds[last] != "maybe" or not busy:
            best = ("ambiguous", said)
    return best


def load_language_packs(langs: list[str]) -> dict:
    """Load JSON language packs and merge into a single rule set.

    strict_guards (codified 2026-05-25): override ALL tiers including
    explicit. Used for unambiguous non-close contexts
    (meta-discussion of close cascade, debugging, technical references)
    where false positives are very costly.

    negations (codified 2026-10-31): each pack's list of negation words. They
    stay with the language that wrote them, because Spanish "no" is a negation
    while English "no" is usually a reply ("no thanks, that's all"): every
    strong-tier pattern is checked only against the cues of its own pack
    ("negations", pattern -> cues). The user's own custom phrases carry no
    language, so they get every loaded pack's cues ("all_negations").
    """
    repo = find_repo_root()
    pack_dir = repo / "templates" / "closing-signals"
    merged = {
        "explicit": [],
        "emoji_only": [],
        "strict_guards": [],
    }
    cues_by_pattern: dict[str, list[str]] = {}
    all_cues: list[str] = []
    phrases: list[Phrases] = []
    for lang in langs:
        path = pack_dir / f"{lang.strip()}.json"
        if not path.is_file():
            log_debug(f"language pack not found: {path}")
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (json.JSONDecodeError, OSError) as e:
            log_debug(f"failed to load {path}: {e}")
            continue
        try:
            phrases.append(Phrases(data))
        except re.error as e:
            log_debug(f"bad phrase in {path}: {e}")
        for key in merged:
            merged[key].extend(data.get(key, []))
        cues = data.get("negations", [])
        all_cues.extend(cues)
        for pattern in data.get("explicit", []):
            cues_by_pattern.setdefault(pattern, []).extend(cues)
    merged["negations"] = cues_by_pattern
    merged["all_negations"] = all_cues
    merged["phrases"] = phrases
    return merged


def _extract_quoted_phrases(raw: str) -> list[str]:
    r"""Extract phrases from an inline array like ["a", "b's done", 'c'].

    Handles BOTH double- and single-quoted entries and, crucially, allows an
    apostrophe INSIDE a double-quoted entry ("i'm done", "that's all"). The
    previous extractor (``[\"']([^\"']+)[\"']``) treated every quote char as a
    delimiter, so it fragmented on an inner apostrophe — silently corrupting
    any phrase containing one (e.g. "let's close this session" became the stray
    token "let", which then matched "let me" everywhere, and "i'm done" became
    "i", which matched the "i" in "this"). Returns each phrase re.escaped for
    literal substring matching.
    """
    items: list[str] = []
    for dq, sq in re.findall(r'"([^"]*)"|\'([^\']*)\'', raw):
        phrase = (dq or sq).strip()
        if phrase:
            items.append(re.escape(phrase))
    return items


def load_user_custom_signals(vault_root: Path) -> list[str]:
    """Read user's CLAUDE.md for closingSignals.custom: [...]."""
    claude_md = vault_root / "CLAUDE.md"
    if not claude_md.is_file():
        return []
    try:
        text = claude_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    # Look for either YAML frontmatter array or inline list
    match = re.search(
        r"closingSignals\.custom\s*[:=]\s*\[([^\]]*)\]",
        text,
        re.IGNORECASE,
    )
    if not match:
        return []
    return _extract_quoted_phrases(match.group(1))


def load_user_suppress_signals(vault_root: Path) -> list[str]:
    """Read user's CLAUDE.md for closingSignals.suppress: [...].

    SUBTRACTIVE counterpart to closingSignals.custom. Each entry is a literal
    phrase that must NEVER fire a close for this user — even when a shared
    language pack would otherwise match it. Checked right after strict_guards
    (so it overrides both custom and the packs). This lets a user narrow the
    shared default ("i'm done" / "good night" stop closing *for them*) without
    weakening the public pack for everyone. Opt-in: an absent key yields an
    empty list, so default behavior is byte-identical to before.
    """
    claude_md = vault_root / "CLAUDE.md"
    if not claude_md.is_file():
        return []
    try:
        text = claude_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    match = re.search(
        r"closingSignals\.suppress\s*[:=]\s*\[([^\]]*)\]",
        text,
        re.IGNORECASE,
    )
    if not match:
        return []
    return _extract_quoted_phrases(match.group(1))


def load_user_custom_only(vault_root: Path) -> bool:
    """Read user's CLAUDE.md for closingSignals.customOnly: true|false.

    When true, ONLY the user's closingSignals.custom patterns participate in
    positive detection — the shared en/es/pt language-pack tiers are skipped
    entirely. The always-on negative tiers (strict_guards, suppress) still
    apply. This is the "deliberate close only" mode: natural sign-offs (bye /
    good night / i'm done / ya está / thanks that's all) no longer fire for
    this user; only their explicit custom phrases do. Opt-in: absent or false
    leaves the shared packs participating exactly as before.

    Footgun: customOnly true with an EMPTY closingSignals.custom list means
    nothing fires at all (only-my-zero-phrases). Pair it with a populated
    custom list.
    """
    claude_md = vault_root / "CLAUDE.md"
    if not claude_md.is_file():
        return False
    try:
        text = claude_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    match = re.search(
        r"closingSignals\.customOnly\s*[:=]\s*(true|false|yes|no|on|off|1|0)",
        text,
        re.IGNORECASE,
    )
    if not match:
        return False
    return match.group(1).lower() in ("true", "yes", "on", "1")


def is_false_positive(prompt: str, guards: list) -> bool:
    """Check if any false-positive guard matches; if so, skip detection."""
    for guard in guards:
        if isinstance(guard, dict):
            pattern = guard.get("pattern", "")
        else:
            pattern = str(guard)
        if not pattern:
            continue
        try:
            if re.search(pattern, prompt, re.IGNORECASE | re.MULTILINE):
                return True
        except re.error as e:
            log_debug(f"bad guard regex '{pattern}': {e}")
            continue
    return False


# Paired delimiters only; apostrophes inside words are not quote boundaries.
_QUOTED_CONTENT_RE = re.compile(
    r"`[^`]*`|\"[^\"]*\"|(?<!\w)'[^']*'(?!\w)|“[^”]*”|‘[^’]*’",
    re.DOTALL,
)


def _without_quoted_content(text: str) -> str:
    """Mask quoted spans when the prompt also contains substantive text.

    Positive matches must occur outside quoted content. Masking preserves a
    genuine close elsewhere in the same prompt; a whole-message quote such as
    \"bye\" keeps its existing sign-off behavior.
    """
    spans = list(_QUOTED_CONTENT_RE.finditer(text))
    outside = _QUOTED_CONTENT_RE.sub("", text)
    if not re.search(r"\w", outside):
        return text
    chars = list(text)
    for span in spans:
        for i in range(span.start(), span.end()):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars).strip()


# A negation reaches only as far as the clause it stands in: the text since the
# last sentence mark, comma, newline or "but". "don't worry, close this session"
# and "we're not done but close this session" are real closes.
_CLAUSE_END_RE = re.compile(r"[.!?;:,\n—]|\b(?:but|pero)\b", re.IGNORECASE)


def is_negated(text: str, start: int, cues: list[str]) -> bool:
    """True when a negation cue stands just before text[start:] in its clause.

    "don't close this session" holds the literal close phrase and asks for the
    opposite. Until 2026-10-31 nothing looked at the words in front of a phrase,
    so it started the full close cascade. A cue counts only inside the phrase's
    own clause and at most NEGATION_WINDOW_WORDS words back. `cues` are regexes
    from the packs' "negations" lists, matched as whole words.
    """
    if not cues:
        return False
    before = text[max(0, start - 100):start].replace("’", "'")
    clause = _CLAUSE_END_RE.split(before)[-1]
    gap = rf"(?:\s+\S+){{0,{NEGATION_WINDOW_WORDS}}}\s*$"
    for cue in cues:
        try:
            if re.search(rf"(?<![\w'])(?:{cue})(?![\w'])" + gap, clause, re.IGNORECASE):
                return True
        except re.error as e:
            log_debug(f"bad negation regex '{cue}': {e}")
    return False


def _live_match(
    pattern: str, text: str, cues: list[str], flags: int = re.IGNORECASE
) -> str | None:
    """The words `pattern` matches somewhere no negation cancels it.

    Looks at every match, not just the first, so "don't close this session yet.
    OK, close this session now." still closes on the second one.
    """
    for m in re.finditer(pattern, text, flags):
        if not is_negated(text, m.start(), cues):
            return m.group(0).strip()
        log_debug(f"negated, skipping match of {pattern!r} at {m.start()}")
    return None


def classify_signal(
    prompt: str,
    packs: dict,
    custom: list[str],
    suppress: list[str] | None = None,
    custom_only: bool = False,
) -> tuple[str | None, str | None]:
    """Return (confidence, the words they said) or (None, None) if no match.

    Confidence levels: explicit > high > ambiguous > emoji.

    Negative tiers (both default off, so behavior is unchanged when unset):
      suppress    — literal phrases that NEVER fire for this user; overrides
                    custom + packs. From closingSignals.suppress in CLAUDE.md.
      custom_only — when True, only `custom` participates as a positive tier;
                    the shared en/es/pt pack tiers are skipped. From
                    closingSignals.customOnly in CLAUDE.md.
    """
    if not prompt or not prompt.strip():
        return (None, None)

    text = prompt.strip()

    # STRICT guards (codified 2026-05-25): override EVERYTHING, including
    # explicit/custom. Use only for unambiguous non-close
    # contexts where false positives are very costly. Checked FIRST so
    # meta-discussion of close cascade never fires a stub.
    if is_false_positive(text, packs.get("strict_guards", [])):
        log_debug("strict guard matched, suppressing ALL tiers")
        return (None, None)

    # SUPPRESS (personal, subtractive): phrases the user has declared are
    # NEVER a close for them. Checked right after strict_guards — before
    # custom and the shared packs — so it overrides every positive tier.
    # Opt-in via closingSignals.suppress; empty by default (no-op).
    if suppress and is_false_positive(text, suppress):
        log_debug("user suppress phrase matched, suppressing ALL tiers")
        return (None, None)

    # Quoted phrases are content; a custom close elsewhere still participates.
    signal_text = _without_quoted_content(text)

    # User custom patterns are highest authority — always win.
    # The one thing that still cancels them is a negation just before the phrase
    # ("don't close this session" holds the literal phrase and asks for the
    # opposite). A custom phrase has no language, so every pack's cues apply.
    custom_cues = packs.get("all_negations", [])
    for pattern in custom:
        try:
            said = _live_match(
                pattern, signal_text, custom_cues, re.IGNORECASE | re.MULTILINE
            )
            if said:
                return ("explicit", said)
        except re.error:
            continue

    # customOnly (personal): the user opted into deliberate-close-only mode.
    # Do NOT fall through to the shared language-pack tiers — only their custom
    # phrases (checked just above) plus the always-on negative tiers
    # (strict_guards, suppress) participate. Natural sign-offs no longer fire.
    # Opt-in via closingSignals.customOnly; default false (no-op).
    if custom_only:
        log_debug("customOnly set and no custom match — skipping shared pack tiers")
        return (None, None)

    # A command such as /close counts anywhere and at any length, because typing
    # one is deliberate, unless a word of its own language negates it. The rest
    # looks only at short messages: a pasted brief or handoff is work, not a wave.
    is_short = len(text) <= SHORT_PROMPT_MAX_CHARS
    cues_by_pattern = packs.get("negations", {})
    for level in ("explicit", "emoji_only"):
        if level != "explicit" and not is_short:
            log_debug("prompt too long for a goodbye, skipping")
            return (None, None)
        for pattern in packs.get(level, []):
            try:
                said = _live_match(pattern, signal_text, cues_by_pattern.get(pattern, []))
            except re.error as e:
                log_debug(f"bad pattern '{pattern}': {e}")
                continue
            if said:
                log_debug(f"matched [{level}]: {pattern}")
                return (level, said)

    return clause_signal(signal_text, packs.get("phrases", []))


def ambiguous_haiku_check(prompt: str) -> bool:
    """Optional: ask Haiku 'is this a session-close intent?' for ambiguous cases.

    Only fires if CLOSING_SIGNAL_DETECTION=hybrid AND ANTHROPIC_API_KEY set.
    Returns True if Haiku says yes.
    """
    if os.environ.get("CLOSING_SIGNAL_DETECTION") != "hybrid":
        return False
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False
    try:
        import anthropic  # type: ignore
    except ImportError:
        log_debug("anthropic SDK not installed; hybrid detection unavailable")
        return False
    try:
        client = anthropic.Anthropic()
        resp = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=10,
            system=(
                "You classify whether a user message is a session-close intent. "
                "Reply with exactly 'yes' or 'no'. A session-close intent is a "
                "natural sign-off: saying goodbye, signaling done for now, "
                "ending the conversation. Mid-conversation transitions like "
                "'ok now do X' or 'great, what's next' are NOT session-close."
            ),
            messages=[{"role": "user", "content": prompt[:500]}],
        )
        answer = (resp.content[0].text or "").strip().lower() if resp.content else ""
        return answer.startswith("yes")
    except Exception as e:
        log_debug(f"hybrid haiku check failed: {e}")
        return False


def derive_worktree(cwd: Path) -> str:
    """Derive worktree slug from path or .git file."""
    cwd_str = str(cwd)
    m = re.search(r"/\.claude/worktrees/([^/]+)", cwd_str)
    if m:
        return m.group(1)
    git_file = cwd / ".git"
    if git_file.is_file():
        try:
            text = git_file.read_text(encoding="utf-8", errors="replace")
            m2 = re.search(r"worktrees/([^/\s]+)", text)
            if m2:
                return m2.group(1).strip()
        except OSError:
            pass
    return "main"


# Same token set as verify-session-close-cascade.py's safe_session_id and the
# runner's own check: the id lands in a shell command and in a report path.
_SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")


def runner_session_arg(session_id: str | None) -> str:
    """` --session <id>` for the runner command, or "" with no usable id."""
    if not session_id or session_id == "unknown":
        return ""
    if not _SAFE_SESSION_ID.fullmatch(session_id):
        return ""
    return f" --session {session_id}"


def find_meta_dir(vault_root: Path) -> Path:
    """Auto-detect Meta folder. Returns the canonical dir for THIS vault.

    Resolution order:
      1. Common explicit prefixes first (emoji + plain). Cheap stat checks
         beat directory iteration on large vaults and avoid relying on
         iterdir order.
      2. Iteration fallback for any other suffix-"Meta" dir name.
      3. Final fallback: plain `Meta` under vault_root. Caller MUST verify
         the returned path exists before emitting it (see verify_meta_dir).

    The emoji-first probe fixes a class of bugs where iterdir() either
    returned partial results, hit a NFD/NFC normalization mismatch on
    macOS APFS, or failed silently. When `⚙️ Meta` exists on disk, this
    function now returns it deterministically without iterating.
    """
    # 1. Explicit prefix probes (deterministic, cheap, robust).
    for candidate_name in ("⚙️ Meta", "Meta"):
        candidate = vault_root / candidate_name
        if candidate.is_dir():
            return candidate

    # 2. Iterate as fallback for unconventional suffixes.
    try:
        for child in sorted(vault_root.iterdir()):
            if child.is_dir() and child.name.endswith("Meta"):
                return child
    except OSError:
        pass

    # 3. Last resort. Caller verifies existence.
    return vault_root / "Meta"


def verify_meta_dir(meta_dir: Path) -> tuple[bool, str]:
    """Confirm the resolved Meta dir exists and contains the expected layout.

    Returns (ok, reason). The cascade caller should refuse to emit pre-resolved
    paths when ok is False — better to skip the cascade than to send the model
    to a phantom directory where its writes will be silently lost.
    """
    if not meta_dir.exists():
        return False, f"resolved meta_dir does not exist: {meta_dir}"
    if not meta_dir.is_dir():
        return False, f"resolved meta_dir is not a directory: {meta_dir}"
    sessions = meta_dir / "Sessions"
    if not sessions.exists():
        # Auto-create the standard subdirs the cascade will write into.
        try:
            sessions.mkdir(parents=True, exist_ok=True)
            (meta_dir / "Decisions").mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return False, f"could not create Sessions/ subdir: {e}"
    return True, ""


def _records(transcript_path: str):
    """The conversation's own records, without what subagents said."""
    with open(transcript_path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and not rec.get("isSidechain"):
                yield rec


# "user" records nobody typed: a command such as /model, a background task.
_NOT_TYPED = ("<command-", "<local-command-", "<bash-", "<task-notification>")


def count_user_messages(transcript_path: str | None) -> int:
    """How many messages the person wrote, for the short-chat rule."""
    if not transcript_path:
        return 99  # unknown — assume substantive
    if not Path(transcript_path).exists():
        return 0  # Claude Code creates it after the first message
    count = 0
    try:
        for rec in _records(transcript_path):
            message = rec.get("message")
            message = message if isinstance(message, dict) else {}
            if rec.get("type") != "user" and message.get("role") != "user":
                continue
            # A tool's answer is recorded as a "user" message too.
            content = message.get("content")
            if rec.get("isMeta") or rec.get("isCompactSummary") or (
                    isinstance(content, list) and any(
                        isinstance(b, dict) and b.get("type") == "tool_result"
                        for b in content)):
                continue
            if _record_text(rec).lstrip().startswith(_NOT_TYPED):
                continue
            count += 1
    except OSError:
        return 99
    return count


# /goal renders in the transcript as a client-side command record:
#   <command-name>/goal</command-name> ... <command-args>CONDITION</command-args>
# Bare `/goal` (no args) is a status query; `/goal clear` clears. Anything else
# sets the condition.
_GOAL_CMD = "<command-name>/goal</command-name>"
_GOAL_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)


def _record_text(rec: dict) -> str:
    """Flatten a transcript record's message content to plain text."""
    msg = rec.get("message")
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(blk.get("text") or "") for blk in content if isinstance(blk, dict)
        )
    return ""


# What Claude asks after an unclear "listo" or "thanks". A yes to it is a close.
CLOSE_QUESTIONS = {
    "en": "Shall I close the session and save everything?",
    "es": "¿Quieres que cierre la sesión y guarde todo?",
    "pt": "Quer que eu encerre a sessão e salve tudo?",
}
_YES = (r"(?:yes|yep|yeah|yup|sure|of course|sounds good|please(?: do)?|go ahead|do it|close it"
        r"|s[iy]+p?|claro(?: que si)?|dale|vale|va|bueno|de una|orale|correcto|exacto|asi es|por supuesto"
        r"|si quiero|por favor|porfa|hazlo|cierrala|cierra|guarda(?:lo)?(?: todo)?|save(?: it| everything)?"
        r"|sim|isso(?: mesmo)?|com certeza|pode(?: sim| ser)?|claro que sim|beleza|encerra|salva(?: tudo)?"
        r"|ok|okay|okey|listo|perfecto|perfect|great)")
_NO_RE = re.compile(r"\b(?:no|nope|not|don't|nao|todavia|aun|but|pero|mas|antes|before|first|primero"
                    r"|after|wait|espera\w*|later|yet)\b")


def last_reply(transcript_path: str | None) -> str | None:
    """The last text Claude wrote in this session. "" when it has not answered
    yet, None when there is no transcript to tell by."""
    if not transcript_path:
        return None
    if not Path(transcript_path).exists():
        return ""
    last = ""
    try:
        for rec in _records(transcript_path):
            if rec.get("type") == "assistant":
                last = _record_text(rec).strip() or last or "(no text)"
    except OSError:
        return None
    return last


def says_yes(prompt: str, languages: list[Phrases]) -> bool:
    """A yes and nothing else: "sí, gracias", "ok, dale", 👍. "Sí, pero antes
    agrega el total" and "no, gracias" are not."""
    said = _plain(prompt)
    if len(prompt) > 120 or "?" in prompt or _NO_RE.search(said):
        return False
    clauses = _clauses(prompt)
    if not clauses:
        return prompt.strip()[:1] in ("👍", "👌", "✅")
    return bool(re.search(rf"\b{_YES}\b", said)) and all(
        any(p.agrees(c) for p in languages) for c in clauses)


def asked_to_close(reply: str | None) -> bool:
    """Claude's last message ended in the question, with no other one after it."""
    end = (reply or "")[-250:]
    return any(q in end and "?" not in end.split(q)[-1] for q in CLOSE_QUESTIONS.values())


def active_session_goal(transcript_path: str | None) -> str | None:
    """Return the condition of a /goal still set on this session, else None.

    `/goal <condition>` installs a session-scoped Stop hook that blocks stopping
    until the condition holds, so a goal that is still set will fight a
    deliberate close: the cascade finishes, Stop fires, the goal hook blocks,
    and the model is re-invoked with nothing left to do.

    The condition lives only in Claude Code's in-memory session state — there is
    no goal state file — so the transcript is the sole readable record. Replay
    the /goal invocations in order and keep the last one that SET a goal.

    Blind spot, handled model-side: a goal auto-clears once its condition is
    met, and that leaves no transcript marker. So a True here means "a goal was
    set and never explicitly cleared", NOT "a goal is definitely still live".
    The injected phase tells the model to stay silent when the condition was in
    fact met — nagging after success is the one case the harness rules out.
    """
    if not transcript_path:
        return None
    p = Path(transcript_path)
    if not p.is_file():
        return None
    goal: str | None = None
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if _GOAL_CMD not in line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = _record_text(rec) if isinstance(rec, dict) else ""
                if _GOAL_CMD not in text:
                    continue  # matched inside some other field, not a command
                m = _GOAL_ARGS_RE.search(text)
                args = (m.group(1).strip() if m else "")
                if not args:
                    continue  # bare /goal is a status query
                if args.lower() == "clear":
                    goal = None
                else:
                    goal = args
    except OSError:
        return None
    return goal


# Folder names, without emoji, where a to-do list lives (English and Spanish).
_TODO_FOLDERS = {"home", "casa", "inicio", "to-dos", "todos", "tareas", "pendientes"}


def resolve_todo_files(vault_root: Path, meta_dir: Path) -> list[Path]:
    """Return the vault's canonical to-do file(s), most-specific first.

    Codified 2026-08-07 after a session's to-dos landed only in the session
    file and never reached the to-do list, so the next morning's /rise could
    not see them. The cascade now gets the destination path pre-resolved
    instead of leaving the model to guess where to-dos live.

    Source of truth is `todo_files:` in rise-config.md (the same list /rise
    ranks from), so close and morning always agree. With no config, looks for
    the common names at the vault root, in Meta, and in the home and to-do
    folders, where /meeting-todos and the to-do template put them. The
    priorities note is used only when there is no to-do file: a to-do filed
    there never shows up on the person's list (tickets#9284).
    """
    found: list[Path] = []
    config = meta_dir / "rise-config.md"
    if config.is_file():
        try:
            text = config.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        block = re.search(r"^\s*todo_files:\s*$((?:\n\s*-\s*.+)+)",
                          text, re.MULTILINE)
        if block:
            for line in block.group(1).splitlines():
                item = line.strip().lstrip("-").strip().strip('"').strip("'")
                if not item:
                    continue
                candidate = vault_root / item
                if candidate.is_file():
                    found.append(candidate)
    if not found:
        def exists(path: Path) -> bool:
            try:
                return path.is_file()
            except OSError:
                return False

        try:
            homes = sorted((d for d in vault_root.iterdir()
                            if re.sub(r"[^\w-]+", "", d.name).lower() in _TODO_FOLDERS),
                           key=lambda d: (not re.search("home|casa|inicio", d.name.lower()), d.name))
        except OSError:
            homes = []
        bases = [*homes, vault_root, meta_dir]
        # One personal list, the first there is, so nothing is filed twice.
        mine = [b / n for n in ("✅ Get to-do.md", "Get to-do.md", "✅ Por hacer.md", "Por hacer.md",
                                "To do.md", "TODO.md", "tasks.md") for b in bases]
        found = [p for p in mine if exists(p)][:1]
        found += [b / "Team to-do.md" for b in bases if exists(b / "Team to-do.md")][:1]
        if not found:
            found = [b / n for n in ("Current Priorities.md", "Prioridades Actuales.md")
                     for b in (vault_root, meta_dir) if exists(b / n)]
    return found[:4]


def list_decisions_with_empty_outcome(meta_dir: Path) -> list[str]:
    """Return relative paths of Decisions/ files where Outcome: is blank."""
    decisions_dir = meta_dir / "Decisions"
    if not decisions_dir.is_dir():
        return []
    out = []
    for path in sorted(decisions_dir.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        # Match `Outcome:` followed only by whitespace or a placeholder marker
        if re.search(r"^\s*outcome:\s*(\(pending\)|tbd|—|-|)\s*$",
                     text, re.IGNORECASE | re.MULTILINE):
            out.append(path.name)
    return out[:20]  # cap to keep injected context small


def _known_session_id(session_id: str | None) -> str:
    """The session id, or "" when the hook payload carried none."""
    return "" if not session_id or session_id == "unknown" else session_id


def session_file_stem(timestamp_file: str, worktree: str, session_id: str | None) -> str:
    """`<minute>-<worktree>-<first 8 alphanumerics of the session id>`.

    Minute + worktree alone is NOT unique: every session on a plain checkout
    has worktree `main`, so two parallel sessions closing in the same minute
    were handed the same file and the second wrote over the first (witnessed
    2026-10-01). The tag makes the name distinct and lets a human tell whose
    file it is; ownership itself is the full id in the frontmatter.
    """
    tag = re.sub(r"[^A-Za-z0-9]", "", _known_session_id(session_id))[:8]
    return f"{timestamp_file}-{worktree}-{tag}" if tag else f"{timestamp_file}-{worktree}"


_SESSION_ID_LINE = re.compile(r"^session_id:[ \t]*(.*?)[ \t]*$", re.MULTILINE)


def _owned_by(path: Path, session_id: str) -> bool:
    """True iff the file's frontmatter names `session_id` as its owner."""
    if not session_id:
        return False
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return False
    if not head.startswith("---"):
        return False
    end = head.find("\n---", 3)
    m = _SESSION_ID_LINE.search(head[: end if end != -1 else len(head)])
    return bool(m) and m.group(1).strip("\"'") == session_id


def pre_build_session_shell(
    sessions_dir: Path,
    timestamp_file: str,
    worktree: str,
    timestamp_human: str,
    session_id: str | None = None,
    seeds_elsewhere: bool = False,
) -> Path:
    """Pre-create session file with frontmatter + section headers.

    Model only fills in the body. Returns the absolute path.

    The file is claimed with O_EXCL, so two sessions racing for one name can
    never both get it. An existing file is reused ONLY when its frontmatter
    names this session (a second close in the same minute keeps its partial
    note); a file owned by anyone else is left alone and the next free
    `-2`, `-3`, ... name is claimed instead.
    """
    sessions_dir.mkdir(parents=True, exist_ok=True)
    known = _known_session_id(session_id)
    stem = session_file_stem(timestamp_file, worktree, session_id)
    owner = f"session_id: {json.dumps(known)}\n" if known else ""
    captures_hint = (
        "Writing notes, actionable content. Nothing personal: this vault is "
        "shared, journal seeds go to the member's personal vault."
        if seeds_elsewhere
        else "Journal seeds (verbatim), writing notes, actionable content."
    )
    shell = f"""---
creationDate: {timestamp_human}
type: session
worktree: {worktree}
{owner}session_date: {timestamp_human[:10]}
session_label: "update pending"
---

# Session — {timestamp_human}

## What happened

<!-- Brief summary of the session: what was worked on, what was produced. -->

## Decisions

<!-- New decisions logged this session. Per-decision files in ⚙️ Meta/Decisions/. -->

## Captures

<!-- {captures_hint} -->

## To-dos filed

<!-- Personal vs team, with destination file. -->

## Delegations

<!-- Items handed to others, with drafted message. -->

## Pending / incomplete

<!-- Background tasks, killed runs, items deferred to next session. -->
"""
    for n in range(1, 100):
        path = sessions_dir / (f"{stem}.md" if n == 1 else f"{stem}-{n}.md")
        try:
            # O_BINARY: on Windows a text-mode fd under fdopen's own newline
            # translation would write "\r\r\n". No-op (0) elsewhere.
            fd = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o644,
            )
        except FileExistsError:
            if _owned_by(path, known):
                return path  # this session's own file from an earlier close
            continue  # another session's file: never hand it out
        except OSError as e:
            log_debug(f"failed to create session shell: {e}")
            return path
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(shell)
        except OSError as e:
            log_debug(f"failed to write session shell: {e}")
        return path
    # Unreachable in practice. Raising (not returning a taken path) lets the
    # catch-all in main() surface it instead of handing out someone's file.
    raise RuntimeError(f"no free session file name for {stem} in {sessions_dir}")


def write_marker(
    session_id: str,
    payload: dict,
) -> Path:
    """Write closing-signal marker file for the Stop hook to find."""
    home = Path.home()
    marker_dir = home / ".claude"
    marker_dir.mkdir(parents=True, exist_ok=True)
    marker = marker_dir / f".closing-signal-{session_id}.json"
    try:
        marker.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except OSError as e:
        log_debug(f"failed to write marker: {e}")
    return marker


def path_contains(parent: Path, child: Path) -> bool:
    """True iff `child` is `parent` or sits underneath it.

    Deliberately string/parts based rather than Path.is_relative_to (3.9+) or
    os.path.commonpath (raises on mixed drives): a hook must not crash on an
    exotic path, and a False here only costs an advisory line.
    """
    try:
        pp = os.path.normcase(os.path.abspath(str(parent))).replace("\\", "/")
        cp = os.path.normcase(os.path.abspath(str(child))).replace("\\", "/")
    except (OSError, ValueError):
        return False
    if pp == cp:
        return True
    return cp.startswith(pp.rstrip("/") + "/")


def offsite_vault_warning(vault_root: Path, cwd: Path) -> str:
    """Advisory line when the cascade will write OUTSIDE the working folder.

    resolve_vault_root falls back to $VAULT_ROOT (then cwd) when the current
    folder does not declare its own cascade. That fallback is intended, but it
    is silent: with a global VAULT_ROOT configured, a session in an unrelated
    folder pre-builds its session file inside that other vault, and the model
    is told a "Vault root:" that reads perfectly normal. Naming the mismatch is
    what lets the model stop before it files one project's work in another's.

    Returns "" when the resolution is in-scope (the common case).
    """
    base = collapse_worktree(cwd)
    if path_contains(vault_root, base):
        return ""
    return (
        "\n  ⚠ HETEROTOPIC RESOLUTION — the vault root above is NOT this session's\n"
        f"    working folder ({base}).\n"
        "    This folder does not declare its own cascade, so resolution fell back\n"
        "    to $VAULT_ROOT. Every artifact below will be written into the OTHER\n"
        "    vault. Before writing anything: confirm with the user that this\n"
        "    session's notes belong there. If they do not, STOP and offer to\n"
        "    scaffold this folder (Meta/ + a `## Session End` section in its own\n"
        "    CLAUDE.md) so it owns its cascade — do not silently cross vaults."
    )


# Where this member's journal seeds go (tickets#5721).
#
# Journal seeds are the member's own words: feelings, beliefs, reflections on
# their life or work. The cascade used to append them to THIS vault's Session
# Captures, so a session run inside a shared company vault filed teammates-
# readable personal reflections into the company brain, and /journal (which
# reads the PERSONAL vault's Session Captures) never saw them.
#
# The signal that a vault is the member's own: it holds the journal config the
# daily-journal skill keeps in its Meta folder. A shared work vault has none.
_JOURNAL_CONFIG = "journal-config.md"
# Same shallow search space scripts/heal-journal-guard.py uses for vaults.
_PERSONAL_VAULT_PARENTS = ("Documents", "OneDrive", "Notes", "Obsidian")

SEEDS_HERE = "here"          # this vault is the member's own: unchanged behavior
SEEDS_PERSONAL = "personal"  # shared vault: seeds go to the member's personal vault
SEEDS_HELD = "held"          # shared vault, no personal vault found: write nowhere


def _journal_meta(vault: Path) -> Path | None:
    """The Meta folder of `vault` that holds the daily-journal config, else None.

    That Meta is the one /journal reads Session Captures from. Stat-only on the two standard Meta names: this runs over every folder in
    the home directory, and listing them (Desktop, Downloads, ...) is slow and
    can raise privacy prompts.
    """
    for meta in ("⚙️ Meta", "Meta"):
        try:
            if (vault / meta / _JOURNAL_CONFIG).is_file():
                return vault / meta
        except OSError:
            continue
    return None


def _journals_in(vault: Path) -> bool:
    """True iff the member journals in `vault`."""
    return _journal_meta(vault) is not None


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except (OSError, RuntimeError):
        return False


def _journal_vaults() -> list[Path]:
    """Every vault in the shallow search space that holds a journal config."""
    roots = [Path.home()] + [Path.home() / p for p in _PERSONAL_VAULT_PARENTS]
    found: dict[str, Path] = {}
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except (OSError, RuntimeError):
            continue
        for child in children:
            try:
                if child.name.startswith(".") or not child.is_dir():
                    continue
                if _journals_in(child):
                    found.setdefault(str(child.resolve()).casefold(), child)
            except (OSError, RuntimeError):
                continue
    return list(found.values())


def journal_seeds_destination(
    cwd: Path, vault_root: Path, env_vault_root: str | None
) -> tuple[str, Path | None]:
    """Where this close writes journal seeds: (kind, Session Captures path or None).

    The ONLY proof that a vault is the member's own is the journal config the
    daily-journal skill keeps in it. A Meta folder, $VAULT_ROOT or the lack of
    a team declaration proves nothing: a client vault has all three.

    - The session vault holds the journal config: SEEDS_HERE, unchanged.
    - A personal vault exists elsewhere ($VAULT_ROOT if it holds the config,
      else the ONE vault on the machine that does): SEEDS_PERSONAL.
    - Several candidates, or none while this vault owns its own close (a
      team or client vault): SEEDS_HELD. Never this vault.
    - No journal config anywhere and this vault was reached through the usual
      fallback: the member has not journaled yet and this is their default
      vault, so SEEDS_HERE, as before.
    """
    if _journals_in(vault_root):
        return SEEDS_HERE, None
    personal: Path | None = None
    if env_vault_root:
        env_path = Path(env_vault_root)
        if _journals_in(env_path) and not _same_dir(env_path, vault_root):
            personal = env_path
    candidates: list[Path] = []
    if personal is None:
        candidates = _journal_vaults()
        if len(candidates) == 1 and not _same_dir(candidates[0], vault_root):
            personal = candidates[0]
    meta = _journal_meta(personal) if personal is not None else None
    if meta is not None:
        return SEEDS_PERSONAL, meta / "Session Captures.md"
    if not candidates and find_repo_vault_root(collapse_worktree(cwd)) is None:
        return SEEDS_HERE, None
    return SEEDS_HELD, None


# Every other workspace's vault on this computer (tickets#964).
#
# A close used to file everything said in a session into the vault the session
# ran in. Work for another company said in one company's vault went into that
# company's brain, and a company's work said in the member's personal vault
# never reached the company. The rule: each thing goes to the workspace it
# belongs to. Something for another workspace leaves only on the member's yes,
# and anything unclear is held in the member's personal vault and asked about.
#
# A shared vault is found the way the close finds its own root: a folder that
# declares its own close (find_repo_vault_root) and keeps no journal config.
# Its name is `workspace:` in its CLAUDE.md frontmatter, else the folder name.
_WORKSPACE_KEY_RE = re.compile(
    r"^\s*workspace\s*:\s*[\"']?([^\"'\n]{1,80}?)[\"']?\s*$",
    re.IGNORECASE | re.MULTILINE,
)
_GIT_URL_RE = re.compile(r"^\s*url\s*=\s*(\S+)\s*$", re.MULTILINE)


def _workspace_name(vault: Path) -> str:
    """The name a vault gives its workspace, else its folder name."""
    try:
        text = (vault / "CLAUDE.md").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    match = re.match(r"\A---\s*\n(.*?)\n---", text, re.DOTALL)
    if match:
        key = _WORKSPACE_KEY_RE.search(match.group(1))
        if key and key.group(1).strip():
            return key.group(1).strip()
    return vault.name


def _vault_origin(vault: Path) -> str:
    """The vault's git origin URL, so two copies of one vault count once."""
    git = vault / ".git"
    try:
        if git.is_file():  # a worktree or submodule points at its real git dir
            pointer = git.read_text(encoding="utf-8", errors="replace").strip()
            if pointer.startswith("gitdir:"):
                git = (vault / pointer[7:].strip()).resolve()
                common = git / "commondir"
                if common.is_file():
                    common_dir = common.read_text(encoding="utf-8", errors="replace").strip()
                    git = (git / common_dir).resolve()
        config = git / "config"
        if not config.is_file():
            return ""
        text = config.read_text(encoding="utf-8", errors="replace")
    except (OSError, RuntimeError, ValueError):
        return ""
    section = re.search(r'\[remote "origin"\](.*?)(?:\n\[|\Z)', text, re.DOTALL)
    url = _GIT_URL_RE.search(section.group(1)) if section else None
    return _normalize_origin(url.group(1)) if url else ""


def _normalize_origin(url: str) -> str:
    """host/path of a git remote, so https and ssh spellings of one repo match."""
    url = url.strip().casefold()
    url = re.sub(r"^[a-z+]+://", "", url)          # https://, ssh://, git+ssh://
    url = re.sub(r"^[^@/]+@", "", url)              # git@, user:token@
    url = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", url)  # host:path (scp form) -> host/path
    url = re.sub(r"^([^/:]+):\d+/", r"\1/", url)     # host:port/path -> host/path
    return url.removesuffix("/").removesuffix(".git").rstrip("/")


def _shared_vaults() -> list[Path]:
    """Every folder in the shallow search space that is a shared vault."""
    roots = [Path.home()] + [Path.home() / p for p in _PERSONAL_VAULT_PARENTS]
    found: dict[str, Path] = {}
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except (OSError, RuntimeError):
            continue
        for child in children:
            try:
                if child.name.startswith(".") or not child.is_dir():
                    continue
                if not (child / "CLAUDE.md").is_file() or _journals_in(child):
                    continue
                found_root = find_repo_vault_root(child)
                if found_root is not None and _same_dir(found_root, child):
                    found.setdefault(str(child.resolve()).casefold(), child)
            except (OSError, RuntimeError):
                continue
    return list(found.values())


def other_workspaces(vault_root: Path) -> list[tuple[str, Path | None, list[Path]]]:
    """(name, vault or None, copies) for each other shared vault on this computer.

    The session's own vault is left out, and so is any copy of it. Two copies
    of one workspace (same git origin) with neither being the session's vault
    give (name, None, copies): the close cannot tell which copy is live, so
    nothing is written into either and the item is held.
    """
    own_origin = _vault_origin(vault_root)
    own_name = _workspace_name(vault_root).casefold()
    groups: list[tuple[set[str], list[Path]]] = []
    for vault in _shared_vaults():
        if _same_dir(vault, vault_root):
            continue
        origin = _vault_origin(vault)
        name = _workspace_name(vault).casefold()
        if (own_origin and origin == own_origin) or name == own_name:
            continue  # a copy of the vault this session is in
        keys = {f"name:{name}"} | ({f"origin:{origin}"} if origin else set())
        hit = next((g for g in groups if g[0] & keys), None)
        if hit is None:
            groups.append((keys, [vault]))
        else:
            hit[0].update(keys)
            hit[1].append(vault)
    result: list[tuple[str, Path | None, list[Path]]] = []
    for _keys, copies in groups:
        copies.sort(key=lambda p: str(p))
        single = copies[0] if len(copies) == 1 else None
        result.append((_workspace_name(copies[0]), single, copies))
    result.sort(key=lambda item: item[0].casefold())
    return result


def build_crashed_after_signal_notice(matched: str, err: str) -> str:
    """Fail LOUD when the hook dies AFTER deciding the user is closing.

    The catch-all below exists so a hook bug never blocks the user, and that is
    right. But it returned a passthrough, and a passthrough after a matched
    close signal is indistinguishable from a healthy close: the user says
    "bye", the cascade never runs, and nothing anywhere says why. That is the
    same defect #534 fixed for the KNOWN refusal, left open for the UNKNOWN
    one — and it is not theoretical. A NameError introduced while writing #534
    took exactly this path, and every scenario looked quiet and fine until a
    negative control caught it.

    Only fires once a signal has matched. No signal means the hook has no
    business speaking, and the passthrough stays.
    """
    return (
        f"SESSION CLOSE detected (signal: {matched!r}) — but the close hook "
        f"CRASHED before it could emit the cascade, so NOTHING has been "
        f"written.\n\n"
        f"  Error: {err}\n\n"
        f"This is a bug in the hook itself, not in the vault. TELL THE USER "
        f"PLAINLY that the automatic close did not run — do not report a "
        f"normal close.\n\n"
        f"Then close the session MANUALLY: write the session file, decisions "
        f"and captures by hand per the vault's own close rule, and report the "
        f"error above so it can be fixed. Re-running with "
        f"CLOSING_SIGNAL_DEBUG=1 prints the full trace."
    )


def build_unscaffolded_vault_notice(
    matched: str,
    confidence: str,
    vault_root: Path,
    meta_dir: Path,
    reason: str,
) -> str:
    """Fail LOUD when the resolved vault has nowhere to write.

    Previously this path logged to stderr behind CLOSING_SIGNAL_DEBUG and
    emitted a passthrough: the user said "bye", the cascade did nothing, and
    nothing anywhere said why. A silent no-op and a healthy close are
    indistinguishable from the outside, which is the failure mode this
    codebase treats as the worst one.
    """
    return (
        f"SESSION CLOSE detected (signal: {matched!r}, confidence: {confidence}) — "
        f"but the cascade CANNOT RUN here, so NOTHING has been written.\n\n"
        f"  Resolved vault root: {vault_root}\n"
        f"  Expected Meta dir:   {meta_dir}\n"
        f"  Reason:              {reason}\n\n"
        f"This folder is not scaffolded as a vault, so there is no Sessions/ or\n"
        f"Decisions/ directory to write session artifacts into.\n\n"
        f"TELL THE USER THIS PLAINLY in your closing message — do not report a\n"
        f"normal close, and do not invent somewhere else to write. Then offer\n"
        f"the fix:\n"
        f"  1. Make this folder own its cascade — create {meta_dir}/Sessions/ and\n"
        f"     {meta_dir}/Decisions/, AND add a `## Session End` (or\n"
        f"     `## Session Close`) section to a CLAUDE.md at {vault_root}.\n"
        f"     BOTH are required: the Meta dir alone gives the cascade somewhere\n"
        f"     to write, but only the CLAUDE.md heading makes this folder resolve\n"
        f"     to ITSELF instead of falling back to $VAULT_ROOT.\n"
        f"  2. Or, if these notes belong to an existing vault, point VAULT_ROOT\n"
        f"     at it for this project.\n\n"
        f"Still give the user a normal verbal wrap-up. Just do not claim the\n"
        f"cascade ran."
    )


def build_injected_context(
    confidence: str,
    matched: str,
    timestamp_human: str,
    timestamp_file: str,
    worktree: str,
    vault_root: Path,
    meta_dir: Path,
    session_file: Path,
    decisions_dir: Path,
    captures_file: Path,
    pending_outcomes: list[str],
    is_trivial: bool,
    goal_condition: str | None = None,
    todo_files: list[Path] | None = None,
    offsite_warning: str = "",
    session_id: str | None = None,
    journal_seeds: tuple[str, Path | None] = (SEEDS_HERE, None),
    others: list[tuple[str, Path | None, list[Path]]] | None = None,
) -> str:
    """Compose the system block injected into the model's context.

    Kept under ~600 tokens. All paths pre-resolved. Cascade phases summarized
    inline so the model doesn't need to read a separate rule file.
    """
    if is_trivial:
        kind, home = journal_seeds
        if kind == SEEDS_HELD:
            personal = ("This vault is shared: what they told you about themselves is not "
                        "written anywhere. Say so in one line, so they can keep it.")
        elif kind == SEEDS_PERSONAL and home:
            personal = (f"This vault is shared: what they told you about themselves goes to "
                        f"{home}, never here.")
        else:
            personal = "What they told you about themselves goes there too."
        # A live /goal blocks stopping regardless of how small the session was,
        # so the goal note survives the skip-if-trivial rule.
        return (
            f"SESSION CLOSE detected (signal: {matched!r}, confidence: {confidence}). "
            f"This was a short chat (<5 user messages), so skip the cascade and just "
            f"say a warm goodbye. One exception, for what isn't saved yet, in their "
            f"words: append what they decided or promised to {captures_file}. {personal}"
            + (f"\n\n{offsite_warning}" if offsite_warning else "")
            + _goal_clear_block(goal_condition, trivial=True)
        )

    return (
        f"SESSION CLOSE detected (signal: {matched!r}, confidence: {confidence}, "
        f"language pack matched). Run the FULL cascade.\n\n"
        + _full_cascade_block(
            timestamp_human, timestamp_file, worktree, vault_root,
            meta_dir, session_file, decisions_dir, captures_file,
            pending_outcomes, goal_condition, todo_files=todo_files,
            offsite_warning=offsite_warning, session_id=session_id,
            journal_seeds=journal_seeds, others=others,
        )
    )


def unclear_goodbye_note(matched: str) -> str:
    """For a bare "listo", "gracias" or "ok": the task comes first."""
    asks = " / ".join(f'"{q}"' for q in CLOSE_QUESTIONS.values())
    return (
        f"POSSIBLE SESSION CLOSE (signal: {matched!r}, confidence: ambiguous). "
        f"If you had asked them something, told them to do a step, or work is still "
        f"open, this is their answer, and a goodbye inside a text they want written is "
        f"part of that text: carry on and don't mention closing. Only when "
        f"nothing is pending, end your reply with exactly this question, in their "
        f"language: {asks} Close nothing before they say yes."
    )


def _goal_clear_block(goal_condition: str | None, trivial: bool = False) -> str:
    """Tail block telling the model to hand `/goal clear` back to the user.

    Empty string when this session never set a goal — no goal, no nag.
    """
    if not goal_condition:
        return ""
    cond = " ".join(goal_condition.split())
    if len(cond) > 160:
        cond = cond[:157] + "..."
    if trivial:
        instruction = "End your goodbye with one plain line asking them to type:"
    else:
        instruction = (
            'Add one plain line to the PHASE 4 summary, after "Anything I '
            'missed?", asking them to type:'
        )
    return f"""

PHASE 4b — CLEAR THE SESSION GOAL (fires only because this session set one):
  Goal on record: "{cond}"

`/goal` installed a session-scoped Stop hook that blocks stopping until that
condition holds. A close is a deliberate EARLY stop, so unless the condition is
actually met the goal hook will block this close and re-invoke you with nothing
left to do — the loop the user is trying to end.

You CANNOT clear it yourself: `/goal` is a client-side command with no tool
behind it. Only the user can. {instruction}

  /goal clear

EXCEPTION — if the goal's condition was genuinely MET this session, it already
auto-cleared. Say nothing. Telling the user to clear a goal that succeeded is
the one case the harness explicitly rules out."""


def vault_in_git_repo(vault_root: Path) -> bool:
    """True when the vault sits inside a git work tree (a `.git` folder or file in
    it or in a folder above it), after following symlinks the way `git -C` does,
    so this agrees with the close gate. A vault kept as a plain folder returns False."""
    try:
        root = vault_root.resolve()
    except OSError:
        root = vault_root.absolute()
    return any((d / ".git").exists() for d in (root, *root.parents))


_SHARED_VAULT_SEEDS_RULE = """    THIS VAULT IS SHARED (a team or client brain), so it never holds them.
    A journal seed here is anything personal the member said: a feeling,
    their health, family or relationships, their own life or career, a
    reflection on themselves. Split a mixed message: the work part is filed
    in this vault as usual, the personal sentence goes, word for word, ONLY
    where the journal seeds line above says. When unsure whether something
    is personal, treat it as a journal seed. None of it goes into this
    vault's session file, Captures, Decisions or to-dos, not even reworded.
"""


def _journal_seeds_block(
    journal_seeds: tuple[str, Path | None], vault_root: Path, timestamp_human: str
) -> tuple[str, str, str]:
    """(pre-resolved line, Phase 1 rule, Phase 2 step) for journal seeds.

    SEEDS_HERE returns the text the cascade always had, so a member's own
    vault closes exactly as before.
    """
    kind, path = journal_seeds
    if kind == SEEDS_PERSONAL and path is not None:
        return (
            f"  Journal seeds:    {path}  (the member's personal vault)\n",
            _SHARED_VAULT_SEEDS_RULE,
            f"""  • Append journal seeds to the journal seeds file above, under
    "## {timestamp_human[:10]} — from a session in {vault_root.name}", one
    bullet each: their exact words in quotes, tagged [emotional], so their
    next journal entry picks them up. Nothing personal goes into this vault.
""",
        )
    if kind == SEEDS_HELD:
        return (
            "  Journal seeds:    (held: no personal vault found on this machine)\n",
            _SHARED_VAULT_SEEDS_RULE,
            """  • Write journal seeds NOWHERE: not in this vault, not in any other file.
    Show them to the member in the close summary, word for word, and say
    plainly: "These are yours, so I kept them out of the shared brain. I
    couldn't find your personal brain on this computer. Tell me which
    folder it is and I'll set VAULT_ROOT to it, so next time they go
    straight to your journal."
""",
        )
    return "", "", "  • Append journal seeds to Captures.\n"


def _personal_vault(vault_root: Path, journal_seeds: tuple[str, Path | None]) -> Path | None:
    """The member's personal vault for this close, or None when none was found."""
    kind, path = journal_seeds
    if kind == SEEDS_HERE:
        return vault_root
    if kind == SEEDS_PERSONAL and path is not None:
        return path.parent.parent
    return None


def _workspace_routing_block(
    vault_root: Path,
    journal_seeds: tuple[str, Path | None],
    others: list[tuple[str, Path | None, list[Path]]],
    timestamp_human: str,
) -> tuple[str, str, str]:
    """(pre-resolved lines, Phase 1 rule, Phase 2 step) for tickets#964.

    Empty for a member with one vault, working in it: their close is unchanged.
    """
    shared = journal_seeds[0] != SEEDS_HERE
    if not shared and not others:
        return "", "", ""
    here = _workspace_name(vault_root)
    personal = _personal_vault(vault_root, journal_seeds)
    lines = [f"  This workspace:   {here}  ({'shared' if shared else 'personal'}): {vault_root}"]
    personal_meta = _journal_meta(personal) if personal is not None else None
    if personal is not None and shared:
        meta = personal_meta or find_meta_dir(personal)
        todos = resolve_todo_files(personal, meta)
        lines.append(f"  Personal brain:   {personal}")
        if todos:
            lines.append(f"    its to-dos:     {todos[0]}")
        about = meta / "About Me.md"
        if about.is_file():
            lines.append(f"    About Me:       {about}")
    elif personal is None:
        lines.append("  Personal brain:   (not found on this computer)")
    for name, vault, copies in others:
        if vault is None:
            where = ", ".join(str(c) for c in copies)
            lines.append(f"  Other workspace:  {name}  (several copies on this computer, so never")
            lines.append(f"                    written into; tell the member which to remove: {where})")
            continue
        meta = find_meta_dir(vault)
        todos = resolve_todo_files(vault, meta)
        lines.append(f"  Other workspace:  {name}: {vault}")
        lines.append(f"    its Captures:   {meta / 'Session Captures.md'}")
        if todos:
            lines.append(f"    its to-dos:     {todos[0]}")
    if personal is not None:
        holding = (personal_meta or find_meta_dir(personal)) / "Session Captures.md"
        lines.append(f"  Needs a home:     {holding}  (under \"## Needs a home\")")
    else:
        lines.append("  Needs a home:     (no personal brain found: hold in the close summary only)")
    pre = "\n".join(lines) + "\n"

    personal_rule = (
        "      file it in the personal brain above: their to-dos and errands in its\n"
        "      to-do file, facts about them in About Me, never in this vault."
        if shared and personal is not None else
        "      it stays out of every shared vault." if shared else
        "      it stays here, as usual."
    )
    only = (
        f"Only {here}'s own work is filed in this vault." if shared
        else "Only the member's own things are filed in this personal vault."
    )
    rule = f"""  • Where each thing goes. Before filing anything, decide whose it is,
    in this order. First: is it the member's own life, or work? (The journal
    seeds rule decides that, and an unsure one is theirs.) Then, for work:
    which workspace? {only}
    - The member's own life (feelings, health, family, their own to-dos and
      errands, facts about them, people in their life):
{personal_rule}
    - Work for ANOTHER workspace (one listed above, or one they belong to that
      is not on this computer): never write it into that vault or this one
      without the member's yes. Hold it, tagged with the workspace it seems
      to belong to, and ask "Add these to <name>?"
    - Work, and not sure which workspace: hold it untagged and ask
      "Where does this go?", naming the workspaces above as the choices.
      A wrong guess into a shared vault cannot be taken back.
    ASK BEFORE PHASE 2, in one message listing every held item word for word,
    and WAIT for the answer, as in Phase 0b. If everything belongs here, say
    nothing about this. This vault's to-do file and Captures take only what
    belongs here. A team broadcast goes only to this workspace, never another
    one, unless the member said yes to it here.
"""
    inbox_script = Path(__file__).resolve().parent.parent / "scripts" / "needs-a-home.py"
    if personal is not None:
        hold = (f"""  • Write the items the member did not place under "## Needs a home —
    {timestamp_human[:10]} (from a session in {here})" in the Needs a home
    file, one bullet each, word for word, ending with [for: <workspace>] or
    [unsure].""")
        if inbox_script.is_file():
            hold += f"""
    Then, for each of them, run this once (the item as one JSON object on
    stdin, never on the command line; leave out "for" when unsure), so the
    member can also place it from their desktop app (exactly these three
    lines, each starting at the left edge, the last one alone on its line):
python3 {shlex.quote(str(inbox_script))} add <<'NEEDS_A_HOME_ITEM'
{{"kind": "todo or note", "text": "<their words>", "for": "<workspace>", "from": {json.dumps(here)}}}
NEEDS_A_HOME_ITEM"""
    else:
        hold = """  • Items the member did not place are written NOWHERE: list them in the
    close summary, word for word."""
    step = hold + """
    For each answer the member gave before Phase 2:
    - yes to a workspace listed above with a path: append the items to that
      workspace's to-do file (to-dos) or Captures (the rest);
    - a workspace not on this computer: keep them held; the member places
      them from their desktop app or by hand;
    - no, or no answer: keep them held.
    Every file written outside this vault (the personal brain, another
    workspace) is committed in ITS vault, if that vault is a git
    repository, with explicit paths only, the same way as Phase 2b.
    Phase 4 adds "Held N for you to place." when any are held.
"""
    return pre, rule, step


def _team_broadcast_block() -> str:
    """The team message, only for someone who installed that companion skill."""
    skill = Path.home() / ".claude" / "skills" / "team-broadcast"
    if not (skill / "scripts" / "auto-send.py").is_file():
        return ""
    return f"""PHASE 1.8 — TEAM BROADCAST (after the Phase 2 writes):
The team-broadcast skill is installed. If this session shipped, decided or
unblocked something the team should know about, post the plain recap this
conversation already showed the user, once per workspace it matters to:

  python3 "{skill / 'scripts' / 'auto-send.py'}" <workspace> \\
    --trigger session-close --body-file <file>

Skip it for housekeeping, for anything personal (journaling, coaching,
calendar, finance), or if it was already sent. Use --dry-run first when unsure.
If it fails, say so in the summary. Mention where you posted there too.
"""


def _full_cascade_block(
    timestamp_human: str,
    timestamp_file: str,
    worktree: str,
    vault_root: Path,
    meta_dir: Path,
    session_file: Path,
    decisions_dir: Path,
    captures_file: Path,
    pending_outcomes: list[str],
    goal_condition: str | None = None,
    todo_files: list[Path] | None = None,
    offsite_warning: str = "",
    session_id: str | None = None,
    journal_seeds: tuple[str, Path | None] = (SEEDS_HERE, None),
    others: list[tuple[str, Path | None, list[Path]]] | None = None,
) -> str:
    """The reusable cascade-instruction block."""
    pending = ", ".join(pending_outcomes) if pending_outcomes else "(none)"
    seeds_line, seeds_rule, seeds_phase2 = _journal_seeds_block(
        journal_seeds, vault_root, timestamp_human
    )
    try:
        routing_lines, routing_rule, routing_phase2 = _workspace_routing_block(
            vault_root, journal_seeds, others or [], timestamp_human
        )
    except Exception as exc:  # never lose the close over the routing block
        log_debug(f"workspace routing block failed: {exc!r}")
        routing_lines, routing_rule, routing_phase2 = "", "", ""
    # A decision file names no session in its filename, so on a shared checkout
    # the close commit (session-end-hook.sh) and the close gate
    # (verify-session-close-cascade.py) can only tell this session's decisions
    # from a parallel session's by an owner line in the frontmatter.
    known_id = session_id if session_id and session_id != "unknown" else ""
    decision_owner = (
        f"; frontmatter carries session_id: {json.dumps(known_id)}"
        if known_id else ""
    )
    # Pre-resolve the to-do destination the same way the Time Tracking surface
    # is resolved: the model trusts the injected path instead of inferring it.
    if todo_files:
        todo_line = "  To-do file(s):    " + "\n                    ".join(
            str(p) for p in todo_files
        )
        todo_phase2 = f"""  • APPEND every new to-do to the to-do file(s) resolved above, under a
    dated heading ("## <source> — YYYY-MM-DD"). Writing a to-do ONLY into
    the session file does not count as filing it: /rise ranks from the
    to-do file, so anything that stops at the session file is invisible
    the next morning. Each line self-contained (context prefix in
    brackets + wikilink or path) and marked 🔴 if it blocks something.
    Deferred/incomplete items from Phase 0b go here too, with their reason.
    To-dos from a journal entry (/journal) are not filed here: its review
    list already added the ones the user kept, and the rest stay out of the
    to-do file and the session note."""
    else:
        todo_line = ("  To-do file(s):    (none found — create one at the vault root "
                     "and list it under todo_files: in rise-config.md)")
        todo_phase2 = ("""  • No to-do file resolved. Write the to-dos into the session file AND
    tell the user their to-dos have nowhere durable to land.""")
    # Pre-resolve the Time Tracking surface (codified 2026-05-14). The Phase 1
    # bullet used to say "if vault uses it" and require the model to infer
    # presence; that produced a false-negative when the model checked the
    # wrong directory. Resolving here mirrors the pattern for session_file +
    # captures_file: the model trusts the injected path, no inference.
    time_tracking_file = meta_dir / "Time Tracking.md"
    if time_tracking_file.is_file():
        tt_line = (
            f"  Time tracking:    {time_tracking_file}  "
            f"(append today's entry under a ## YYYY-MM-DD heading; create the heading if missing)"
        )
    else:
        tt_line = "  Time tracking:    (not in this vault, skip the time-tracking step)"

    # Phase 0a is self-healing: the deterministic runner is an OPTIONAL,
    # separately-installed vault script. Reference it only when it actually
    # exists; otherwise tell the model to run the aggregators by hand. Before
    # 2026-06-07 the cascade hard-referenced session-close-runner.sh as mandatory
    # and claimed skipping it "guaranteed a Stop-hook block" — but the runner
    # shipped without its script and the verify hook is opt-in, so every vault
    # without the script was pointed at a missing file as the "single most
    # important step."
    runner = meta_dir / "scripts" / "session-close-runner.sh"
    # The runner writes a report of THIS session's own when it is told the id,
    # and the close gate checks that report, so another session's run cannot
    # clear this one. "unknown" is main()'s placeholder, not an id; anything but
    # a plain token is left off rather than put into a shell command and a path.
    runner_session = runner_session_arg(session_id)
    session_note = (
        "\nKeep the --session argument: it scopes the report to this session, and\n"
        "another session's run does not clear this session's close gate.\n"
        if runner_session else ""
    )
    if runner.is_file():
        phase_0a = f"""PHASE 0a — RUN THE CANONICAL RUNNER FIRST. One bash call runs the
deterministic aggregation (Phases 0c-0e + the session/decision aggregators) and
writes the report the optional verify-session-close-cascade Stop hook checks. It
runs whichever sub-scripts are installed and skips the rest (never fatal):

  bash "{runner}"{runner_session}
{session_note}
After it finishes, walk the remaining Phases (0b -> 1 -> 2 -> 2b -> 4) below. Do
NOT re-walk 0c/0d/0e by hand — the runner already did those."""
    else:
        phase_0a = f"""PHASE 0a — DETERMINISTIC AGGREGATION (run by hand; the canonical
runner is not installed in this vault — expected on vaults that predate it or
have not re-synced scripts, and NOT a blocker). Run whichever of these exist
under "{meta_dir}/scripts/", each non-fatal, with VAULT_ROOT set:
  - aggregate-sessions.py    (refreshes Last Session.md)
  - aggregate-decisions.py   (refreshes the Decision Log)
Then walk Phases 0b -> 1 -> 2 -> 2b -> 4 below."""
    # Phase 2b depends on how the vault keeps its history. A vault inside a git
    # work tree commits its close artifacts (vault-safe-commit.sh). A vault kept
    # as a plain folder has nothing to commit: its off-machine copy is made some
    # other way, and the vault can name that step in
    # <Meta>/scripts/session-close-offsite.sh so the close runs it right after the
    # writes instead of leaving them on this machine until the next backup.
    offsite = meta_dir / "scripts" / "session-close-offsite.sh"
    if vault_in_git_repo(vault_root):
        phase_2b = """This vault is a git repository: vault-safe-commit IS YOUR MANUAL JOB
(codified 2026-05-25 after the cascade double-fire incident). You MUST run vault-safe-commit.sh
with explicit paths for every session-close artifact you wrote (session
file + decisions + captures + time-tracking + any rule/inventory edits)
BEFORE drafting the goodbye. The verify-session-close-cascade Stop hook
checks for uncommitted session-close artifacts and BLOCKS the close if
any are present — earlier docs said the post-Stop hook would auto-commit
this, which was wrong: the verify hook fires BEFORE the post-Stop hook,
so trusting auto-commit causes a hard block + forced re-run.

The post-Stop hook handles ONLY: aggregators (aggregate-sessions.py /
aggregate-decisions.py), retention cleanup (moves notes >7d to Archive), worktree-archive
preparation. It does NOT auto-commit; that is Phase 2b above and it is
your job before goodbye."""
    elif offsite.is_file():
        phase_2b = f"""OFF-MACHINE COPY. This vault is not a git repository, so there is nothing
to commit and vault-safe-commit.sh does not apply. After the Phase 2 writes,
run the vault's own off-machine copy so this session's notes leave this
machine now, not at the next scheduled backup:

  bash {shlex.quote(str(offsite))}

Quote its last line in the close summary. If it fails, or says another run is
still going, say so there too; the vault's scheduled backup still runs.

The post-Stop hook handles ONLY: aggregators, retention cleanup (moves notes >7d to Archive)
and worktree-archive preparation."""
    else:
        phase_2b = """NO COMMIT STEP. This vault is not a git repository, so there is nothing to
commit and vault-safe-commit.sh does not apply. Move on.

The post-Stop hook handles ONLY: aggregators, retention cleanup (moves notes >7d to Archive)
and worktree-archive preparation."""
    return f"""SESSION CLOSE — pre-resolved context (use these exact values):

  Timestamp:        {timestamp_human}
  Worktree:         {worktree}
  Vault root:       {vault_root}{offsite_warning}
  Session file:     {session_file}  (already pre-built with frontmatter + headers; fill in the body)
  Decisions dir:    {decisions_dir}  (write per-decision files here, slug-named{decision_owner})
  Captures file:    {captures_file}
{seeds_line}{routing_lines}{todo_line}
{tt_line}
  Decisions with empty Outcome (review for backfill): {pending}

{phase_0a}

PHASE 0b — Incomplete-work gate (DO THIS AFTER 0a, before any writes):
Surface any background tasks still running, pipeline phases killed mid-run,
errors not retried. Ask the user "finish now, or defer?" Wait for their call.
If nothing incomplete: say "No incomplete work" and proceed.

PHASE 1 — Single-pass conversation scan (compose all in memory before writing):
  • Belief shifts: did the user end the session believing something different?
  • Journal seeds: VERBATIM quotes where they revealed a belief, observation,
    or change of mind. Tag emotional ones [emotional]. Never reword.
{seeds_rule}{routing_rule}  • Writing note candidates (if user has a Substack/blog setup): apply kill
    conditions before drafting (no "I did today", no LinkedIn-thought-leader
    tone, no diary, must read as universal observation). Bilingual pair if
    configured.
  • Actionable content: strategy, product insights, partnership leads. File
    to canonical location per the vault map; default to Captures.
  • To-dos: separate personal vs team. Apply self-contained capture rule —
    each task must include a context prefix in brackets, a wikilink, a URL,
    or a file path so it stands alone when surfaced out of session context.
    Skip to-dos from a journal entry (/journal): its review list decided them.
  • To-do reconciliation: check off completed items in Get to-do, team to-do,
    Current Priorities. Match by substance, not exact wording.
  • Decision logging: any new decisions get a per-decision file in Decisions/
    with What/Why/Floor/Stakes/Speed/Outcome.
  • Decision outcome backfill: review the empty-outcome list above; fill in
    Outcomes where this session resolved them.
  • Delegations: items for others get @Name + drafted Slack/WhatsApp/email
    message ready to send.
  • Time tracking entry: append to the Time tracking file resolved above
    (path is authoritative, do NOT search for it or claim it doesn't exist).
    One line, format "HH:MMam - HH:MMam | Category | Brief", inferred from
    conversation. If the resolved path says "(not in this vault, skip)",
    skip this step. Otherwise: append under today's date heading; create
    the heading if missing.

PHASE 2 — Batch writes (one tool-call block, append never overwrite):
  • Fill in the pre-built session file (paths above), and change its
    session_label from "update pending" to a short title of the session.
{todo_phase2}
  • Create per-decision files in Decisions/ as needed.
{seeds_phase2}{routing_phase2}  • Personal vs team firewall: never let personal content leak to a team vault.

PHASE 2b — vault-safe-commit, or the off-machine copy in a vault with no git:
{phase_2b}

{_team_broadcast_block()}
PHASE 4 — Final summary (one line):
"Filed X seeds, Y to-dos (yours: A, delegations: B), Z decisions, checked
off M items. Anything I missed?"

Then say goodbye in the user's primary language, warm, no machinery
narration.{_goal_clear_block(goal_condition)}"""


def main() -> int:
    start = time.time()
    signal_seen: dict[str, str | None] = {"matched": None}
    try:
        hook_input = read_hook_input()
        prompt = (hook_input.get("prompt") or "").strip()
        session_id = hook_input.get("session_id") or "unknown"
        transcript_path = hook_input.get("transcript_path")
        cwd = Path(hook_input.get("cwd") or os.getcwd())

        if not prompt:
            emit_passthrough()
            return 0

        # Skip detection on Stop-hook-feedback prompts. Claude Code injects
        # blocking-hook stderr output as the next "user message" so the model
        # can self-correct. These are NOT user-initiated close signals; letting
        # them through creates a retry-loop where every Stop-hook block spawns
        # a new pre-built session file at a new timestamp.
        #
        # Codified 2026-05-24 after verify-session-close-cascade kept blocking
        # the session close (legitimately — uncommitted session artifacts), and
        # its feedback message contained "claims to close the session" which
        # re-fired this hook's `\bclose\s+(this|the)\s+session\b` regex,
        # spawning stubs at T10-55, T11-00 on each retry. Same bug class as
        # CASCADE-PHASE-SILENT-SKIP: hook-feedback re-injection is not a
        # user-prompt event and must be filtered before any signal detection.
        #
        # Expanded 2026-05-24 (T14 round): the original `startswith` check
        # missed re-injections that arrived with prepended system-reminder
        # context, and `BLOCKED by` was bounded to the first 300 chars which
        # also missed wrapped messages. Now we scan the first ~2KB for any
        # of the distinctive markers, including verifier-hook names that
        # uniquely identify Claude Code feedback re-injection. Same session
        # spawned 6 spurious stubs (T14-16, T14-20, T14-23, T14-25, T14-27,
        # T14-30) before the broader filter shipped.
        prefix = prompt[:2000]
        feedback_markers = (
            "Stop hook feedback:",
            "Hook feedback:",
            "BLOCKED by ",
            "verify-session-close-cascade",
            "verify-discoverability-on-close",
            "verify-cascade",
            # Codified 2026-08-02: automated events are not user speech.
            # A background-agent task-notification carried result text
            # containing "ya fue corregido", which matched the es-pack
            # high_confidence pattern and fired a full cascade mid-session.
            "[SYSTEM NOTIFICATION",
            "<task-notification>",
            "automated background-task event",
        )
        if any(m in prefix for m in feedback_markers):
            log_debug("Stop-hook-feedback prompt, skipping close detection")
            emit_passthrough()
            return 0

        # Resolve the vault root. Priority: (1) the nearest ancestor of cwd
        # that declares its own Session End/Close cascade — even when a
        # global VAULT_ROOT default is configured, so a session rooted in
        # its own vault-shaped repo resolves to itself, not an unrelated
        # default vault; (2) VAULT_ROOT env var; (3) cwd, worktree-collapsed
        # so a close cascade firing inside a worktree never strands
        # artifacts on its throwaway claude/<slug> branch. See
        # _lib/vault_root.py for the full contract.
        vault_root = resolve_vault_root(cwd, os.environ.get("VAULT_ROOT"))

        langs = [
            x.strip() for x in
            os.environ.get("CLOSING_SIGNAL_LANGS", "en,es,pt").split(",")
            if x.strip()
        ]
        packs = load_language_packs(langs)


        custom = load_user_custom_signals(vault_root)
        suppress = load_user_suppress_signals(vault_root)
        custom_only = load_user_custom_only(vault_root)

        confidence, matched = classify_signal(
            prompt, packs, custom, suppress, custom_only
        )
        # Visible to the catch-all below: once a signal matches, going silent
        # on an unexpected error is itself a failure the user must see.
        signal_seen["matched"] = matched

        # Hybrid: ambiguous matches OR no match get a Haiku second look
        if confidence in (None, "ambiguous"):
            if ambiguous_haiku_check(prompt):
                confidence = "high_confidence"
                matched = matched or prompt[:60]

        # The transcript can be long: read it only when the answer depends on it.
        if confidence in (None, "ambiguous"):
            if says_yes(prompt, packs["phrases"]) and asked_to_close(last_reply(transcript_path)):
                confidence, matched = "high_confidence", prompt[:60]
                signal_seen["matched"] = matched
        elif confidence != "explicit" and count_user_messages(transcript_path) <= 1 \
                and last_reply(transcript_path) == "":
            confidence = None  # the first message: "buenas noches" says hello

        if confidence == "ambiguous":
            # Nothing is written and no marker is left: this may be an answer in
            # the middle of a task. Outside a vault there is nothing to save.
            if find_meta_dir(vault_root).is_dir():
                emit_context(unclear_goodbye_note(matched or ""))
            else:
                emit_passthrough()
            return 0

        if confidence is None:
            log_debug(f"no signal match in: {prompt[:80]!r}")
            emit_passthrough()
            return 0

        # Resolve all paths up front. Verify the resolution lands on a real
        # directory before emitting the cascade — a phantom meta_dir sends
        # the model writes that the aggregator will never pick up.
        meta_dir = find_meta_dir(vault_root)
        ok, reason = verify_meta_dir(meta_dir)
        if not ok:
            # Fail LOUD. Skipping the WRITE is right (a phantom meta_dir would
            # swallow the model's writes); skipping in SILENCE is not — the user
            # signalled close and would otherwise get a clean-looking goodbye
            # with no cascade behind it, indistinguishable from a healthy one.
            log_debug(f"meta_dir verification failed, cascade cannot run: {reason}")
            emit_context(build_unscaffolded_vault_notice(
                matched=matched or "", confidence=confidence,
                vault_root=vault_root, meta_dir=meta_dir, reason=reason,
            ))
            return 0
        sessions_dir = meta_dir / "Sessions"
        decisions_dir = meta_dir / "Decisions"
        captures_file = meta_dir / "Session Captures.md"
        todo_files = resolve_todo_files(vault_root, meta_dir)
        journal_seeds = journal_seeds_destination(
            # vault-root-ok: names the member's PERSONAL vault, not this session's root; trusted only when it holds a journal config
            cwd, vault_root, os.environ.get("VAULT_ROOT")
        )
        try:
            others = other_workspaces(vault_root)
        except Exception as exc:  # a strange folder never costs the member their close
            log_debug(f"workspace scan failed, routing to other vaults skipped: {exc!r}")
            others = []

        worktree = derive_worktree(cwd)
        now = datetime.now()
        timestamp_human = now.strftime("%Y-%m-%d %H:%M")
        timestamp_file = now.strftime("%Y-%m-%dT%H-%M")

        user_msg_count = count_user_messages(transcript_path)
        is_trivial = user_msg_count < 5

        # Pre-build session file shell unless trivial. The name carries the
        # session id: minute + worktree alone collides across parallel
        # sessions on the same checkout (see session_file_stem).
        session_file = sessions_dir / (
            session_file_stem(timestamp_file, worktree, session_id) + ".md"
        )
        if not is_trivial:
            session_file = pre_build_session_shell(
                sessions_dir, timestamp_file, worktree, timestamp_human,
                session_id, seeds_elsewhere=journal_seeds[0] != SEEDS_HERE,
            )

        # Pre-fetch decisions with empty outcomes
        pending_outcomes = []
        if not is_trivial:
            pending_outcomes = list_decisions_with_empty_outcome(meta_dir)

        # Write marker for Stop hook
        write_marker(session_id, {
            "timestamp": timestamp_human,
            "timestamp_file": timestamp_file,
            "matched_signal": matched,
            "confidence": confidence,
            "language_packs": langs,
            "worktree": worktree,
            "vault_root": str(vault_root),
            "meta_dir": str(meta_dir),
            "session_file": str(session_file),
            "user_msg_count": user_msg_count,
            "is_trivial": is_trivial,
            "elapsed_ms": int((time.time() - start) * 1000),
        })

        context = build_injected_context(
            confidence=confidence,
            matched=matched or "",
            timestamp_human=timestamp_human,
            timestamp_file=timestamp_file,
            worktree=worktree,
            vault_root=vault_root,
            meta_dir=meta_dir,
            session_file=session_file,
            decisions_dir=decisions_dir,
            captures_file=captures_file,
            pending_outcomes=pending_outcomes,
            is_trivial=is_trivial,
            goal_condition=active_session_goal(transcript_path),
            todo_files=todo_files,
            offsite_warning=offsite_vault_warning(vault_root, cwd),
            session_id=session_id,
            journal_seeds=journal_seeds,
            others=others,
        )
        emit_context(context)
        log_debug(f"injected context for {confidence} signal in {int((time.time() - start) * 1000)}ms")
        return 0
    except Exception as e:  # never block the user on hook errors
        log_debug(f"unexpected error: {e!r}")
        # Never block — but never go SILENT once a close signal has matched.
        if signal_seen["matched"] is not None:
            try:
                emit_context(build_crashed_after_signal_notice(
                    signal_seen["matched"], f"{type(e).__name__}: {e}"
                ))
                return 0
            except Exception:  # notice itself failed — fall through, still never block
                log_debug("failed to emit crash notice")
        emit_passthrough()
        return 0


if __name__ == "__main__":
    # Windows cp1252-console safety (ai-brain-starter#313; hooks/ sweep #314).
    # A hook that print()s non-ASCII raises UnicodeEncodeError on a cp1252
    # console: the gate then fails silently OPEN, or denies the tool call with
    # no legible cause. Idempotent; a no-op on an already-UTF-8 console.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
