#!/usr/bin/env python3
"""
Two made-up students, one in English and one in Spanish, go through the kit.

Everything runs through the real scripts and hooks, in a temporary home folder
and a temporary vault, on macOS, Linux and Windows. Each step checks something
the student would notice: a note that disappeared, an answer that was lost, a
folder they did not make.

Plain script, no pytest (CI runs scripts/test_*.py directly on 3.9).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
META = "⚙️ Meta"
PENDING = 'session_label: "update pending"'
FAILURES: list[str] = []


def check(ok: bool, what: str, detail: object = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        FAILURES.append(what)
        if detail != "":
            print(f"       {str(detail)[:600]}")


def find_bash() -> str | None:
    """Git's bash on Windows: the first `bash` on PATH there can be WSL's."""
    if os.name != "nt":
        return shutil.which("bash")
    git = shutil.which("git")
    for root in Path(git).resolve().parents if git else ():
        if (root / "bin" / "bash.exe").is_file():
            return str(root / "bin" / "bash.exe")
    return None


BASH = find_bash()


class Student:
    def __init__(self, lang: str, root: Path, goodbye: str, wrote: str):
        self.lang, self.goodbye, self.wrote = lang, goodbye, wrote
        self.home = root / "home"
        self.vault = root / "vault"
        self.meta = self.vault / META
        (self.home / ".claude").mkdir(parents=True)
        self.meta.mkdir(parents=True)
        (self.vault / "CLAUDE.md").write_text("# Notes\n", encoding="utf-8")
        self.env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("CLAUDE", "CLOSING_SIGNAL", "AI_BRAIN", "VAULT", "ANTHROPIC"))
        }
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        PYTHONUTF8="1", CLOSE_MAX_LOAD_PER_CORE="9999")

    def run(self, argv: list, payload: dict | None = None, **env: str):
        return subprocess.run(
            [str(a) for a in argv], cwd=self.vault, env={**self.env, **env},
            input=json.dumps(payload or {}), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=180,
        )

    def hook(self, name: str, payload: dict):
        return self.run([sys.executable, REPO / "hooks" / name],
                        {"cwd": str(self.vault), **payload})

    def sync_vault_scripts(self):
        return self.run([BASH, (REPO / "scripts/sync-vault-scripts.sh").as_posix(),
                         "--vault", self.vault.as_posix()], AI_BRAIN_PYTHON=sys.executable)

    def stop(self, session: str):
        """End of a turn: the Stop hook the installer wires, from the vault."""
        return self.run([BASH, (self.meta / "scripts/session-end-hook.sh").as_posix()],
                        {"session_id": session}, VAULT_ROOT=self.vault.as_posix())

    def say(self, text: str, session: str = "s1") -> str:
        """What the goodbye hook adds to this message ("" for nothing)."""
        out = self.hook("detect-closing-signal.py", {"prompt": text, "session_id": session}).stdout
        try:
            reply = json.loads(out)
        except ValueError:
            return out
        return reply.get("hookSpecificOutput", {}).get("additionalContext", "")

    def notes(self, folder: str = "Sessions") -> dict[str, str]:
        return {p.name: p.read_text(encoding="utf-8")
                for p in (self.meta / folder).glob("*.md")}


def note(body: str, label: str = "update pending") -> str:
    return (f'---\ntype: session\nworktree: main\nsession_label: "{label}"\n---\n\n'
            "# Session — 2026-01-05 10:00\n\n## What happened\n\n"
            f"<!-- Brief summary of the session. -->\n{body}\n## Decisions\n\n"
            "## Pending / incomplete\n\n<!-- Background tasks. -->\n")


def session_notes_are_kept(s: Student) -> None:
    synced = s.sync_vault_scripts()
    check((s.meta / "scripts/session-end-hook.sh").is_file(),
          "setup copies the vault scripts", synced.stdout + synced.stderr)

    # Goodbye: the hook prepares the note, Claude fills it in and forgets the label.
    asked = s.say(s.goodbye)
    prepared = s.notes()
    check(len(prepared) == 1 and "session_label" in asked,
          "a goodbye prepares one note and asks for its label", list(prepared))
    name, text = next(iter(prepared.items()))
    path = s.meta / "Sessions" / name
    path.write_text(text.replace("## What happened\n", f"## What happened\n\n- **{s.wrote}**\n", 1),
                    encoding="utf-8")
    s.stop("s1")
    kept = path.read_text(encoding="utf-8") if path.exists() else ""
    check(PENDING not in kept and f'session_label: "{s.wrote}"' in kept,
          "the filled note gets a real label", kept[:300])
    last = s.meta / "Last Session.md"
    check(last.exists() and s.wrote in last.read_text(encoding="utf-8"),
          "the filled note shows in Last Session")

    # Eight days later: notes from before this fix, still marked as pending.
    old = (dt.date.today() - dt.timedelta(days=12)).isoformat()
    folder, archive = s.meta / "Sessions", s.meta / "Sessions" / "Archive"
    archive.mkdir(exist_ok=True)
    (folder / f"{old}T10-00-main-aaaa.md").write_text(note(s.wrote + "\n"), encoding="utf-8")
    (folder / f"{old}T11-00-main-bbbb.md").write_text(note(""), encoding="utf-8")
    (folder / f"{old}T12-00-main-cccc.md").write_text(
        note("").replace("## Decisions\n", "## Decisions\n\n### Lisbon in May\n"), encoding="utf-8")
    (folder / f"{old}T13-00-main-dddd.md").write_text(note("new\n", "x"), encoding="utf-8")
    (archive / f"{old}T13-00-main-dddd.md").write_text("already archived", encoding="utf-8")
    s.stop("s2")
    archived = s.notes("Sessions/Archive")
    check(s.wrote in archived.get(f"{old}T10-00-main-aaaa.md", ""),
          "an old filled note is archived, not deleted", list(archived))
    check(f"{old}T12-00-main-cccc.md" in archived, "a note with only a heading of its own is kept")
    check(f"{old}T11-00-main-bbbb.md" not in {**s.notes(), **archived},
          "an old note nobody wrote in is cleaned up")
    check(archived[f"{old}T13-00-main-dddd.md"] == "already archived"
          and f"{old}T13-00-main-dddd.md" in s.notes(),
          "archiving never replaces another note")


def update_repairs_labels(s: Student) -> None:
    """An update that brings the new index gives hidden notes back at once."""
    recent = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    path = s.meta / "Sessions" / f"{recent}T09-00-main-eeee.md"
    path.write_bytes(note("Lisbon trip\n").replace("\n", "\r\n").encode("utf-8"))
    untouched = s.meta / "Sessions" / f"{recent}T08-00-main-ffff.md"
    untouched.write_text(note(""), encoding="utf-8")
    (s.meta / "scripts/aggregate-sessions.py").write_text("# version 1.6.0\n", encoding="utf-8")
    out = s.sync_vault_scripts()
    raw = path.read_bytes().decode("utf-8")
    check('session_label: "Lisbon trip"' in raw and raw.count("\r\n") == raw.count("\n"),
          "an update labels a filled note and changes nothing else", out.stdout[-400:] + raw[:200])
    check(PENDING in untouched.read_text(encoding="utf-8"), "an update leaves an empty note alone")


def one_meta_folder(s: Student) -> None:
    s.hook("post-tool-use-learnings.py", {
        "tool_name": "Bash", "session_id": "s1", "tool_input": {"command": "false"},
        "tool_response": {"exitCode": 1, "stderr": "boom"}})
    metas = sorted(p.name for p in s.vault.iterdir() if p.name.endswith("Meta"))
    check(metas == [META] and any((s.meta / "Learnings").glob("*.md")),
          "a failed command does not create a second Meta folder", metas)

    # A vault that already has the second folder keeps using the real one.
    vault = s.vault.parent / "affected"
    (vault / "Meta" / "Learnings").mkdir(parents=True)
    (vault / META).mkdir()
    found = s.run([sys.executable, REPO / "scripts/_meta_resolver.py", vault]).stdout.strip()
    check(Path(found).name == META, "an extra Meta folder does not take over the journal index", found)


STEPS = [session_notes_are_kept, update_repairs_labels, one_meta_folder]


def main() -> int:
    if BASH is None:
        print("SKIPPED: no bash on this machine, the vault scripts cannot run")
        return 1 if os.environ.get("CI") else 0
    for lang, goodbye, wrote in (
        ("en", "bye, thanks that's all", "Planned the garden budget"),
        ("es", "chao, eso es todo por hoy", "Organicé el cumpleaños de mi mamá"),
    ):
        print(f"\n{lang}: a new student")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) \
                else tempfile.TemporaryDirectory() as tmp:
            student = Student(lang, Path(tmp).resolve(), goodbye, wrote)
            for step in STEPS:
                step(student)
    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nboth students pass")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
