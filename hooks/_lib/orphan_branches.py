"""Local, read-only evidence shared by SessionStart and the recovery preview."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

MAX_COMMITS = 1024
LOOKBACK = 256


def git(vault: Path, *args: str, lines=(), timeout=3) -> bytes:
    # Never fetch missing objects, refresh the index or inherit another checkout.
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1")
    data = b"".join(line + b"\n" for line in lines)
    return subprocess.run(["git", "-C", str(vault), *args], input=data, env=env,
                          capture_output=True, check=True, timeout=timeout).stdout


def preview_command(vault: Path) -> str:
    tool = Path(__file__).resolve().parents[2] / "scripts/recover-orphan-claude-branches.py"
    return shlex.join([sys.executable, str(tool), "--vault", str(vault), "--dry-run"])


@dataclass
class Branch:
    name: str
    tip: bytes
    attached: bool
    fork: bytes | None = None
    landed: bytes | None = None


@dataclass
class Scan:
    base: str
    head: bytes
    branches: list[Branch]


def _base(vault: Path) -> tuple[str, bytes]:
    rows = git(vault, "for-each-ref", "--format=%(refname) %(objectname) %(symref)",
               "refs/heads/main", "refs/heads/master", "refs/remotes/origin/HEAD")
    local = {}
    default = None
    for row in rows.splitlines():
        ref, sha, target = row.split(b" ", 2)
        if ref == b"refs/remotes/origin/HEAD":
            default = target.removeprefix(b"refs/remotes/origin/")
        elif ref in (b"refs/heads/main", b"refs/heads/master") and not target:
            local[ref.removeprefix(b"refs/heads/")] = sha
    if len(local) == 1:
        default = next(iter(local))
    if default not in local:
        raise ValueError("Cannot identify a single local main or master branch.")
    return default.decode("ascii"), local[default]


def _match_squashes(vault: Path, scan: Scan) -> None:
    """Compare the whole branch against ONE subsequent integration commit.

    Git's raw tree records include paths, modes and full before/after object
    IDs, even for binary files. A match proves historical integration only.
    Neither a similar subject nor a partial match is enough to silence a branch.
    """
    candidates = [b for b in scan.branches if b.fork and b.fork != scan.head]
    if not candidates:
        return
    history = git(vault, "rev-list", "--first-parent", "--parents",
                  f"--max-count={LOOKBACK}", scan.head.decode("ascii"))
    recent = {sha: parents for sha, *parents in map(bytes.split, history.splitlines())}
    positions = {sha: i for i, sha in enumerate(recent)}
    pairs = {b.tip: b.fork for b in candidates if b.fork in positions}
    if not pairs:
        return
    limit = max(positions[fork] for fork in pairs.values())
    commits = [sha for sha in list(recent)[:limit] if len(recent[sha]) == 1]
    # git diff-tree --stdin accepts 'tip parent' for a synthetic comparison.
    # Keep bytes, including Git's unambiguous C-quoting of unusual filenames.
    lines = [tip + b" " + fork for tip, fork in pairs.items()] + commits
    raw = git(vault, "diff-tree", "--stdin", "--always", "--raw", "--no-abbrev",
              "--no-renames", "-r", lines=lines)
    changes = {}
    current = None
    for line in raw.split(b"\n"):
        if line.startswith(b":") and current is not None:
            changes[current].append(line)
        elif line:
            current = line
            changes[current] = []
    if list(changes) != list(pairs) + commits:
        raise ValueError("Incomplete tree comparison.")
    for branch in candidates:
        delta = changes.get(branch.tip)
        if delta:
            branch.landed = next((sha for sha in commits
                                  if positions[sha] < positions[branch.fork]
                                  and changes[sha] == delta), None)
    _drop_undone(vault, scan, changes)


def _drop_undone(vault: Path, scan: Scan, changes: dict) -> None:
    """A squash later reverted on the base is not landed: keep the branch visible.

    One call compares the base head with every matched tip. A path where the
    head still holds the branch's starting object (or still lacks a file the
    branch added) means the change was undone. Later edits stay landed.
    """
    landed = [b for b in scan.branches if b.landed]
    if not landed:
        return
    tips = list(dict.fromkeys(b.tip for b in landed))
    raw = git(vault, "diff-tree", "--stdin", "--always", "--raw", "--no-abbrev",
              "--no-renames", "-r", lines=[tip + b" " + scan.head for tip in tips])
    drift = {}
    current = None
    for line in raw.split(b"\n"):
        if line.startswith(b":") and current is not None:
            meta, path = line.split(b"\t", 1)
            drift[current][path] = meta.split()[2]
        elif line:
            current = line
            drift[current] = {}
    if list(drift) != tips:
        raise ValueError("Incomplete tree comparison.")
    for branch in landed:
        head_now = drift[branch.tip]
        for line in changes[branch.tip]:
            meta, path = line.split(b"\t", 1)
            if head_now.get(path) == meta.split()[2]:
                branch.landed = None
                break


def inspect_branches(vault: Path) -> Scan:
    """At most six Git calls regardless of branch count (MYC-2361)."""
    base, head = _base(vault)
    refs = git(vault, "for-each-ref", "--no-merged=" + head.decode("ascii"),
               "--format=%(refname) %(objectname) %(if)%(worktreepath)%(then)y%(else)n%(end)",
               "refs/heads/claude/")
    branches = [Branch(os.fsdecode(ref.removeprefix(b"refs/heads/")), sha, active == b"y")
                for ref, sha, active in map(bytes.split, refs.splitlines())]
    scan = Scan(base, head, branches)
    if not branches:
        return scan
    graph = git(vault, "rev-list", "--parents", f"--max-count={MAX_COMMITS + 1}",
                "--stdin", lines=[b.tip for b in branches] + [b"^" + head])
    parents = {sha: rest for sha, *rest in map(bytes.split, graph.splitlines())}
    # Truncated history, merge commits, or an unknown fork stay visible.
    if len(parents) > MAX_COMMITS:
        return scan
    if any(b.tip not in parents for b in branches):
        raise ValueError("Incomplete branch history.")
    for branch in branches:
        sha = branch.tip
        while sha in parents and len(parents[sha]) == 1:
            sha = parents[sha][0]
        if sha not in parents:
            branch.fork = sha
    _match_squashes(vault, scan)
    return scan
