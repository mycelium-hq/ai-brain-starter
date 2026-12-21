#!/usr/bin/env python3
"""
aggregate-decisions.py — rebuild Decision Log.md from {VAULT}/⚙️ Meta/Decisions/*.md

Sister script to aggregate-sessions.py. Same rationale: concurrent
worktrees racing on Decision Log.md writes silently clobbered entries.
Fix: each decision lives in its own file in Decisions/, this script
rebuilds Decision Log.md by concatenating all decision files in reverse
chronological order.

Rotation (added 2026-05-03 after Decision Log hit 351 KB / +4600 lines/month):
  Inline = (decisions within last N months) ∪ (any decision with outcome:
  pending), regardless of age. Pending decisions never rotate out — they
  stay live as accountability surfaces (Brené veto). Closed-outcome
  decisions older than the window move to Decision Log Archive.md.
  Source files in Decisions/ are immutable; rotation is at output time.
  Default window: 6 months. Override via --inline-window-months.

Usage:
  python3 aggregate-decisions.py                # vault auto-detected from script location
  python3 aggregate-decisions.py --dry-run
  python3 aggregate-decisions.py --no-legacy
  python3 aggregate-decisions.py --inline-window-months 12
  VAULT_ROOT_FORCE=1 VAULT_ROOT=/other/vault python3 aggregate-decisions.py  # deliberate cross-vault

Environment variables:
  VAULT_ROOT        — absolute path to the vault root. Optional: by default the
                      vault is auto-detected from this script's OWN location
                      (⚙️ Meta/scripts/ → 2 levels up). If VAULT_ROOT is set but
                      points at a DIFFERENT vault than the one this copy lives
                      in, it is IGNORED (with a stderr warning) and the script's
                      own vault is used — so a globally-exported VAULT_ROOT can't
                      silently redirect a ported copy at the wrong vault.
  VAULT_ROOT_FORCE  — set to 1 to honor VAULT_ROOT even when it differs from the
                      script's own vault (deliberate cross-vault runs).

File format (Decisions/ entries):
  Each file must start with YAML frontmatter containing:
    - creationDate (ISO 8601)
    - type: decision
    - worktree: {name}  (or "main")
    - session_id: "<id>"  (optional; written at session close so the close
      commit and close gate can tell this session's decisions from a
      parallel session's on the same checkout)
    - decision_date: YYYY-MM-DD
    - floor: {emotional floor at decision time}
    - stakes: Low | Medium | High
    - speed: Instant | Hours | Days | Weeks
    - next_step: REQUIRED. One concrete action (who + what + by when).
    - outcome: pending | {fill-in-later}
    - pattern: pending | {fill-in-later}
  Body is the decision entry (What / Why / Floor / Stakes / Speed / Next Step / ...).

  Tolerated in practice, because session-close writes plenty of both:
    - no decision_date → the date part of creationDate, then the
      YYYY-MM-DD prefix of the filename.
    - a first heading that is only a template label ("## What", "## Qué")
      → the first sentence of the What section, then the filename slug.

Determinism: decisions sorted newest first by decision_date() (ties by
filename descending) → deterministic output → concurrent runs safe.
"""
# exit-contract: NOT-A-CHECKER -- concatenates decision files into the
#   decision log


from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shutil
import sys
import unicodedata
from pathlib import Path

# --- VAULT_ROOT resolution ------------------------------------------------
# Ground truth is THIS script's own location: ⚙️ Meta/scripts/ → 2 levels up
# is the vault this physical copy belongs to. A VAULT_ROOT env var is honored
# only when it points at that same vault, or when the caller explicitly sets
# VAULT_ROOT_FORCE=1.
#
# Why: a globally-exported VAULT_ROOT (e.g. a shell-profile export) otherwise
# silently redirects EVERY copy of this script — including copies ported into
# other vaults — at that one vault, causing wrong-vault reads and destructive
# wrong-vault writes with NO error. Preferring the script's own location on
# mismatch is fail-safe: a copy can only ever touch the vault it lives in.
def _resolve_vault_root() -> tuple[Path, str]:
    auto_root = Path(__file__).resolve().parent.parent.parent
    env_raw = os.environ.get("VAULT_ROOT")
    if not env_raw:
        return auto_root, "auto-detect (script location)"
    env_root = Path(os.path.expanduser(env_raw)).resolve()
    if env_root == auto_root:
        return env_root, "env VAULT_ROOT (matches script location)"
    if os.environ.get("VAULT_ROOT_FORCE", "").strip().lower() in ("1", "true", "yes"):
        return env_root, f"env VAULT_ROOT (FORCED, differs from script vault {auto_root})"
    print(
        f"WARNING: VAULT_ROOT env points at {env_root}, but this script lives in "
        f"{auto_root}. Operating on the script's own vault ({auto_root}); this "
        f"copy will NOT touch {env_root}. Set VAULT_ROOT_FORCE=1 to override.",
        file=sys.stderr,
    )
    return auto_root, "auto-detect (env VAULT_ROOT ignored: vault mismatch)"


VAULT_ROOT, _VAULT_ROOT_SOURCE = _resolve_vault_root()
def _meta_dir() -> Path:
    """`⚙️ Meta`, or a plain `Meta` when that is the one this vault has."""
    try:
        from _meta_resolver import find_meta_dir
        found = find_meta_dir(VAULT_ROOT, ("scripts", "Sessions", "Decisions"))
    except Exception:  # an older vault without the resolver beside this file
        found = None
    return found or VAULT_ROOT / "⚙️ Meta"


META_DIR = _meta_dir()
DECISIONS_DIR = META_DIR / "Decisions"
DECISION_LOG = META_DIR / "Decision Log.md"
DECISION_LOG_ARCHIVE = META_DIR / "Decision Log Archive.md"

AGGREGATOR_BEGIN = "<!-- aggregate-decisions:BEGIN -->"
AGGREGATOR_END = "<!-- aggregate-decisions:END -->"
LEGACY_HEADER = "## Legacy (pre-split) historical decisions"

INLINE_WINDOW_MONTHS_DEFAULT = 6


def _backup_before_write(path: Path, keep: int = 3) -> Path | None:
    """Write a timestamped backup of `path` before it is overwritten, so a
    bad aggregation — or a wrong-vault run that somehow slips past the
    vault-root guard — can never silently destroy the prior good file. Keeps
    the most recent `keep` backups (older ones pruned) so a file rebuilt on
    every session-close never fills the vault with .bak files. Returns the
    backup path, or None when there was nothing to back up.

    A file this script did not write (somebody's own log) is copied once to
    "<name> (original)", which nothing prunes."""
    if not path.exists():
        return None
    stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    if AGGREGATOR_BEGIN not in path.read_text(encoding="utf-8"):
        original = path.with_name(f"{path.stem} (original){path.suffix}")
        if original.exists():
            original = path.with_name(f"{path.stem} (original {stamp}){path.suffix}")
        shutil.copy2(path, original)
    backup = path.with_name(f"{path.stem}.bak-{stamp}{path.suffix}")
    backup.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    for old in sorted(
        path.parent.glob(f"{path.stem}.bak-*{path.suffix}"), reverse=True
    )[keep:]:
        try:
            old.unlink()
        except OSError:
            pass
    return backup


def preamble() -> str:
    return (
        "---\n"
        f"creationDate: {dt.date.today().isoformat()}\n"
        "type: meta\n"
        f"last_updated: {dt.date.today().isoformat()}\n"
        "---\n"
        "\n"
        "# Decision Log\n"
        "\n"
        "*Tracking decisions to learn patterns over time. What I chose, why, "
        "what I was feeling, and what happened.*\n"
        "\n"
        "**Auto-generated** by `⚙️ Meta/scripts/aggregate-decisions.py` from "
        "`⚙️ Meta/Decisions/`. Do not edit this file directly — create or "
        "edit individual decision files in `⚙️ Meta/Decisions/` and re-run "
        "the aggregator (or let the session-end hook run it). Pre-split "
        "historical decisions are preserved as legacy content below the "
        "aggregator region.*\n"
        "\n"
        "## What to Track Per Decision\n"
        "\n"
        "- **What:** The decision in one sentence\n"
        "- **Why:** The reasoning — what tipped it\n"
        "- **Floor:** What emotional floor I was on when I decided\n"
        "- **Stakes:** Low / Medium / High\n"
        "- **Speed:** Instant / Hours / Days / Weeks\n"
        "- **Outcome:** (fill in later) What actually happened\n"
        "- **Pattern:** (fill in later) What this reveals about how I decide\n"
        "\n"
        "---\n"
        "\n"
    )


def _decision_sort_key(p: Path) -> tuple[str, str]:
    try:
        fm = parse_frontmatter(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        fm = {}
    return (decision_date(fm, p), p.name)


def gather_decision_files() -> list[Path]:
    """Return decision files, newest first by each decision's own date
    (decision_date()), ties by filename descending.

    Sorting by the raw name put every compact `20260416-...` file above
    every `2026-10-29-...` one (`0` sorts after `-`), so the log opened with
    the oldest decisions."""
    if not DECISIONS_DIR.exists():
        return []
    return sorted(
        [p for p in DECISIONS_DIR.glob("*.md") if p.is_file()],
        key=_decision_sort_key,
        reverse=True,
    )


def strip_frontmatter(content: str) -> str:
    if content.startswith("---\n"):
        end = content.find("\n---\n", 4)
        if end != -1:
            return content[end + 5 :].lstrip("\n")
    return content


def parse_frontmatter(content: str) -> dict:
    """Minimal flat-key YAML frontmatter parser. Ignores nested structures.

    Sufficient for the decision frontmatter schema (decision_date, outcome,
    stakes, etc. are all single-line key: value pairs).
    """
    if not content.startswith("---\n"):
        return {}
    end = content.find("\n---\n", 4)
    if end == -1:
        return {}
    fm_text = content[4:end]
    out: dict[str, str] = {}
    for line in fm_text.split("\n"):
        if ":" in line and not line.startswith((" ", "\t", "-")):
            key, _, value = line.partition(":")
            out[key.strip()] = value.strip().strip("\"'")
    return out


# Section labels of the What/Why/Floor/... template, in English and Spanish.
# A heading that is only one of these names a section, not the decision, so it
# can't serve as the title: with a "## Qué" template every entry in the TOC
# read "Qué". Compared case- and accent-insensitively.
GENERIC_HEADINGS = {
    "what", "why", "floor", "stakes", "speed", "outcome", "pattern",
    "next step", "context", "decision",
    "que", "por que", "piso", "apuestas", "velocidad", "resultado", "patron",
    "siguiente paso", "proximo paso", "contexto", "decision tomada",
    "what was decided", "que se decidio",
}
WHAT_LABELS = ("what", "what was decided", "que", "que se decidio")
TITLE_MAX_CHARS = 90


def _fold(s: str) -> str:
    """Lowercase, strip accents and trailing punctuation, for label matching."""
    s = unicodedata.normalize("NFD", s.lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.strip().strip(":*_ ").strip()


def _plain(md: str) -> str:
    """Strip the inline markdown a title shouldn't carry: [[a|b]] → b,
    [[a]] → a, **bold**, `code`, _italics_."""
    md = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", md)
    md = re.sub(r"\[\[([^\]]+)\]\]", r"\1", md)
    md = re.sub(r"\*\*|__|`", "", md)
    md = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", md)
    return re.sub(r"\s+", " ", md).strip()


def _first_sentence(text: str) -> str:
    text = _plain(text)
    m = re.search(r"(?<=[.!?])\s", text)
    sentence = text[: m.start()] if m else text
    if len(sentence) > TITLE_MAX_CHARS:
        cut = sentence[:TITLE_MAX_CHARS].rsplit(" ", 1)[0]
        sentence = cut.rstrip(",;:") + "…"
    return sentence.rstrip(".")


def extract_first_heading(body: str) -> str:
    """Return the first '# ...' or '## ...' heading from the body that names
    the decision itself (not a template section label), or ''.

    Once a section label has been seen, later '##' headings are section
    names too ("Cómo se aplica", "Nota de propagación"), so only an H1 can
    still be the title."""
    in_sections = False
    for line in body.split("\n"):
        s = line.strip()
        if s.startswith("# "):
            text, is_h1 = s[2:].strip(), True
        elif s.startswith("## "):
            text, is_h1 = s[3:].strip(), False
        else:
            continue
        if _fold(text) in GENERIC_HEADINGS:
            in_sections = True
        elif is_h1 or not in_sections:
            return text
    return ""


def extract_what(body: str) -> str:
    """First sentence of the What/Qué section — either a '## Qué' heading
    followed by a paragraph, or an inline '**Qué:** ...' line — or ''."""
    lines = body.split("\n")
    for i, line in enumerate(lines):
        s = line.strip()
        m = re.match(r"^\*\*([^*]+?):?\*\*:?\s*(.+)$", s)
        if m and _fold(m.group(1)) in WHAT_LABELS:
            return _first_sentence(m.group(2))
        if s.startswith("#") and _fold(s.lstrip("#")) in WHAT_LABELS:
            for nxt in lines[i + 1 :]:
                t = nxt.strip()
                if t.startswith("#"):
                    break
                if t:
                    return _first_sentence(t.lstrip("-* "))
    return ""


def decision_title(body: str, path: Path) -> str:
    return (
        extract_first_heading(body)
        or extract_what(body)
        or re.sub(r"^\d{4}-\d{2}-\d{2}(T\d{2}-\d{2})?-", "", path.stem).replace("-", " ")
    )


_COMPACT_NAME_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})(?!\d)")


def decision_date(fm: dict, path: Path) -> str:
    """decision_date, else the date part of creationDate, else the date that
    starts the filename (YYYY-MM-DDTHH-MM-slug.md, or the compact
    YYYYMMDD-HHMM-slug.md). Session-close writes many decisions with only
    creationDate; without the fallback they indexed as ????-??-?? and, being
    undated, could never rotate to the archive. A date read from the name
    counts only between 2000 and 2099, as in aggregate-sessions.py, so an id
    such as `19991231-...` is not taken for 1999 and archived."""
    compact = _COMPACT_NAME_DATE.match(path.name)
    for candidate, from_name in (
        (fm.get("decision_date", ""), False),
        (fm.get("creationDate", "")[:10], False),
        (path.name[:10], True),
        ("-".join(compact.groups()) if compact else "", True),
    ):
        try:
            day = dt.date.fromisoformat(candidate)
        except (ValueError, TypeError):
            continue
        if from_name and not 2000 <= day.year <= 2099:
            continue
        return day.isoformat()
    return ""


def is_pending(outcome: str) -> bool:
    """Treat empty / pending / fill-in-later as pending (always inline)."""
    o = (outcome or "").lower().strip().strip("{}")
    return o in ("", "pending", "fill-in-later", "tbd", "n/a")


def split_inline_vs_archive(
    files: list[Path], inline_window_months: int
) -> tuple[list[Path], list[Path]]:
    """Partition decision files into (inline, archive).

    Inline = within window OR pending-outcome OR undated.
    Archive = closed-outcome AND older than window.
    """
    cutoff = dt.date.today() - dt.timedelta(days=inline_window_months * 30)
    inline: list[Path] = []
    archive: list[Path] = []
    for f in files:
        try:
            content = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            inline.append(f)  # fail safe: keep readable
            continue
        fm = parse_frontmatter(content)
        outcome = fm.get("outcome", "pending")
        date_str = decision_date(fm, f)
        try:
            d = dt.date.fromisoformat(date_str)
        except (ValueError, TypeError):
            d = None
        if is_pending(outcome):
            inline.append(f)  # pending → always inline regardless of age
        elif d is None or d >= cutoff:
            inline.append(f)
        else:
            archive.append(f)
    return inline, archive


def build_toc(files: list[Path], inline_window_months: int) -> str:
    """Auto-TOC for the inline portion: date — title — [PENDING] marker.

    No anchor links; Obsidian's outline panel handles in-file navigation.
    The TOC's job is letting a reader scan all titles without scrolling
    through a 350 KB file.
    """
    if not files:
        return ""
    lines = [
        "## Index",
        "",
        f"*{len(files)} decision(s) inline. Window: last {inline_window_months} months. "
        "Pending-outcome decisions stay inline regardless of age.*",
        "",
    ]
    for f in files:
        try:
            content = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            lines.append(f"- `????-??-??` — {f.stem} (read failed)")
            continue
        fm = parse_frontmatter(content)
        body = strip_frontmatter(content)
        date = decision_date(fm, f) or "????-??-??"
        outcome = fm.get("outcome", "pending")
        stakes = fm.get("stakes", "")
        title = decision_title(body, f)
        markers = []
        if is_pending(outcome):
            markers.append("PENDING")
        if stakes.lower() == "high":
            markers.append("HIGH")
        marker_str = f" `[{' / '.join(markers)}]`" if markers else ""
        lines.append(f"- `{date}` — {title}{marker_str}")
    lines.append("")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def build_archive_file(files: list[Path], inline_window_months: int) -> str:
    """Full content for Decision Log Archive.md."""
    today = dt.date.today().isoformat()
    preamble = (
        "---\n"
        f"creationDate: {today}\n"
        "type: meta\n"
        f"last_updated: {today}\n"
        "---\n"
        "\n# Decision Log Archive\n\n"
        "*Closed-outcome decisions older than the inline window "
        f"({inline_window_months} months). "
        f"Auto-generated by `⚙️ Meta/scripts/aggregate-decisions.py` from "
        "`⚙️ Meta/Decisions/`. Read [[Decision Log]] first; come here for "
        "older pattern detection. Source files in Decisions/ are immutable — "
        "rotation happens at output time only.*\n\n"
        "---\n\n"
    )
    aggregate = build_aggregate(files)
    return preamble + aggregate


def build_aggregate(files: list[Path]) -> str:
    blocks = []
    for f in files:
        body = strip_frontmatter(f.read_text(encoding="utf-8")).rstrip()
        blocks.append(body)

    header = (
        f"{AGGREGATOR_BEGIN}\n"
        f"*Last aggregated: {dt.datetime.now().strftime('%Y-%m-%d %H:%M')} — "
        f"{len(files)} decision(s) from `⚙️ Meta/Decisions/`, newest first.*\n"
        "\n"
    )
    body = "\n\n---\n\n".join(blocks)
    footer = f"\n\n{AGGREGATOR_END}\n"
    return header + body + footer


def extract_legacy(existing: str) -> str:
    """Preserve pre-split historical decisions across aggregator runs.

    Steady-state: legacy header present → return content below it.
    First run: no legacy header → find the first '## YYYY-' heading
    (hand-written section markers like '## 2026-04') and preserve from
    there down."""
    legacy_idx = existing.find(LEGACY_HEADER)
    if legacy_idx != -1:
        after_header = existing[legacy_idx + len(LEGACY_HEADER) :].lstrip("\n")
        return after_header.rstrip()

    match = re.search(r"^## \d{4}-", existing, re.MULTILINE)
    if match:
        return existing[match.start() :].rstrip()
    return ""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rebuild Decision Log.md from ⚙️ Meta/Decisions/*.md"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without writing"
    )
    parser.add_argument(
        "--no-legacy",
        action="store_true",
        help="Don't preserve historical content below the aggregator region",
    )
    parser.add_argument(
        "--inline-window-months",
        type=int,
        default=INLINE_WINDOW_MONTHS_DEFAULT,
        help=(
            "How many months of decisions stay inline in Decision Log.md. "
            "Older closed-outcome decisions move to Decision Log Archive.md. "
            f"Pending-outcome decisions stay inline regardless of age. Default: {INLINE_WINDOW_MONTHS_DEFAULT}."
        ),
    )
    parser.add_argument(
        "--no-toc",
        action="store_true",
        help="Skip the auto-generated Index/TOC at the top of Decision Log.md",
    )
    args = parser.parse_args()

    print(f"VAULT_ROOT: {VAULT_ROOT}  [{_VAULT_ROOT_SOURCE}]")

    if not META_DIR.exists():
        print(
            f"ERROR: {META_DIR} does not exist. Set VAULT_ROOT env var "
            f"to your vault path.",
            file=sys.stderr,
        )
        return 1

    files = gather_decision_files()

    if not files:
        print(
            f"WARNING: {DECISIONS_DIR} is empty. Not touching {DECISION_LOG.name}.",
            file=sys.stderr,
        )
        return 0

    inline_files, archive_files = split_inline_vs_archive(
        files, args.inline_window_months
    )

    inline_block = build_aggregate(inline_files)
    toc = "" if args.no_toc else build_toc(inline_files, args.inline_window_months)

    archive_pointer = ""
    if archive_files:
        archive_pointer = (
            "\n\n---\n\n## Archived decisions\n\n"
            f"*{len(archive_files)} closed-outcome decision(s) older than "
            f"{args.inline_window_months} months moved to "
            "[[Decision Log Archive]]. Search there for older pattern detection.*\n"
        )

    if DECISION_LOG.exists() and not args.no_legacy:
        existing = DECISION_LOG.read_text(encoding="utf-8")
        legacy = extract_legacy(existing)
    else:
        legacy = ""

    new_content = preamble() + toc + inline_block + archive_pointer
    if legacy:
        new_content += f"\n\n---\n\n{LEGACY_HEADER}\n\n"
        new_content += legacy.rstrip() + "\n"

    archive_content = (
        build_archive_file(archive_files, args.inline_window_months)
        if archive_files
        else None
    )

    if args.dry_run:
        print("--- DRY RUN ---")
        print(
            f"Would write {len(new_content):,} bytes to {DECISION_LOG.name} "
            f"({len(inline_files)} inline decision(s))"
        )
        if archive_content is not None:
            print(
                f"Would write {len(archive_content):,} bytes to "
                f"{DECISION_LOG_ARCHIVE.name} "
                f"({len(archive_files)} archived decision(s))"
            )
        else:
            print("No archive file needed (no decisions older than window).")
        print(f"\nInline ({len(inline_files)}):")
        for f in inline_files[:20]:
            print(f"  - {f.name}")
        if len(inline_files) > 20:
            print(f"  ... +{len(inline_files) - 20} more")
        print(f"\nArchive ({len(archive_files)}):")
        for f in archive_files[:20]:
            print(f"  - {f.name}")
        if len(archive_files) > 20:
            print(f"  ... +{len(archive_files) - 20} more")
        return 0

    log_backup = _backup_before_write(DECISION_LOG)
    DECISION_LOG.write_text(new_content, encoding="utf-8")
    print(
        f"Aggregated {len(inline_files)} inline decision(s) into "
        f"{DECISION_LOG.name} ({len(new_content):,} bytes)"
        + (f" [backup: {log_backup.name}]" if log_backup else "")
    )
    if archive_content is not None:
        archive_backup = _backup_before_write(DECISION_LOG_ARCHIVE)
        DECISION_LOG_ARCHIVE.write_text(archive_content, encoding="utf-8")
        print(
            f"Archived {len(archive_files)} closed decision(s) to "
            f"{DECISION_LOG_ARCHIVE.name} ({len(archive_content):,} bytes)"
            + (f" [backup: {archive_backup.name}]" if archive_backup else "")
        )
    return 0


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
