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

        print("review cases: prose untouched, sibling links, tables, .md links, ambiguity")
        v2 = Path(tmp) / "vault2"
        write(v2, "Note.md", "root note\n")
        write(v2, "sub/Note.md", "[x](Note.md) links to itself\n")
        write(v2, "sub/prose.md", "see Note.md in your folder. Also [[Note]].\n")
        write(v2, "A/Deep.md", "deep\n")
        write(v2, "A/ref.md", "[[Deep.md]] and |[[Deep\\|alias]]|\n")
        write(v2, "Lab/Topic.md", "t\n")
        write(v2, "b/Topic.md", "other\n")
        write(v2, "c/r.md", "[[b/Topic]]\n")
        write(v2, "scripts/run.py", "X = 'Note.md'\n")
        r = run(home, "move", "--vault", str(v2), "--apply", "--move", "Note.md", "Moved/Renamed.md")
        check(r.returncode == 1, f"bare [[Note]] that could mean two notes refuses (got {r.returncode})")
        check("full path" in r.stdout, "says how to fix the ambiguous link")
        write(v2, "sub/prose.md", "see Note.md in your folder. Also [[sub/Note]].\n")
        r = run(home, "move", "--vault", str(v2), "--apply", "--move", "Note.md", "Moved/Renamed.md")
        check(r.returncode == 0, f"move after making the link a path exits 0 ({r.stdout})")
        check(read(v2, "sub/Note.md") == "[x](Note.md) links to itself\n", "sibling's own link untouched")
        check(read(v2, "sub/prose.md").startswith("see Note.md in your folder."), "prose never edited")
        check("X = 'Note.md'" in read(v2, "scripts/run.py"), "bare name in a script only listed")
        r = run(home, "move", "--vault", str(v2), "--apply", "--move", "A/Deep.md", "D/Deep2.md")
        check(r.returncode == 0, f"Deep move exits 0 ({r.stdout}{r.stderr})")
        ref = read(v2, "A/ref.md")
        check("[[Deep2.md]]" in ref, "[[Note.md]] form found and renamed")
        check("[[Deep2\\|alias]]" in ref, "table-escaped alias link renamed")
        r = run(home, "move", "--vault", str(v2), "--apply", "--move", "Lab/Topic.md", "Lab/Topic2.md")
        check(read(v2, "c/r.md") == "[[b/Topic]]\n", "[[b/Topic]] not mistaken for Lab/Topic")
        r = run(home, "move", "--vault", str(v2), "--move", "b/Topic.md", "C:/x.md")
        check(r.returncode == 2, "a drive path outside the vault is refused")

        print("canvas cards follow the move")
        write(v2, "board.canvas", '{"nodes":[{"type":"file","file":"D/Deep2.md"},{"type":"file","file":"Lab/Topic2.md"}]}')
        write(v2, "Top.md", "top\n")
        write(v2, "b2.canvas", '{"nodes":[{"type":"file","file":"Top.md"}]}')
        r = run(home, "move", "--vault", str(v2), "--apply", "--move", "D/Deep2.md", "E/Deep3.md",
                "--move", "Top.md", "E/Top.md")
        check(r.returncode == 0, f"canvas move exits 0 ({r.stdout})")
        check('"file":"E/Deep3.md"' in read(v2, "board.canvas"), "canvas card path rewritten")
        check('"file":"Lab/Topic2.md"' in read(v2, "board.canvas"), "other canvas card untouched")
        check('"file":"E/Top.md"' in read(v2, "b2.canvas"), "root-level canvas card rewritten")

    if FAILS:
        print(f"\n{len(FAILS)} check(s) failed")
        return 1
    print("\nall safe-move checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
