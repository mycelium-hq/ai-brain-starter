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
    def __init__(self, lang: str, root: Path, goodbye: str, wrote: str,
                 meta: str = META):
        self.lang, self.goodbye, self.wrote = lang, goodbye, wrote
        self.home = root / "home"
        self.vault = root / "vault"
        self.meta = self.vault / meta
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
        if os.name == "nt":  # what a Windows student without bash runs
            return self.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                             REPO / "scripts/sync-vault-scripts.ps1", "-Vault", self.vault])
        return self.run([BASH, (REPO / "scripts/sync-vault-scripts.sh").as_posix(),
                         "--vault", self.vault.as_posix()], AI_BRAIN_PYTHON=sys.executable)

    def stop(self, session: str):
        """End of a turn: the Stop hook the installer wires, from the vault."""
        return self.run([BASH, (self.meta / "scripts/session-end-hook.sh").as_posix()],
                        {"session_id": session}, VAULT_ROOT=self.vault.as_posix())

    def say(self, text: str, session: str = "s1", so_far: list | None = None,
            new: bool = False) -> str:
        """What the goodbye hook adds to this message ("" for nothing).
        `so_far` is the conversation, as (role, content[, other fields]); in a `new` one
        Claude Code names a transcript it has not written yet."""
        payload = {"prompt": text, "session_id": session}
        transcript = self.home / f"{session}.jsonl"
        if new:
            payload["transcript_path"] = str(transcript)
        if so_far is not None:
            transcript.write_text("".join(
                json.dumps({"type": role, "message": {"role": role, "content": content},
                            **(extra[0] if extra else {})}) + "\n"
                for role, content, *extra in so_far), encoding="utf-8")
            payload["transcript_path"] = str(transcript)
        out = self.hook("detect-closing-signal.py", payload).stdout
        try:
            reply = json.loads(out)
        except ValueError:
            return out
        return reply.get("hookSpecificOutput", {}).get("additionalContext", "")

    def notes(self, folder: str = "Sessions") -> dict[str, str]:
        return {p.name: p.read_text(encoding="utf-8", errors="replace")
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
    check(f"{old}T11-00-main-bbbb.md" in archived, "clean-up deletes nothing, not even an empty note")
    check(archived[f"{old}T13-00-main-dddd.md"] == "already archived"
          and f"{old}T13-00-main-dddd.md" in s.notes(),
          "archiving never replaces another note")


LABELS = {  # what somebody wrote -> the label it gets
    "> [!note] Lisbon plan": "Lisbon plan",
    "- [x] Buy bread": "Buy bread",
    "[[Maria Lopez|Maria]] called": "Maria called",
    "<!-- two\nlines -->\nCalled the bank": "Called the bank",
    "<!-- a --> I took the job <!-- b -->": "I took the job",
    '«Sí» "quoted" \\ slash': '«Sí» "quoted" \\ slash',
    "---\nRead [the_doc](https://example.com/a_b)": "Read the_doc",
}


def odd_notes_are_safe(s: Student) -> None:
    folder = s.meta / "Sessions"
    day = (dt.date.today() - dt.timedelta(days=1)).isoformat()
    paths = {}
    for i, wrote in enumerate(LABELS):
        paths[wrote] = folder / f"{day}T10-0{i}-main.md"
        paths[wrote].write_text(note(wrote + "\n"), encoding="utf-8")
    bom = folder / f"{day}T11-00-main.md"
    bom.write_text("\ufeff" + note("Lisbon trip\n"), encoding="utf-8")
    titled = folder / f"{day}T11-01-main.md"
    titled.write_text(note("").replace("# Session — 2026-01-05 10:00", "# Session — Took the job"),
                      encoding="utf-8")
    quoting = folder / f"{day}T11-02-main.md"
    quoting.write_text(note(f"The label said {PENDING}\n{PENDING}\n", "Fixed labels"),
                       encoding="utf-8")
    before = quoting.read_bytes()
    (folder / f"{day}T11-03-main.md").write_bytes(b"---\ntype: session\n---\ncaf\xe9\n")
    locked = folder / f"{day}T11-04-main.md"
    locked.write_text(note("Lisbon trip\n"), encoding="utf-8")
    locked.chmod(0o444)
    done = s.run([sys.executable, s.meta / "scripts/aggregate-sessions.py"])
    locked.chmod(0o644)

    def label(path: Path) -> str:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("session_label: "):
                return json.loads(line.partition(": ")[2])
        return ""

    got = {wrote: label(path) for wrote, path in paths.items()}
    check(got == LABELS, "labels read like a title", {k: v for k, v in got.items() if v != LABELS[k]})
    check(label(bom) == "Lisbon trip" and label(titled) == "Took the job",
          "a note from a Windows editor, or with only a title, gets its label",
          [label(bom), label(titled)])
    archived = [t for t in s.notes("Sessions/Archive").values() if f"{s.wrote}\n" in t]
    check(bool(archived) and all(f'session_label: "{s.wrote}"' in t for t in archived),
          "a note archived before it had a label still gets one")
    check(quoting.read_bytes() == before, "a note that already has a label is not touched")
    check(done.returncode == 0, "one unreadable note does not stop Last Session", done.stderr[-400:])
    check(not list(folder.glob(".label-*")), "no leftover files")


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

    (s.meta / "Promotion-Candidates").mkdir()
    (s.meta / "Promotion-Candidates/abc12345.md").write_text("candidate", encoding="utf-8")
    report = s.run([sys.executable, REPO / "scripts/closed-loop-week-report.py",
                    "--vault-root", s.vault])
    check("1 promotion candidate" in report.stdout, "the weekly report finds what was learned",
          report.stdout[:300] + report.stderr[-300:])

    # A vault that already has the second folder keeps using the real one.
    vault = s.vault.parent / "affected"
    (vault / "Meta" / "Learnings").mkdir(parents=True)
    (vault / META).mkdir()
    found = s.run([sys.executable, REPO / "scripts/_meta_resolver.py", vault]).stdout.strip()
    check(Path(found).name == META, "an extra Meta folder does not take over the journal index", found)

    # A vault that came with a plain Meta folder keeps it, and only it.
    plain = Student(s.lang, s.vault.parent / "plain", s.goodbye, s.wrote, meta="Meta")
    plain.sync_vault_scripts()
    (plain.meta / "Sessions").mkdir(exist_ok=True)
    (plain.meta / "Sessions/2026-01-05T10-00-main.md").write_text(note(s.wrote), encoding="utf-8")
    plain.run([sys.executable, plain.meta / "scripts/aggregate-sessions.py"])
    last = plain.meta / "Last Session.md"
    check(last.is_file() and s.wrote in last.read_text(encoding="utf-8")
          and sorted(p.name for p in plain.vault.iterdir() if p.is_dir()) == ["Meta"],
          "a vault with a plain Meta folder works without a second one")


def their_choices_survive_an_update(s: Student) -> None:
    """Setup used to write a journal skill of their own over the bundled one."""
    habit = {"en": "Swim twice a week", "es": "Nadar dos veces por semana"}[s.lang]
    skills = s.home / ".claude/skills"
    journal = skills / "daily-journal"
    journal.mkdir(parents=True)
    (journal / "SKILL.md").write_text(f"# Daily journal\n\n- {habit}\n", encoding="utf-8")
    # A kit with a history of its own: CI checks this repo out without one.
    kit = s.home / "kit"
    bundled = kit / "skills/daily-journal/SKILL.md"
    bundled.parent.mkdir(parents=True)
    git = ["git", "-C", kit, "-c", "user.name=t", "-c", "user.email=t@example.com",
           "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"]
    s.run([*git, "init", "-q"])
    for text in ("# Daily journal\n\nversion one\n", "# Daily journal\n\nversion two\n"):
        bundled.write_bytes(text.encode())
        s.run([*git, "add", "."])
        s.run([*git, "commit", "-qm", "kit"])
    where = {"ABS_SYNC_STARTER_DIR": str(kit), "ABS_SYNC_INSTALL_DIR": str(skills),
             "ABS_SKILL_DIR": str(kit)}

    def sync(*args: str):
        return s.run([sys.executable, REPO / "scripts/sync-skills.py", *args], **where)

    def session_start() -> str:
        return s.run([sys.executable, REPO / "hooks/surface-deployed-hooks-behind.py"],
                     {"hook_event_name": "SessionStart"}, **where).stdout

    sync()
    copies = [p for p in journal.glob("SKILL.md.bak-*")
              if habit in p.read_text(encoding="utf-8")]
    check(len(copies) == 1, "an update keeps a copy of their own journal skill", copies)
    asked = session_start()
    check(bool(copies) and copies[0].name in asked and "About me/Accountability.md" in asked,
          "the next session is asked to move their choices into their notes", asked[:400])
    moved = sync("--answers-moved")
    check("--answers-moved" not in session_start() and copies[0].is_file(),
          "once moved, nobody is asked again and the copy stays", moved.stdout + moved.stderr)

    # An older journal the kit shipped, even with Windows line endings, is not theirs.
    old = journal / "SKILL.md.bak-2026-01-01-0900"
    old.write_bytes(b"# Daily journal\r\n\r\nversion one\r\n")
    check("--answers-moved" not in session_start(), "the kit's own older journal is not taken for theirs")
    old.write_text(f"# Daily journal\n\n- {habit}, again\n", encoding="utf-8")
    (kit / ".git/shallow").write_text(
        s.run([*git, "rev-parse", "HEAD"]).stdout, encoding="utf-8")
    check("--answers-moved" not in session_start(), "a kit without its history asks nothing")



def their_own_logs_survive(s: Student) -> None:
    """Text they kept in Last Session or Decision Log before the kit wrote those."""
    for meta in (META, "Meta"):
        v = Student(s.lang, s.vault.parent / f"logs {meta}", s.goodbye, s.wrote, meta=meta)
        v.sync_vault_scripts()
        for folder in ("Sessions", "Decisions"):
            (v.meta / folder).mkdir(exist_ok=True)
        (v.meta / "Sessions/2026-01-05T10-00-main.md").write_text(note(s.wrote), encoding="utf-8")
        (v.meta / "Decisions/2026-01-05T10-00-lisbon.md").write_text(
            "---\ntype: decision\n---\n\n## Lisbon\n", encoding="utf-8")
        long_story = "".join(f"Day {i}: walked by the river.\n" for i in range(1500))
        (v.meta / "Last Session.md").write_text("My first line\n" + long_story, encoding="utf-8")
        (v.meta / "Decision Log.md").write_text(
            "# Decision Log\n\n| 2025-12-01 | Move to the coast |\n", encoding="utf-8")
        # Two sessions that close together, then four more goodbyes.
        pairs = [subprocess.Popen([sys.executable, str(v.meta / f"scripts/aggregate-{name}.py")],
                                  env=v.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                 for name in ("sessions", "decisions") for _ in range(4)]
        check(all(p.wait(timeout=180) == 0 for p in pairs), f"{meta}: goodbyes at the same time work")
        for _ in range(4):
            for name in ("sessions", "decisions"):
                v.run([sys.executable, v.meta / f"scripts/aggregate-{name}.py"])
            for backup in v.meta.glob("*.bak-*"):
                backup.unlink()  # the three that are kept are soon newer ones
        texts = [p.read_text(encoding="utf-8") for sub in ("", "Sessions")
                 for p in (v.meta / sub).glob("*.md")]
        check(sum("My first line" in t and "Day 1499:" in t for t in texts) >= 1
              and "Day 1499:" in (v.meta / "Sessions/legacy-pre-split.md").read_text(encoding="utf-8"),
              f"{meta}: what they wrote in Last Session is still there after five goodbyes")
        check(any("Move to the coast" in t for t in texts),
              f"{meta}: what they wrote in Decision Log is still there after five goodbyes")
        log = v.meta / "Last Session.md"
        log.write_bytes(log.read_text(encoding="utf-8").replace("⚙️", "").replace("—", "-")
                        .encode("cp1252", "replace") + "\ncumpleaños\n".encode("cp1252"))
        v.run([sys.executable, v.meta / "scripts/aggregate-sessions.py"])
        check(any("cumpleaños".encode("cp1252") in p.read_bytes()
                  for p in v.meta.glob("Last Session (original*.md")),
              f"{meta}: a log saved again in an old Windows encoding keeps its accents in a copy")
        older = (v.meta / "Sessions/legacy-pre-split.md").read_text(encoding="utf-8")
        check(older.count("Day 1499:") == 1, f"{meta}: it is kept once, not once per goodbye")


WORK = {  # messages in the middle of a task: nothing closes, nothing is asked
    "en": ["I'm wrapping up the report, add the totals", "remind me later to call the bank",
           "tell Ana we'll talk tomorrow", "how do I get a good night's sleep?"],
    "es": ["ya terminé la tarea 1, ahora la 2", "escríbele a Juan que nos hablamos mañana",
           "eso es todo lo que tengo de la reunión, haz el resumen", "tengo plazo hasta mañana"],
}
UNCLEAR = {"en": ["thanks", "I'm done", "ok"], "es": ["listo", "gracias", "ya quedó"]}
ASKED = {"en": "Shall I close the session and save everything?",
         "es": "¿Quieres que cierre la sesión y guarde todo?"}
YES = {"en": ["yes please", "yes, thanks for everything"], "es": ["sí, dale", "bueno, sí"]}
NO = {"en": ["not yet, thanks", "yes but first add the total", "ok, not yet"],
      "es": ["todavía no, gracias", "sí, pero antes agrega el total", "no, ok"]}


def goodbye_only_on_goodbye(s: Student) -> None:
    before = s.notes()
    said = {text: s.say(text, "w1") for text in WORK[s.lang]}
    check(not any(said.values()), "work messages never start a goodbye",
          [text for text, reply in said.items() if reply])
    replies = [s.say(text, "w1") for text in UNCLEAR[s.lang]]
    check(all(ASKED[s.lang] in r and "PHASE" not in r for r in replies),
          "an unclear one only asks one short question", replies)
    check(s.notes() == before and not list((s.home / ".claude").glob(".closing-signal-w1*")),
          "and prepares nothing until they answer")

    chat = [("user" if i % 2 else "assistant", f"message {i}") for i in range(12)]
    hello = {"en": "good night", "es": "buenas noches"}[s.lang]
    check(s.say(hello, "w6", []) == "" and s.say(hello, "w7", None, new=True) == "",
          "good night as the first message says hello")
    asked = [*chat, ("assistant", [{"type": "text", "text": f"Done. {ASKED[s.lang]}"}])]
    check(all(s.say(yes, "w2", asked).startswith("SESSION CLOSE") for yes in YES[s.lang]),
          "a yes to that question closes")
    check(not any("SESSION CLOSE detected" in s.say(no, "w8", asked) for no in NO[s.lang]),
          "a no, or a yes with something to do first, does not")
    others = [[("assistant", "Shall I add the totals?")],
              [("assistant", f"{ASKED[s.lang]} Or shall I add the totals first?")],
              [("assistant", "Shall I add the totals?"),
               ("assistant", ASKED[s.lang], {"isSidechain": True})]]
    check(not any(s.say(YES[s.lang][0], "w3", [*chat, *other]) for other in others),
          "a yes to anything else does not")
    gate = s.run([sys.executable, "-c", "import sys; from _lib.closing_claim import is_closing_claim; "
                  "sys.exit(is_closing_claim(sys.argv[1]))", ASKED[s.lang]], PYTHONPATH=str(REPO / "hooks"))
    check(gate.returncode == 0, "and asking it is not mistaken for a goodbye", gate.stderr)
    tools = [("user", [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]),
             ("user", "<command-name>/model</command-name>"), ("user", "<bash-input>ls</bash-input>")] * 10
    short = s.say(s.goodbye, "w4", [("user", "hi"), *tools, ("assistant", "Done.")])
    check("short chat" in short, "what nobody typed does not count as their messages", short[:300])

    full = s.say(s.goodbye, "w5", chat).lower()
    check("phase 1" in full and not any(w in full for w in ("public repo", "broadcast", "launchd")),
          "the goodbye has no maintainer steps")


STEPS = [their_own_logs_survive, session_notes_are_kept, odd_notes_are_safe,
         update_repairs_labels, one_meta_folder, their_choices_survive_an_update,
         goodbye_only_on_goodbye]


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
