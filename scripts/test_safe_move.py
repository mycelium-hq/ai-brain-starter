#!/usr/bin/env python3
"""Runs scripts/safe-move.py on a throwaway sample vault and checks what a
member depends on: links still work after a move or rename, a destination that
differs only by letter case is refused (nothing overwritten), a linked note is
not archived, and plan/dry-run change nothing.

Plain script, no pytest (the CI job runs scripts/test_*.py directly on 3.9).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "safe-move.py"
sys.path.insert(0, str(SCRIPT.parent.parent / "hooks"))
from _lib.safe_read import safe_read_text  # noqa: E402
FAILS: list[str] = []


def check(cond: bool, what: str) -> None:
    print(("  ok   " if cond else "  FAIL ") + what)
    if not cond:
        FAILS.append(what)


def run(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONIOENCODING="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True,
                          text=True, encoding="utf-8", env=env)


def write(vault: Path, rel: str, text: str) -> None:
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def read(vault: Path, rel: str) -> str:
    return safe_read_text(vault / rel).text or ""


def snapshot(vault: Path) -> dict[str, str]:
    return {p.relative_to(vault).as_posix(): safe_read_text(p).text
            for p in vault.rglob("*") if p.is_file()}


def build(vault: Path) -> None:
    write(vault, "Chat from March 15.md", "Pricing ideas. See [notes](Notes/todo.md).\n")
    write(vault, "Journal/2026-03-16.md",
          "Re-read [[Chat from March 15]] and [[Chat from March 15#Ideas|the chat]].\n"
          "Also ![[Chat from March 15]] and [md](../Chat%20from%20March%2015.md).\n")
    write(vault, "Notes/todo.md", "- [ ] follow up\n")
    write(vault, "Notes/Index.md", "[[Notes/todo]] and [[todo|my list]]\n")
    write(vault, "People/context.md", "existing note, must survive\n")
    write(vault, "Inbox/Context.md", "inbox note\n")
    write(vault, "Utility chat.md", "how do I resize an image\n")
    write(vault, "Linked chat.md", "linked\n")
    write(vault, "Home.md", "[[Linked chat]]\n")
    write(vault, ".claude/hooks/daily.py", "NOTE = 'Notes/todo.md'\n")


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        home.mkdir()
        vault = Path(tmp) / "vault"
        build(vault)
        before = snapshot(vault)

        print("plan lists referrers and changes nothing")
        r = run(home, "plan", "--vault", str(vault), "--move", "Chat from March 15.md",
                "AI Chats/Pricing brainstorm.md")
        check(r.returncode == 0, f"plan exits 0 (got {r.returncode}: {r.stderr.strip()})")
        check("Journal/2026-03-16.md" in r.stdout, "plan names the journal that links to it")
        check(snapshot(vault) == before, "plan changed nothing")

        print("move without --apply changes nothing")
        r = run(home, "move", "--vault", str(vault), "--move", "Chat from March 15.md",
                "AI Chats/Pricing brainstorm.md")
        check(r.returncode == 0 and snapshot(vault) == before, "dry run changed nothing")

        print("rename + move with --apply keeps every link working")
        r = run(home, "move", "--vault", str(vault), "--apply", "--move",
                "Chat from March 15.md", "AI Chats/Pricing brainstorm.md")
        check(r.returncode == 0, f"move exits 0 (got {r.returncode}: {r.stdout}{r.stderr})")
        check(not (vault / "Chat from March 15.md").exists(), "original removed")
        moved = read(vault, "AI Chats/Pricing brainstorm.md")
        check(moved.startswith("Pricing ideas."), "content arrived intact")
        check("](../Notes/todo.md)" in moved, "moved note's own relative link fixed")
        j = read(vault, "Journal/2026-03-16.md")
        check("[[Pricing brainstorm]]" in j, "bare wikilink renamed")
        check("[[Pricing brainstorm#Ideas|the chat]]" in j, "heading + alias kept")
        check("![[Pricing brainstorm]]" in j, "embed renamed")
        check("](../AI%20Chats/Pricing%20brainstorm.md)" in j, "markdown link repointed")
        check("Chat from March 15" not in j, "no stale link left")
        backups = list((home / ".ai-brain" / "safe-move-backups").glob("*/manifest.json"))
        check(len(backups) == 1, "backup + manifest written outside the vault")

        print("moving into a folder updates path links and hook paths")
        r = run(home, "move", "--vault", str(vault), "--apply", "--move",
                "Notes/todo.md", "Tasks/")
        check(r.returncode == 0, f"folder move exits 0 ({r.stdout}{r.stderr})")
        idx = read(vault, "Notes/Index.md")
        check("[[Tasks/todo]]" in idx, "path wikilink repointed")
        check("[[todo|my list]]" in idx, "bare wikilink still resolves, left alone")
        hook = read(vault, ".claude/hooks/daily.py")
        check("'Tasks/todo.md'" in hook, "path in a hook updated")
        moved = read(vault, "AI Chats/Pricing brainstorm.md")
        check("](../Tasks/todo.md)" in moved, "markdown link to it repointed")

        print("a destination that differs only by letter case is refused")
        snap = snapshot(vault)
        r = run(home, "move", "--vault", str(vault), "--apply", "--move",
                "Inbox/Context.md", "People/Context.md")
        check(r.returncode == 1, f"case clash exits 1 (got {r.returncode})")
        check("letter case" in r.stdout, "says why")
        check(snapshot(vault) == snap, "nothing overwritten or moved")
        check(read(vault, "People/context.md").startswith("existing"),
              "existing note survived")

        print("an exact existing destination is refused")
        r = run(home, "move", "--vault", str(vault), "--apply", "--move",
                "Inbox/Context.md", "Notes/Index.md")
        check(r.returncode == 1 and snapshot(vault) == snap, "never overwrites")

        print("renaming a file's own letter case works")
        r = run(home, "move", "--vault", str(vault), "--apply", "--move",
                "People/context.md", "People/Context.md")
        check(r.returncode == 0, f"own case rename exits 0 ({r.stdout}{r.stderr})")
        names = os.listdir(vault / "People")
        check(names == ["Context.md"], f"file now spelled Context.md ({names})")
        check(read(vault, "People/Context.md").startswith("existing"),
              "content kept")

        print("archive instead of delete")
        r = run(home, "archive", "--vault", str(vault), "--apply", "Utility chat.md")
        check(r.returncode == 0 and (vault / "_archive/Utility chat.md").exists()
              and not (vault / "Utility chat.md").exists(), "unlinked note archived")
        snap = snapshot(vault)
        r = run(home, "archive", "--vault", str(vault), "--apply", "Linked chat.md")
        check(r.returncode == 1 and snapshot(vault) == snap, "linked note is not archived")
        check("Home.md" in r.stdout, "names what still links to it")

    if FAILS:
        print(f"\n{len(FAILS)} check(s) failed")
        return 1
    print("\nall safe-move checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
