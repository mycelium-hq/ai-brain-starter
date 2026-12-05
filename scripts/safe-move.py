#!/usr/bin/env python3
"""Move, rename or archive a vault note without breaking what links to it.

A move done from the shell does not update links the way Obsidian's own rename
does, so links break silently. This script does the five safe steps instead:

1. List what links to each file first: wikilinks ([[Note]], [[folder/Note|alias]],
   ![[embed]]), markdown links ([text](folder/Note.md)), and the file's path
   written out in hooks, scripts and config files.
2. Refuse a destination that already exists, including one that differs only
   by letter case (on macOS and Windows, writing Context.md overwrites context.md).
3. Copy, verify the copy byte for byte, then remove the original.
4. Update the links it found (and the moved note's own relative links).
5. Archive instead of delete: `archive` moves a note to _archive/ and refuses
   while anything still links to it.

Every file it edits or removes is first backed up outside the vault, in
~/.ai-brain/safe-move-backups/<time>/, with a manifest.json of what changed.

    python3 safe-move.py plan    --vault V --move "Old.md" "Folder/New.md"
    python3 safe-move.py move    --vault V --move "Old.md" "Folder/New.md"
    python3 safe-move.py archive --vault V "Chats/Utility chat.md"

`plan` changes nothing. `move` and `archive` print the plan and do nothing
unless `--apply` is given. `--move` repeats; `--moves-file` takes a JSON list of
[from, to] pairs. `--also-scan DIR` lists path mentions outside the vault (for
example ~/.claude, where hooks live) without editing them.

Exit codes: 0 done (or plan clean), 1 refused (a clash, or a linked note to
archive), 2 bad input.

Pattern credit (pattern only, no code copied):
source: https://github.com/RinDig/icm-architect (MIT), SKILL.md, Restructure mode steps 4 and 6.
"""
# exit-contract: ENFORCING -- exit 1 when a move is refused (clash, linked archive)
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hooks"))
from _lib.safe_read import safe_read_bytes, safe_read_text  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError):
        pass

TEXT_EXTS = {
    ".md", ".markdown", ".txt", ".canvas", ".base",
    ".py", ".sh", ".ps1", ".js", ".mjs", ".ts", ".json",
    ".yml", ".yaml", ".toml", ".cfg", ".ini",
}
NOTE_EXTS = {".md", ".markdown", ".canvas", ".base"}
SKIP_DIRS = {".git", ".trash", "node_modules", "__pycache__", ".venv", "venv"}
ARCHIVE_DIR = "_archive"
WIKILINK = re.compile(r"(!?)\[\[([^\]\|#\n]+)((?:#[^\]\|\n]*)?)((?:\|[^\]\n]*)?)\]\]")
MDLINK = re.compile(r"(!?\[[^\]\n]*\]\()(<[^>\n]+>|[^)\s]+)((?:\s+\"[^\"\n]*\")?\))")
READ_TIMEOUT = 5.0
MAX_BYTES = 5_000_000


def _say(msg: str = "") -> None:
    print(msg)


def _rel(path: Path, vault: Path) -> str:
    return path.relative_to(vault).as_posix()


def list_text_files(root: Path) -> list[Path]:
    """Every text file under root, skipping tool folders. Metadata only."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() in TEXT_EXTS:
                found.append(Path(dirpath) / name)
    return found


def vault_read(path: Path) -> str | None:
    result = safe_read_text(path, timeout=READ_TIMEOUT, max_bytes=MAX_BYTES)
    return result.text if result.ok else None


def link_name(rel: str) -> str:
    """How a wikilink names a file: notes without extension, others with."""
    p = Path(rel)
    return p.with_suffix("").as_posix() if p.suffix.lower() in NOTE_EXTS else p.as_posix()


def case_clash(vault: Path, dst_rel: str, src: Path | None) -> str | None:
    """Return why dst cannot be used, or None. Checks every path part by case."""
    cur = vault
    parts = Path(dst_rel).parts
    for i, part in enumerate(parts):
        if not cur.is_dir():
            return None
        try:
            entries = os.listdir(cur)
        except OSError:
            return None
        exact = part in entries
        folded = [e for e in entries if e.lower() == part.lower() and e != part]
        last = i == len(parts) - 1
        if last:
            if src is not None and (cur / part).exists() and _same_file(cur / part, src):
                return None  # case-only rename of the same file: handled safely
            if exact:
                return f"'{dst_rel}' already exists; never overwriting it"
            for e in folded:
                if src is not None and _same_file(cur / e, src):
                    return None
                return (f"'{_rel(cur / e, vault)}' already exists and differs only by "
                        f"letter case; on macOS and Windows writing '{dst_rel}' would overwrite it")
        elif folded and not exact:
            return (f"folder '{_rel(cur / folded[0], vault)}' already exists with different "
                    f"letter case; use that spelling instead of '{part}'")
        cur = cur / (part if exact or not folded else folded[0])
    return None


def _same_file(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


COPY_MAX_BYTES = 1_000_000_000
COPY_TIMEOUT = 300.0


def _read_bytes(path: Path) -> bytes:
    """Whole file, bounded; refuses a cloud placeholder instead of hanging on it."""
    r = safe_read_bytes(path, timeout=COPY_TIMEOUT, max_bytes=COPY_MAX_BYTES)
    if not r.ok or r.data is None:
        raise SystemExit(f"could not read '{path}' ({r.status} {r.detail}); nothing changed")
    return r.data


def _sha256(path: Path) -> str:
    return hashlib.sha256(_read_bytes(path)).hexdigest()


def _copy(src: Path, dst: Path) -> None:
    with open(dst, "xb") as f:  # x: never overwrite
        f.write(_read_bytes(src))
    shutil.copystat(src, dst)


class Index:
    """Basename lookup so bare wikilinks resolve the way Obsidian resolves them."""

    def __init__(self, vault: Path, files: list[Path]):
        self.by_name: dict[str, list[str]] = {}
        for f in files:
            rel = _rel(f, vault)
            self.by_name.setdefault(Path(link_name(rel)).name.lower(), []).append(rel)
        for f in _non_text_files(vault):
            rel = _rel(f, vault)
            self.by_name.setdefault(Path(rel).name.lower(), []).append(rel)

    def resolve(self, target: str) -> list[str]:
        t = target.strip().replace("\\", "/").lstrip("/")
        if Path(t).suffix.lower() in NOTE_EXTS:
            t = Path(t).with_suffix("").as_posix()  # [[Note.md]] names the same note as [[Note]]
        name = Path(t).name.lower()
        cands = self.by_name.get(name, [])
        if "/" not in t:
            return cands
        tl = t.lower()

        def fits(full: str) -> bool:
            full = full.lower()
            return full == tl or full.endswith("/" + tl)

        return [c for c in cands if fits(link_name(c)) or fits(c)]


def _non_text_files(vault: Path) -> list[Path]:
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if Path(name).suffix.lower() not in TEXT_EXTS:
                out.append(Path(dirpath) / name)
    return out


def _resolve_md(target: str, linking_rel: str, vault: Path) -> tuple[str, str] | None:
    """(vault-relative path, 'file'|'root') a markdown link points to, if inside the vault."""
    raw = target[1:-1] if target.startswith("<") else target
    if re.match(r"^[a-z][a-z0-9+.-]*:", raw, re.I) or raw.startswith("#"):
        return None
    path = unquote(raw.split("#", 1)[0])
    if not path:
        return None
    if path.startswith("/"):
        cand, style = (vault / path.lstrip("/")), "root"
    else:
        cand, style = (vault / Path(linking_rel).parent / path), "file"
        if not cand.exists() and (vault / path).exists():
            cand, style = vault / path, "root"
    try:
        rel = Path(os.path.normpath(cand)).relative_to(vault).as_posix()
    except ValueError:
        return None
    return rel, style


def _md_target(new_rel: str, linking_rel: str, style: str, old_target: str) -> str:
    if style == "root":
        new = ("/" if old_target.lstrip("<").startswith("/") else "") + new_rel
    else:
        new = os.path.relpath(new_rel, Path(linking_rel).parent.as_posix() or ".").replace("\\", "/")
    anchor = ""
    raw = old_target[1:-1] if old_target.startswith("<") else old_target
    if "#" in raw:
        anchor = "#" + raw.split("#", 1)[1]
    if old_target.startswith("<"):
        return f"<{new}{anchor}>"
    return quote(new, safe="/._-~()") + anchor


def plan_moves(vault: Path, moves: list[tuple[str, str]], also_scan: list[Path]):
    """Find referrers and clashes. Returns (problems, edits, outside_hits)."""
    files = list_text_files(vault)
    index = Index(vault, files)
    texts = {_rel(f, vault): vault_read(f) for f in files}
    unreadable = sorted(r for r, t in texts.items() if t is None)
    problems: list[str] = []
    seen_dst: dict[str, str] = {}
    move_map: dict[str, str] = {}
    for src_rel, dst_rel in moves:
        src = vault / src_rel
        if not src.is_file():
            problems.append(f"'{src_rel}' is not a file in the vault")
            continue
        why = case_clash(vault, dst_rel, src)
        if why:
            problems.append(why)
        key = dst_rel.lower()
        if key in seen_dst:
            problems.append(f"'{seen_dst[key]}' and '{src_rel}' would both land on '{dst_rel}'")
        seen_dst[key] = src_rel
        move_map[src_rel] = dst_rel

    # After the moves, which basenames are unique? Bare [[Name]] stays bare only then.
    after = {k: list(v) for k, v in index.by_name.items()}
    for s, d in move_map.items():
        bucket = after.get(Path(link_name(s)).name.lower(), [])
        if s in bucket:
            bucket.remove(s)
        after.setdefault(Path(link_name(d)).name.lower(), []).append(d)

    edits: dict[str, tuple[str, str]] = {}  # file -> (text at plan time, new text)
    referrers: dict[str, list[str]] = {s: [] for s in move_map}

    for rel, text in texts.items():
        if text is None:
            continue
        here_new = move_map.get(rel, rel)
        changes: list[tuple[str, str, str]] = []
        for m in WIKILINK.finditer(text):
            bang, target, heading, alias = m.groups()
            esc = ""
            if target.endswith("\\") and not heading and alias:
                target, esc = target[:-1], "\\"  # [[Note\|alias]] inside a table
            if not target.strip():
                continue
            hits = index.resolve(target)
            hit = [h for h in hits if h in move_map]
            if not hit:
                continue
            if len(hits) > 1:
                referrers[hit[0]].append(f"{rel}: {m.group(0)} (could mean {len(hits)} notes)")
                problems.append(f"{rel}: {m.group(0)} could mean {len(hits)} notes "
                                f"({', '.join(sorted(hits))}); write it as a full path first")
                continue
            src_rel = hit[0]
            referrers[src_rel].append(f"{rel}: {m.group(0)}")
            dst_rel = move_map[src_rel]
            bare = "/" not in target.strip()
            new_name = Path(link_name(dst_rel)).name
            if bare and len(after.get(new_name.lower(), [])) == 1:
                new_target = new_name
            else:
                new_target = link_name(dst_rel)
            if Path(target.strip()).suffix.lower() in NOTE_EXTS:
                new_target += Path(target.strip()).suffix
            if new_target != target.strip():
                changes.append((m.group(0), f"{bang}[[{new_target}{heading}{esc}{alias}]]", "wikilink"))
        for m in MDLINK.finditer(text):
            pre, target, post = m.groups()
            res = _resolve_md(target, rel, vault)
            if not res:
                continue
            pointed, style = res
            if pointed in move_map:
                referrers[pointed].append(f"{rel}: {m.group(0)}")
                new_t = _md_target(move_map[pointed], here_new, style, target)
            elif rel in move_map and style == "file" and (vault / pointed).exists():
                new_t = _md_target(pointed, here_new, style, target)  # moved note's own link
            else:
                continue
            if new_t != target:
                changes.append((m.group(0), f"{pre}{new_t}{post}", "markdown link"))
        new_text = text
        for old, new, _why in changes:
            new_text = new_text.replace(old, new)
        # Paths written out in hooks, scripts and config. Never in notes: a note's
        # prose is the member's own words, and its links are handled above. A bare
        # file name (no folder) is too ambiguous to rewrite, so it is only listed.
        suffix = Path(rel).suffix.lower()
        is_code = suffix not in {".md", ".markdown", ".txt"}
        for src_rel, dst_rel in move_map.items():
            forms = [(str(vault / src_rel), str(vault / dst_rel))]
            if suffix in {".canvas", ".base"}:
                # Obsidian stores the full vault path as an exact JSON string.
                forms.append((json.dumps(src_rel, ensure_ascii=False), json.dumps(dst_rel, ensure_ascii=False)))
            if "/" in src_rel:
                forms.append((src_rel, dst_rel))
                forms.append((src_rel.replace("/", "\\"), dst_rel.replace("/", "\\")))
            elif is_code and re.search(r"(?<![\w./\\-])" + re.escape(src_rel) + r"(?![\w.-])", new_text):
                referrers[src_rel].append(f"{rel}: bare name '{src_rel}' (not edited; check by hand)")
            for form, new_form in forms:
                if not is_code:
                    pat = re.compile(r"(?<![\w./\\-])" + re.escape(form) + r"(?![\w.-])")
                    if pat.search(new_text):
                        referrers[src_rel].append(f"{rel}: path written in the text (not edited)")
                    continue
                pat = re.compile(r"(?<![\w./\\-])" + re.escape(form) + r"(?![\w.-])")
                n = len(pat.findall(new_text))
                if n:
                    referrers[src_rel].append(f"{rel}: path '{form}' x{n}")
                    new_text = pat.sub(lambda _m, nf=new_form: nf, new_text)
        if new_text != text:
            edits[rel] = (text, new_text)

    outside: list[str] = []
    for root in also_scan:
        if not root.exists():
            continue
        for f in list_text_files(root):
            t = vault_read(f)
            if not t:
                continue
            for src_rel in move_map:
                if str(vault / src_rel) in t or src_rel in t:
                    outside.append(f"{f}: mentions '{src_rel}' (not edited; update it by hand)")
    return problems, edits, referrers, outside, move_map, unreadable


def print_plan(problems, edits, referrers, outside, move_map, unreadable) -> None:
    for src, dst in move_map.items():
        _say(f"MOVE  {src}  ->  {dst}")
        refs = referrers.get(src, [])
        if refs:
            _say(f"  {len(refs)} link(s) point at it:")
            for r in refs:
                _say(f"    - {r}")
        else:
            _say("  nothing links to it")
    if edits:
        _say(f"\nWould update links in {len(edits)} file(s): " + ", ".join(sorted(edits)))
    for o in outside:
        _say(f"OUTSIDE  {o}")
    for u in unreadable:
        _say(f"UNREAD  {u} (could not be read; links in it were not checked)")
    for p in problems:
        _say(f"REFUSED  {p}")


def apply_moves(vault: Path, edits, move_map) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = Path.home() / ".ai-brain" / "safe-move-backups"
    backup, n = base / stamp, 1
    while backup.exists():
        n += 1
        backup = base / f"{stamp}-{n}"
    backup.mkdir(parents=True)
    manifest = {"vault": str(vault), "moves": move_map, "edited": sorted(edits)}
    for rel in set(edits) | set(move_map):
        dest = backup / "files" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        _copy(vault / rel, dest)
    (backup / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    # 1. copy and verify every moved file before touching anything else.
    # If any copy fails, the copies already made are removed: the vault is as before.
    staged: dict[str, Path] = {}
    made: list[Path] = []
    try:
        _copy_all(vault, move_map, staged, made)
    except BaseException:
        for f in made:
            if f.exists():
                f.unlink()
        raise
    try:
        _finish(vault, edits, move_map, staged)
    except BaseException:
        _say(f"\nSTOPPED part way. Every file as it was before is in {backup / 'files'}; "
             "copy them back to restore, and check manifest.json for what moved.")
        raise
    return backup


def _copy_all(vault: Path, move_map, staged: dict, made: list) -> None:
    for src_rel, dst_rel in move_map.items():
        src, dst = vault / src_rel, vault / dst_rel
        if src_rel.lower() == dst_rel.lower():
            tmp = src.with_name(src.name + ".safe-move-tmp")
            _copy(src, tmp)
            made.append(tmp)
            if _sha256(tmp) != _sha256(src):
                raise SystemExit(f"copy of '{src_rel}' did not verify; nothing removed")
            staged[src_rel] = tmp
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        _copy(src, dst)
        made.append(dst)
        if _sha256(dst) != _sha256(src):
            raise SystemExit(f"copy of '{src_rel}' did not verify; nothing removed")


def _finish(vault: Path, edits, move_map, staged: dict) -> None:
    # 2. remove originals (case-only renames finish here via their temp copy)
    for src_rel, dst_rel in move_map.items():
        src = vault / src_rel
        src.unlink()
        if src_rel in staged:
            (vault / dst_rel).parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged[src_rel], vault / dst_rel)

    # 3. update links, in each file's new location
    for rel, (before, after) in edits.items():
        path = vault / move_map.get(rel, rel)
        if vault_read(path) != before:
            _say(f"WARN  {rel} changed while this ran; its links were not updated")
            continue
        tmp = path.with_name(path.name + ".safe-move-tmp")
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(after)
        os.replace(tmp, path)


def parse_moves(args, vault: Path) -> list[tuple[str, str]]:
    moves = [(a, b) for a, b in (args.move or [])]
    if args.moves_file:
        data = json.loads(_read_bytes(Path(args.moves_file)).decode("utf-8"))
        moves += [(a, b) for a, b in data]
    clean = []
    for a, b in moves:
        a, b = a.replace("\\", "/").lstrip("/"), b.replace("\\", "/").lstrip("/")
        if b.endswith("/"):
            b += Path(a).name
        for p in (a, b):
            if ".." in Path(p).parts or re.match(r"^[A-Za-z]:", p) or p.startswith("~"):
                raise SystemExit(f"'{p}' leaves the vault; give a path inside it")
        clean.append((a, b))
    return clean


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "move", "archive"):
        p = sub.add_parser(name)
        p.add_argument("--vault", required=True)
        p.add_argument("--also-scan", action="append", default=[])
        p.add_argument("--allow-unread", action="store_true",
                       help="go ahead even if some files could not be read")
        if name == "archive":
            p.add_argument("paths", nargs="+")
            p.add_argument("--allow-linked", action="store_true",
                           help="archive even if notes link to it (their links are updated)")
        else:
            p.add_argument("--move", nargs=2, action="append", metavar=("FROM", "TO"))
            p.add_argument("--moves-file")
        if name != "plan":
            p.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    vault = Path(args.vault).expanduser().resolve()
    if not vault.is_dir():
        _say(f"not a folder: {vault}")
        return 2
    if args.cmd == "archive":
        moves = []
        for p in args.paths:
            p = p.replace("\\", "/").lstrip("/")
            if p.startswith(ARCHIVE_DIR + "/"):
                _say(f"'{p}' is already archived")
                return 2
            moves.append((p, f"{ARCHIVE_DIR}/{p}"))
    else:
        try:
            moves = parse_moves(args, vault)
        except SystemExit as e:
            _say(str(e))
            return 2
    if not moves:
        _say("nothing to move")
        return 2
    also = [Path(s).expanduser() for s in args.also_scan]
    problems, edits, referrers, outside, move_map, unreadable = plan_moves(vault, moves, also)
    if args.cmd == "archive" and not args.allow_linked:
        for src, refs in referrers.items():
            if refs:
                problems.append(f"'{src}' is still linked from {len(refs)} place(s); "
                                "relink or keep it, or pass --allow-linked")
    if unreadable and not args.allow_unread:
        problems.append(f"{len(unreadable)} file(s) could not be read, so links in them were not "
                        "checked (often cloud files not downloaded yet: download them, or pass "
                        "--allow-unread)")
    print_plan(problems, edits, referrers, outside, move_map, unreadable)
    if problems:
        return 1
    if args.cmd == "plan" or not args.apply:
        if args.cmd != "plan":
            _say("\nNothing changed. Run again with --apply to do it.")
        return 0
    backup = apply_moves(vault, edits, move_map)
    _say(f"\nDone. Backup of every changed file: {backup}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
