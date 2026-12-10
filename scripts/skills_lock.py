#!/usr/bin/env python3
"""Check (or refresh) skills-lock.json: where each vendored or forked skill came from.

skills-lock.json records, per skill that was copied or adapted from an outside repo:
  computedHash  sha256 of the skill folder as we ship it (catches an unreviewed edit)
  upstreams[]   source repo, path, the upstream commit we last reconciled with,
                its license and how we used it (fork / adapted / pattern)

Usage (run from anywhere; paths default to this repo):
  python3 scripts/skills_lock.py                 check hashes; exit 1 on a mismatch
  python3 scripts/skills_lock.py --update [slug] re-record the hash after an intended edit
  python3 scripts/skills_lock.py --upstream      also list upstream commits since the
                                                 recorded commit (information only, never fails;
                                                 says "skipped" when GitHub cannot be reached)

Skills written in-house have no upstream and are not listed. Standard library only.
"""
# exit-contract: ENFORCING
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hooks"))
from _lib.safe_read import safe_read_bytes, safe_read_text  # noqa: E402  (bounded read, the repo's file-walker rule)
IGNORED_DIRS = {"__pycache__", ".pytest_cache"}
IGNORED_FILES = {".DS_Store"}


def folder_hash(folder: Path) -> str:
    """sha256 over every file's relative path and content bytes, in sorted order."""
    h = hashlib.sha256()
    files = []
    for p in folder.rglob("*"):
        if not p.is_file() or p.name in IGNORED_FILES or p.suffix == ".pyc":
            continue
        rel = p.relative_to(folder)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        files.append(rel)
    for rel in sorted(files, key=lambda r: r.as_posix()):
        h.update(rel.as_posix().encode() + b"\0")
        got = safe_read_bytes(folder / rel, timeout=5.0, max_bytes=5_000_000)
        if not got.ok:
            raise SystemExit(f"cannot read {folder / rel}: {got.status} {got.detail}")
        h.update(hashlib.sha256(got.data).digest())
    return h.hexdigest()


def load(lock_path: Path) -> dict:
    got = safe_read_text(lock_path, timeout=5.0, max_bytes=1_000_000)
    if not got.ok:
        raise SystemExit(f"cannot read {lock_path}: {got.status}")
    return json.loads(got.text)


def check(lock: dict, skills_dir: Path) -> list[str]:
    problems = []
    for slug, entry in sorted(lock["skills"].items()):
        folder = skills_dir / slug
        if not folder.is_dir():
            problems.append(f"{slug}: folder {folder} is missing (renamed or removed? update the lockfile)")
            continue
        got = folder_hash(folder)
        if got != entry["computedHash"]:
            problems.append(
                f"{slug}: content changed since it was recorded "
                f"(recorded {entry['computedHash'][:12]}, now {got[:12]}). "
                f"If the edit is intended: python3 scripts/skills_lock.py --update {slug}"
            )
        if not entry.get("upstreams"):
            problems.append(f"{slug}: no upstream recorded")
    return problems


def gh_json(args: list[str]):
    gh = os.environ.get("SKILLS_LOCK_GH", "gh")
    out = subprocess.run([gh, "api", *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "gh api failed")
    return json.loads(out.stdout)


def upstream_report(lock: dict) -> int:
    """Print upstream commits touching the adopted path since the recorded commit."""
    skipped = 0
    for slug, entry in sorted(lock["skills"].items()):
        for up in entry["upstreams"]:
            repo, commit, path = up["source"], up.get("commit"), up.get("sourcePath", "")
            label = f"{slug} <- {repo}" + (f" [{path}]" if path else "")
            if not commit:
                print(f"skipped  {label}: no commit recorded ({up.get('commitNote', 'unknown')})")
                skipped += 1
                continue
            try:
                base = gh_json([f"repos/{repo}/commits/{commit}"])
                since = base["commit"]["committer"]["date"]
                query = f"repos/{repo}/commits?since={since}&per_page=100"
                if path:
                    # a renamed or moved path would list nothing and look "current"
                    gh_json([f"repos/{repo}/contents/{quote(path)}"])
                    query += f"&path={quote(path)}"
                newer = [c for c in gh_json([query]) if c["sha"] != commit]
            except Exception as exc:  # network, moved repo, rate limit: never a pass
                print(f"skipped  {label}: {exc}")
                skipped += 1
                continue
            if not newer:
                print(f"current  {label}: nothing new since {commit[:7]}")
                continue
            scope = "touching that path" if path else "in the repo (no path recorded)"
            print(f"drift    {label}: {len(newer)} upstream commit(s) {scope} since {commit[:7]}")
            for c in newer[: 10 if path else 3]:
                print(f"           {c['sha'][:7]} {c['commit']['message'].splitlines()[0][:90]}")
    return skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lock", type=Path, default=ROOT / "skills-lock.json")
    ap.add_argument("--skills-dir", type=Path, default=ROOT / "skills")
    ap.add_argument("--update", nargs="*", metavar="SLUG", help="re-record hashes (all, or the named skills)")
    ap.add_argument("--upstream", action="store_true", help="list upstream commits since the recorded one")
    args = ap.parse_args()

    lock = load(args.lock)
    if args.update is not None:
        names = args.update or sorted(lock["skills"])
        for slug in names:
            if slug not in lock["skills"]:
                print(f"{slug}: not in the lockfile; add its upstreams by hand first", file=sys.stderr)
                return 2
            lock["skills"][slug]["computedHash"] = folder_hash(args.skills_dir / slug)
        args.lock.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"re-recorded {len(names)} skill hash(es)")
        return 0

    problems = check(lock, args.skills_dir)
    for p in problems:
        print(f"FAIL  {p}")
    if problems:
        return 1
    print(f"ok  {len(lock['skills'])} vendored skills match skills-lock.json")
    if args.upstream:
        upstream_report(lock)
    return 0


if __name__ == "__main__":
    sys.exit(main())
