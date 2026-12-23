#!/usr/bin/env python3
"""
UserPromptSubmit hook: when the prompt names a CRM person whose card has
a [[5 Love Languages]] section, inject that section as additionalContext
so the assistant uses it when drafting messages, planning gifts, choosing
how to apologize, or designing any relational interaction.

Pattern: vault-context.py. UserPromptSubmit → check prompt → optionally
inject additionalContext → exit 0 always (never block).

Vault root auto-detection (in order):
  1. Walk up from cwd looking for any `CRM/` or `👤 CRM/` folder, or for
     `⚙️ Meta/Current Priorities.md` (a `.claude/worktrees/<slug>` checkout
     starts the walk at its vault)
  2. The shared resolver (`_lib/vault_root.py`): the vault cwd sits in, and
     the VAULT_ROOT env var only as its last fallback
  3. Silent exit if not found

CRM folder name auto-detection:
  - `👤 CRM/` (emoji prefix, vault default)
  - `CRM/` (plain)
  - Override via CRM_DIR_NAME env var

Index cache: ~/.claude/.love-language-index.json. Rebuilt when the newest
CRM .md file is newer than the cache, or when the cache is >1 day old.

Name matching:
  - Filename without .md (canonical name)
  - Any alias declared in frontmatter `aliases:` list (skips phone numbers)
  - First-name match ONLY if globally unique across the CRM
  - Accent-insensitive, case-insensitive

Wire into settings.json under hooks.UserPromptSubmit:
    {
      "type": "command",
      "command": "python3 ${CLAUDE_PLUGIN_ROOT}/hooks/inject-love-language-context.py"
    }

Bypass: set env var LOVE_LANGUAGE_HOOK_DISABLE=1 to suppress.
"""
import json
import os
import re
import sys
import time
import unicodedata
from typing import Optional, List, Dict

from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from _lib.session_echo import should_emit  # noqa: E402
except Exception:  # fail-open: without it every prompt naming someone gets their section, as before
    def should_emit(key, payload, session_id):  # type: ignore
        return True
try:
    from _lib.vault_root import collapse_worktree, vault_root_for  # noqa: E402
except Exception:  # fail-open: a context-injector must never break a prompt
    def collapse_worktree(path):  # type: ignore
        return path

    def vault_root_for(target):  # type: ignore
        return None

INDEX_PATH = os.path.expanduser("~/.claude/.love-language-index.json")
INDEX_MAX_AGE_SEC = 60 * 60 * 24  # 1 day
MAX_INJECTED_PEOPLE = 5  # cap to avoid context bloat
CRM_DIR_CANDIDATES = ["👤 CRM", "CRM"]
# templates/CRM-examples/example-author-maintainer.md, as it ships.
EXAMPLE_NOT_FILLED_IN = ("- Quality time — 35%\n- Words of affirmation — 25%\n- Physical touch — 20%\n"
                         "- Acts of service — 15%\n- Receiving gifts — 5%", "*Source: replace with where this came from")


def strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s)
        if unicodedata.category(c) != "Mn"
    )


def normalize(s: str) -> str:
    return strip_accents(s).lower().strip()


def find_vault_root() -> Optional[str]:
    """Return the vault root path, or None if not found.

    Found from the session's own folder first; $VAULT_ROOT only as the fallback, through the shared resolver
    (`_lib/vault_root.py`), so a VAULT_ROOT set for one vault never answers with its people for a session working in
    another (MYC-3529).
    """
    # Walk up from cwd looking for any CRM folder or the canonical meta file. A session in a worktree checkout of the
    # vault starts at the vault itself: the checkout carries its own copy of the CRM, which may be behind.
    cur = str(collapse_worktree(Path(os.getcwd())))
    for _ in range(8):
        for name in CRM_DIR_CANDIDATES:
            if os.path.isdir(os.path.join(cur, name)):
                return cur
        if os.path.isfile(os.path.join(cur, "⚙️ Meta", "Current Priorities.md")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    root = vault_root_for(Path(os.getcwd()))
    return str(root) if root is not None and os.path.isdir(root) else None


def find_crm_dir(vault_root: str) -> Optional[str]:
    """Locate the CRM folder inside the vault."""
    override = os.environ.get("CRM_DIR_NAME")
    candidates = [override] if override else []
    candidates.extend(CRM_DIR_CANDIDATES)
    for name in candidates:
        if not name:
            continue
        path = os.path.join(vault_root, name)
        if os.path.isdir(path):
            return path
    return None


def extract_love_language_section(content: str) -> Optional[str]:
    """Return the markdown section starting at a [[5 Love Languages]] heading.

    Handles both H2-style (## [[5 Love Languages]]) and Roam-template-style
    (  * [[5 Love Languages]] indented bullet). Stops at the next heading
    or sibling top-level bullet.

    A card copied from the kit's example has the title without brackets. That one
    counts when there is no bracketed one, alone on its line (it is also the name of
    a book), and once the example's own numbers are gone: they are nobody's.
    """
    lines = content.splitlines()
    section_lines = []
    in_section = False
    indent_anchor: Optional[str] = None

    for line in lines:
        if not in_section:
            if re.match(r"^#{2,3}\s+\[\[5 Love Languages\]\]", line):
                in_section = True
                section_lines.append(line)
                indent_anchor = None
                continue
            m = re.match(r"^(\s*)\*\s+\[\[5 Love Languages\]\]\s*$", line)
            if m:
                in_section = True
                section_lines.append(line)
                indent_anchor = m.group(1)
                continue
        else:
            if re.match(r"^#{1,3}\s", line) and "[[5 Love Languages]]" not in line:
                break
            if indent_anchor is not None:
                m = re.match(r"^(\s*)\*\s", line)
                if m and len(m.group(1)) == len(indent_anchor):
                    break
            section_lines.append(line)

    if not section_lines:
        m = re.search(r"^#{2,3}[ \t]+5 Love Languages[ \t]*$\n((?:(?!#{1,3}\s).*(?:\n|\Z))*)", content, re.M)
        if not m or not m[1].strip() or all(sample in m[0] for sample in EXAMPLE_NOT_FILLED_IN):
            return None
        section_lines = m[0].splitlines()
    while section_lines and not section_lines[-1].strip():
        section_lines.pop()
    return "\n".join(section_lines)


def parse_frontmatter_aliases(content: str) -> List[str]:
    """Return aliases declared in YAML frontmatter (inline-list or block-list)."""
    if not content.startswith("---"):
        return []
    end = content.find("\n---", 4)
    if end < 0:
        return []
    fm = content[4:end]
    aliases: List[str] = []
    in_aliases = False
    for line in fm.splitlines():
        if re.match(r"^aliases\s*:\s*\[", line):
            inside = re.search(r"\[(.*?)\]", line)
            if inside:
                for item in inside.group(1).split(","):
                    val = item.strip().strip('"').strip("'")
                    if val:
                        aliases.append(val)
            in_aliases = False
            continue
        if re.match(r"^aliases\s*:\s*$", line):
            in_aliases = True
            continue
        if in_aliases:
            m = re.match(r"^\s+-\s+(.+)$", line)
            if m:
                val = m.group(1).strip().strip('"').strip("'")
                if val:
                    aliases.append(val)
            else:
                in_aliases = False
    return aliases


def build_index(crm_dir: str) -> dict:
    """Scan CRM folder and build {canonical_name: {section, aliases, first_name}}."""
    index: Dict[str, dict] = {}
    if not os.path.isdir(crm_dir):
        return {"_built_at": time.time(), "people": {}}
    for entry in os.scandir(crm_dir):
        if not entry.is_file() or not entry.name.endswith(".md"):
            continue
        canonical = entry.name[:-3]
        try:
            with open(entry.path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception:
            continue
        section = extract_love_language_section(content)
        if not section:
            continue
        aliases = parse_frontmatter_aliases(content)
        clean_aliases = [a for a in aliases if not a.startswith("+") and len(a) > 1]
        first_name = canonical.split()[0]
        index[canonical] = {
            "section": section,
            "aliases": clean_aliases,
            "first_name": first_name,
        }
    return {"_built_at": time.time(), "people": index, "_crm_dir": crm_dir}


def load_or_rebuild_index(crm_dir: str) -> dict:
    """Return the people index, rebuilding the cache when stale."""
    need_rebuild = True
    cache: Optional[dict] = None
    if os.path.exists(INDEX_PATH):
        try:
            with open(INDEX_PATH, "r", encoding="utf-8") as f:
                cache = json.load(f)
            built_at = cache.get("_built_at", 0)
            cached_crm_dir = cache.get("_crm_dir")
            age = time.time() - built_at
            if age < INDEX_MAX_AGE_SEC and cached_crm_dir == crm_dir:
                crm_mtime = max(
                    (e.stat().st_mtime for e in os.scandir(crm_dir) if e.name.endswith(".md")),
                    default=0,
                )
                if crm_mtime <= built_at:
                    need_rebuild = False
        except Exception:
            need_rebuild = True

    if need_rebuild:
        cache = build_index(crm_dir)
        try:
            os.makedirs(os.path.dirname(INDEX_PATH), exist_ok=True)
            with open(INDEX_PATH, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return cache or {"_built_at": 0, "people": {}}


def find_matches(prompt: str, index: dict) -> List[str]:
    """Return canonical names whose person-tokens appear in the prompt."""
    people: Dict[str, dict] = index.get("people", {})
    if not people:
        return []

    first_name_counts: Dict[str, int] = {}
    for info in people.values():
        key = normalize(info["first_name"])
        first_name_counts[key] = first_name_counts.get(key, 0) + 1

    p_norm = " " + normalize(prompt) + " "
    matches: List[str] = []

    for canonical, info in people.items():
        candidates = [canonical] + info.get("aliases", [])
        fn = info["first_name"]
        if first_name_counts.get(normalize(fn), 0) == 1:
            candidates.append(fn)
        for cand in candidates:
            cand_norm = normalize(cand)
            if not cand_norm or len(cand_norm) < 3:
                continue
            pattern = r"\b" + re.escape(cand_norm) + r"\b"
            if re.search(pattern, p_norm):
                matches.append(canonical)
                break

    seen = set()
    uniq: List[str] = []
    for c in matches:
        if c not in seen:
            seen.add(c)
            uniq.append(c)
        if len(uniq) >= MAX_INJECTED_PEOPLE:
            break
    return uniq


def main() -> None:
    if os.environ.get("LOVE_LANGUAGE_HOOK_DISABLE") == "1":
        sys.exit(0)
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    prompt = payload.get("prompt", "") or ""
    if not prompt.strip():
        sys.exit(0)

    vault_root = find_vault_root()
    if not vault_root:
        sys.exit(0)
    crm_dir = find_crm_dir(vault_root)
    if not crm_dir:
        sys.exit(0)

    index = load_or_rebuild_index(crm_dir)
    # tickets#8403 — a person whose section was added earlier in this session, unchanged since, is still in the
    # conversation: added once, again when the card changes or after a compaction (pre-compact-context.py).
    session_id = payload.get("session_id")
    named = find_matches(prompt, index)
    matches = [
        canonical for canonical in named
        if should_emit(f"love-language:{crm_dir}/{canonical}", index["people"][canonical]["section"], session_id)
    ]
    unchanged = [canonical for canonical in named if canonical not in matches]
    if not matches and not unchanged:
        sys.exit(0)

    parts = [
        "[love-language-context] CRM love language data for the people named in this prompt.",
        "USE this when drafting messages, planning gifts, choosing how to apologize, or",
        "designing any relational interaction with them — match the channel of care they",
        "actually receive love through, not the one you would default to.",
        "",
    ] if matches else ["[love-language-context]"]
    for canonical in matches:
        info = index["people"][canonical]
        parts.append(f"=== {canonical} ===")
        parts.append(info["section"])
        parts.append("")
    if unchanged:
        # Each with its card, for a conversation rewound to before it was added.
        cards = [f"{name} ({os.path.relpath(os.path.join(crm_dir, name + '.md'), vault_root)})" for name in unchanged]
        parts.append(
            "Already in this conversation, unchanged since they were added (read the card if it is not above): "
            + ", ".join(cards) + "."
        )

    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n".join(parts),
        }
    }
    print(json.dumps(out))
    sys.exit(0)


if __name__ == "__main__":
    # Windows cp1252-console safety (ai-brain-starter#313): the people's sections are printed as they are in the
    # notes, accents and emoji included. Idempotent; a no-op on an already-UTF-8 console.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    main()
