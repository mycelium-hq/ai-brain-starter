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
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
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
        decisions = v.meta / "Decision Log.md"
        decisions.write_text(decisions.read_text(encoding="utf-8") + "\nA line they added below\n",
                             encoding="utf-8")
        for _ in range(5):
            v.run([sys.executable, v.meta / "scripts/aggregate-decisions.py"])
        kept = decisions.read_text(encoding="utf-8")
        check(kept.count("A line they added below") == 1 and kept.count("## Archived decisions") <= 1,
              f"{meta}: a line added below the Decision Log stays, once", kept[-900:])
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


def tool(folder: Path, name: str, body: str) -> None:
    """A stand-in program, for bash and (on Windows) for PowerShell."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(f"#!/bin/sh\n{body}\n".encode())
    (folder / name).chmod(0o755)


def documented_commands_run(s: Student) -> None:
    """Every command the skills name, as written, from where setup puts them."""
    skills = s.home / ".claude/skills"
    kit = skills / "ai-brain-starter"
    for name in subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True,
                               check=True).stdout.decode("utf-8").split("\0"):
        # The kit as a whole, and each skill once more in a folder of its own.
        for to in (kit / name, skills / name[len("skills/"):] if name.startswith("skills/") else None):
            if name and to and (REPO / name).is_file():
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / name, to)
    missing = []
    for source in sorted((kit / "skills").iterdir()):
        if not (source / "SKILL.md").is_file():
            continue
        flat = skills / source.name
        text = (source / "SKILL.md").read_text(encoding="utf-8")
        for base, path in re.findall(r"\{(SKILL_DIR|STARTER)\}\"?(/[\w./-]*\w)", text):
            if not ((kit if base == "STARTER" else flat) / path.lstrip("/")).exists():
                missing.append(f"{source.name}: {{{base}}}{path}")
    check(not missing, "every file a skill names is there on a fresh install", missing)

    # A new computer has no PyYAML.
    bare = s.home / "bare"
    bare.mkdir()
    (bare / "yaml.py").write_text("raise ImportError('no yaml here')\n", encoding="utf-8")
    tool(s.home / "bin", "python3", f'exec "{Path(sys.executable).as_posix()}" "$@"')
    path = os.pathsep.join([str(s.home / "bin"), s.env["PATH"]])

    type_, folder = {"en": ("book", "Books"), "es": ("libro", "Libros")}[s.lang]
    book = s.vault / "\U0001f4dd Notes" / folder / "Cien años.md"
    book.parent.mkdir(parents=True)
    book.write_text(f"---\ntype: {type_}\nauthor: \"Gabriel García Márquez\"\nrating: 5\n"
                    "tags:\n  - novela\n---\n\n# Cien años\n\nUna familia en Macondo.\n", encoding="utf-8")
    hard = {}
    for i, author in enumerate((">-\n  Flann O'Brien", "Flann\n  O'Brien", "[sin cerrar", '"Garc\\xEDa"')):
        note_ = book.with_name(f"Otro {i}.md")
        hard[note_] = f"---\ntype: {type_}\nauthor: {author}\n---\n\nUna nota.\n"
        note_.write_text(hard[note_], encoding="utf-8")
    person = s.vault / "Ana.md"
    person.write_text(f"---\ntype: {'person' if s.lang == 'en' else 'persona'}\ncompany: # where they work\n---\n\n"
                      "Una amiga.\n", encoding="utf-8")
    podcast = s.vault / "Podcast.md"
    podcast.write_text("---\ntype: podcast_episode\n---\n\nuno dos tres\n", encoding="utf-8")
    own = s.vault / "scripts/extractors/podcast_episode.py"
    own.parent.mkdir(parents=True)
    own.write_text("from _base import count_words, ExtractionResult\nF = ('word_count',)\n"
                   "def extract(filepath, body, fm, context):\n"
                   "    return ExtractionResult({'word_count': count_words(body)}, F, auto_fields=F)\n",
                   encoding="utf-8")
    entry = s.vault / "\U0001f4d3 Journals/2026/12/2026-12-20.md"
    entry.parent.mkdir(parents=True)
    entry.write_text("---\ncreationDate: 2026-12-20\ntype: journal\nfloor: Hope\nbody_check: {slept: y, ate: n}\n"
                     "gratitude: # three things\n---\n\nHoy, con [[Ana]].\n", encoding="utf-8")

    (s.meta / "Agent Memory").mkdir()  # phase 5 makes it

    ran = []
    for doc in [kit / f"skills/{n}/SKILL.md" for n in
                ("second-brain-mapping", "sunday-review", "evolve", "insights", "daily-journal")] + [
                kit / "phases/phase-18-insights.md", kit / "phases/phase-19-23-finish.md"]:
        text = re.sub(r"\\\n\s*", "", doc.read_text(encoding="utf-8"))
        for command in re.findall(r'^\s*((?:VAULT_ROOT="[^"]*" VAULT_ROOT_FORCE=1 )?python3 ["~].*\.py.*)$', text, re.M):
            if any(w in command for w in ("graphify", "--scope-files", "security-cadence", "PACK.yaml")):
                continue  # need a graph, a list, or a tool students don't have
            if doc.parent.name == "sunday-review" and "[VAULT_PATH]/⚙️ Meta/scripts/" in command:
                continue  # "if the script exists in this vault"
            command = (command.replace("{STARTER}", kit.as_posix()).replace("{SKILL_DIR}", (skills / doc.parent.name).as_posix())
                       .replace("[VAULT_PATH]", s.vault.as_posix()).replace("$FLAGS", "")
                       .replace("[JOURNAL_FOLDER]", "\U0001f4d3 Journals"))
            done = s.run([BASH, "-c", command], PATH=path, PYTHONPATH=str(bare))
            ran.append(command)
            if done.returncode not in (0, 1) or "Traceback" in done.stderr or "No such file" in done.stderr:
                check(False, f"{doc.parent.name}: {command}", done.stdout[-300:] + done.stderr[-600:])
    check(len(ran) >= 10, f"{len(ran)} documented commands run as written", ran)
    check("book_" in book.read_text(encoding="utf-8"), "a book note gets its details without PyYAML", book.read_text(encoding="utf-8"))
    touched = [p.read_text(encoding="utf-8") for p, was in hard.items() if p.read_text(encoding="utf-8") != was]
    check(not touched, "one it can't read is left as it was", touched)
    ana = person.read_text(encoding="utf-8")
    check("person_journal_mention_count: 1" in ana and "where they work\"" not in ana,
          "a person's note counts their mentions in the journal, and a comment is not a value", ana)
    check("word_count" in podcast.read_text(encoding="utf-8"), "their own kind of note works from their vault")
    check((s.meta / "Second-Brain Insights.md").is_file(), "the insights note is written in the vault")
    index = json.loads((s.meta / "journal-index.json").read_text(encoding="utf-8"))
    check(index["total"] == 1, "the journal index finds entries in month folders", index)


def reports_run_on_their_clock(s: Student) -> None:
    """The weekly report nobody is there to start."""
    log, seen, bin_ = s.meta / "scripts/.insights-cron.log", s.home / "asked.txt", s.home / "bin"
    windows = os.name == "nt"
    clean = os.pathsep.join(d for d in s.env["PATH"].split(os.pathsep)
                            if not shutil.which("claude", path=d))

    def report(*args: str, path: str):
        if windows:
            return s.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                          s.meta / "scripts/run-insights.ps1", *args], PATH=path,
                         APPDATA=str(s.home), LOCALAPPDATA=str(s.home))
        return s.run([BASH, s.meta / "scripts/run-insights.sh", *args], PATH=path)

    weekly = ("-Period", "weekly") if windows else ("weekly",)
    if windows or not shutil.which("claude", path="/opt/homebrew/bin:/usr/local/bin"):
        gone = report(*weekly, path=clean)
        check(gone.returncode == 1 and "FAILED" in log.read_text(encoding="utf-8-sig"),
              "without Claude the log says it failed", gone.stdout + gone.stderr)
        log.unlink()
    if windows:
        bin_.mkdir(exist_ok=True)
        (bin_ / "claude.cmd").write_text(f'@echo %* > "{seen}"\n@echo report done\n', encoding="utf-8")
    else:
        tool(bin_, "claude", f'echo "$@" > "{seen}"; echo report done')
        tool(bin_, "crontab", f'f="{s.home}/cron"; if [ "$1" = -l ]; then cat "$f"; else cat > "$f.new"; mv "$f.new" "$f"; fi')
        (s.home / "cron").write_text("5 5 * * * /their/own/job\n0 9 * * 1 /bin/bash \"/other/run-insights.sh\" weekly\n"
                                     f"0 14 * * 1 /bin/bash \"{s.meta}/scripts/run-insights.sh\" weekly\n",
                                     encoding="utf-8")
    path = os.pathsep.join([str(bin_), clean])
    done = report(*weekly, path=path)
    said = log.read_text(encoding="utf-8-sig") if log.is_file() else ""
    check(done.returncode == 0 and "Finished weekly report" in said and "report done" in said
          and "/insights" in seen.read_text(encoding="utf-8"), "the weekly report runs and says so",
          said + done.stdout + done.stderr)
    asked = seen.read_text(encoding="utf-8")
    check(0 < asked.find("write only two notes") < asked.find("insights/SKILL.md"),
          "nobody is there, so the report is told first to change no other note", asked)
    if windows and os.environ.get("CI"):  # it would change a real computer's schedule
        saved = report("-Install", "-At", "07:30", path=path)
        due = s.run(["powershell", "-NoProfile", "-Command",
                     "Get-ScheduledTask 'AI Brain *' | Get-ScheduledTaskInfo | ForEach-Object "
                     "{ $_.TaskName + ' ' + $_.NextRunTime.ToString('dddd dd HH:mm', [cultureinfo]::InvariantCulture) }"]).stdout
        check("Weekly Insights Monday" in due and "Monthly Insights" in due and " 02 07:30" in due
              and due.count("07:30") == 2, "both reports are scheduled at their hour", saved.stdout + saved.stderr + due)
    elif not windows:
        report("install", "7", path=path)
        saved = report("install", "8", path=path)
        cron = (s.home / "cron").read_text(encoding="utf-8").splitlines()
        check(len(cron) == 4 and cron[0] == "5 5 * * * /their/own/job" and "/other/" in cron[1]
              and cron[2].startswith("0 8 * * 1 ") and cron[3].startswith("0 8 2 * * "),
              "both reports are scheduled at their hour, and their other jobs stay", [cron, saved.stderr])


def first_weeks_check_in_once(s: Student) -> None:
    source, kit = s.home / "kit", s.home / ".claude/skills/ai-brain-starter"
    state = s.home / ".claude/.ai-brain-checkin-state.json"

    def installed(days: int) -> list[bool]:
        if kit.exists():  # Windows cannot delete git's read-only files
            kit.rename(s.home / f"kit-before-{days}")
        state.unlink(missing_ok=True)
        when = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S+0000")
        s.run(["git", "clone", "-q", source, kit], GIT_COMMITTER_DATE=when,
              GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        return ["CHECK-IN" in s.hook("first-week-checkin.py", {}).stdout for _ in range(3)]

    (source / ".git/shallow").unlink(missing_ok=True)
    seen = {days: installed(days) for days in (1, 8, 15, 60)}
    check(seen == {1: [False] * 3, 8: [True, False, False], 15: [True, False, False], 60: [False] * 3},
          "the first weeks' question comes once, by the day they installed", seen)


def private_until_they_say_yes(s: Student) -> None:
    config = s.meta / "journal-config.md"
    config.unlink(missing_ok=True)
    chat = s.vault / "\U0001f916 AI Chats/Slack/work/ana.md"
    chat.parent.mkdir(parents=True)
    chat.write_text("PRIVATE-CHAT\n", encoding="utf-8")
    (s.meta / "Email Needs You.md").write_text("PRIVATE-MAIL\n", encoding="utf-8")
    private = {"whatsapp_24h", "imessage_24h", "email", "slack", "calendar", "body_health"}

    def first_look() -> tuple[str, set]:
        out = s.run([sys.executable, s.meta / "scripts/journal-preflight.py"]).stdout
        marker = max((s.meta / ".journal-context").glob("*.json"))
        return out, set(json.loads(marker.read_text(encoding="utf-8"))["config_enabled"])

    out, on = first_look()
    check(not on & private and "PRIVATE" not in out and "MCP PULLS" not in out,
          "before they choose, the journal reads no messages, mail, calendar or health", [on, out[:600]])
    shutil.copyfile(REPO / "templates/journal-config.md", config)
    out, on = first_look()
    check(not on & private and "session_captures" in on and "PRIVATE" not in out,
          "the settings note as it comes keeps them off", [on, out[:600]])
    config.write_text(config.read_text(encoding="utf-8").replace("  slack: off", "  slack: on"), encoding="utf-8")
    out, on = first_look()
    check(on & private == {"slack"} and "PRIVATE-CHAT" in out and "PRIVATE-MAIL" not in out,
          "a yes to one source turns on that one", [on, out[:600]])
    # The rest of that note is examples, one of them with everything on.
    chosen = config.read_text(encoding="utf-8")
    (s.meta / "scripts/journal-messages-fetch.py").write_text(
        "print('# Messages\\n## WhatsApp\\n### Mom\\n## pasted\\nFROM-WHATSAPP\\n## iMessage\\n### Dad\\nFROM-IMESSAGE')\n",
        encoding="utf-8")
    config.write_text(chosen.replace("  imessage_24h: off", "  imessage_24h: on\n  live_refresh: off", 1), encoding="utf-8")
    out, on = first_look()
    check("FROM-IMESSAGE" in out and "FROM-WHATSAPP" not in out,
          "a yes to iMessage shows no WhatsApp", [on, out[:600]])
    (s.meta / "scripts/journal-messages-fetch.py").write_text(
        "print('# Messages\\n## WhatsApp\\n### Mom\\nFROM-WHATSAPP\\n## iMessage\\n### Dad\\nhi\\n## pasted\\nFROM-IMESSAGE')\n"
        "raise SystemExit('READER-BROKE')\n", encoding="utf-8")
    config.write_text(chosen.replace("  whatsapp_24h: off", "  whatsapp_24h: on\n  live_refresh: off", 1), encoding="utf-8")
    out, on = first_look()
    check("FROM-WHATSAPP" in out and "READER-BROKE" in out and "FROM-IMESSAGE" not in out,
          "a reader that fails says why, without the other app's messages", [on, out[:900]])
    for line, still in (("data_sources: # mine", {"slack"}), ("Data_sources:", set()), ("sources:", set())):
        config.write_text(chosen.replace("data_sources:", line, 1), encoding="utf-8")
        out, on = first_look()
        check(on & private == still, f"an example in the note is never taken for their choice ({line})", on)
    config.write_text(chosen.replace("  slack: on", "  slack: on | off", 1), encoding="utf-8")
    check(not first_look()[1] & private, "a half-written choice is not a yes")

    look = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('c', sys.argv[1]); "
            "c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c); print(c._health_in_journal(sys.argv[2]))")
    for choice in ("off", "on"):
        config.write_text(chosen.replace("  body_health: off", f"  body_health: {choice}", 1), encoding="utf-8")
        said = s.run([sys.executable, "-c", look, REPO / "hooks/coach-auto-prescribe-on-journal.py", s.vault])
        check(said.stdout.strip() == str(choice == "on"),
              f"with health {choice}, the coach {'adds' if choice == 'on' else 'adds no'} health to their journal", said.stderr)


# Word for word what phase 5 used to have Claude write into the vault's settings.
OLD_PROTOCOL = (
    """echo '{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"MANDATORY SESSION """
    """PROTOCOL: Before responding to the user, you MUST first read these files in order: 1) The project CLAUDE.md """
    """at the vault root 2) ⚙️ Meta/Last Session.md 3) ⚙️ Meta/Current Priorities.md — Do NOT greet the user or """
    """respond until all three files have been read. This is non-negotiable."}}'""")
OLD_UPDATER = (
    'cd ~/.claude/skills/ai-brain-starter 2>/dev/null && git fetch origin main --quiet 2>/dev/null && if [ "$(git '
    'rev-parse HEAD 2>/dev/null)" != "$(git rev-parse origin/main 2>/dev/null)" ]; then echo \'{"hookSpecificOutput":'
    '{"hookEventName":"UserPromptSubmit","additionalContext":"AI Brain Starter skill has an update available. Tell the '
    'user: There is a newer version of the AI Brain Starter skill. Want me to update? If yes, run git pull in '
    '~/.claude/skills/ai-brain-starter and read CHANGELOG.md to tell them what is new."}}\'; else echo '
    '\'{"continue":true,"suppressOutput":true}\'; fi')


def updates_reach_their_vault(s: Student) -> None:
    """Setup before this kit named the vault only in the vault's own settings, so an
    update never found it: old scripts stayed, and so did the old hooks."""
    (s.home / ".claude/.ai-brain-starter-vault").unlink(missing_ok=True)
    (s.home / ".claude.json").write_text(json.dumps({"projects": {str(s.vault): {}}}), encoding="utf-8")
    scripts = s.meta / "scripts"
    save, look = (f"bash '{(scripts / name).as_posix()}'" for name in ("session-end-hook.sh", "write-hook.sh"))
    own = OLD_PROTOCOL.replace("in order:", "in order: 0) Mi agenda")
    copies = OLD_UPDATER.replace("; then echo", "; then cp -R ~/notes ~/copia; echo")
    def hook(*commands: str) -> list:
        return [{"hooks": [{"type": "command", "command": c} for c in commands]}]
    settings = s.vault / ".claude/settings.local.json"
    settings.parent.mkdir(exist_ok=True)
    before = {"permissions": {"allow": ["Read"]}, "hooks": {
        "UserPromptSubmit": hook(OLD_PROTOCOL) + hook(OLD_UPDATER, "echo mine")
        + hook("python3 ~/.claude/hooks/vault-context.py") + hook(own, copies),
        "SessionStart": [{"hooks": None}, 7], "Stop": hook(save), "PostToolUse": hook(look)}}
    settings.write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding="utf-8")
    old_one = b"# an old one\n"
    (scripts / "session-end-hook.sh").write_bytes(old_one)

    skills = s.home / ".claude/skills"
    kit = skills / "ai-brain-starter"
    (kit / "scripts").mkdir(parents=True, exist_ok=True)
    # An update replaces a hook script only when the kit once shipped it: ship it.
    (kit / "scripts/session-end-hook.sh").write_bytes(old_one)
    for git in (["init", "-q"], ["add", "-f", "scripts/session-end-hook.sh"],
                ["commit", "-qm", "earlier release"]):
        subprocess.run(["git", "-C", str(kit), "-c", "user.email=t@example.invalid",
                        "-c", "user.name=t", "-c", "commit.gpgsign=false",
                        "-c", "core.hooksPath=none", *git], capture_output=True, check=True)
    for name in ("sync-skills.py", "sync-vault-scripts.sh", "sync-vault-scripts.ps1", "heal-journal-guard.py",
                 "_meta_resolver.py", "session-end-hook.sh"):
        shutil.copyfile(REPO / "scripts" / name, kit / "scripts" / name)
    updated = s.run([sys.executable, kit / "scripts/sync-skills.py"], ABS_SYNC_STARTER_DIR=str(kit),
                    ABS_SYNC_INSTALL_DIR=str(skills), ABS_SKILL_DIR=str(kit), AI_BRAIN_PYTHON=sys.executable,
                    PATHEXT="")  # what a Windows update leaves out
    check("an old one" not in (scripts / "session-end-hook.sh").read_text(encoding="utf-8"),
          "an update refreshes the scripts in their vault", updated.stdout + updated.stderr)

    done = s.run([sys.executable, REPO / "scripts/install-hooks-user-level.py",
                  "--hooks-source", REPO / "hooks.json"])
    after = json.loads(settings.read_text(encoding="utf-8"))
    left = [h["command"] for g in after["hooks"]["UserPromptSubmit"] for h in g["hooks"]]
    check(left == ["echo mine", own, copies], "an update removes the old hooks and keeps theirs",
          [left, done.stdout[-300:], done.stderr[-300:]])
    check(all(after["hooks"][e] == before["hooks"][e] for e in ("SessionStart", "Stop", "PostToolUse"))
          and after["permissions"] == before["permissions"], "and keeps the rest of their settings", after)
    check(len(list(settings.parent.glob("settings.local.json.*"))) == 1, "with a copy of what was there",
          list(settings.parent.iterdir()))

    # Two vaults and nothing that says which: leave both alone.
    other = s.home / "Documents/Otra"
    (other / META / "scripts").mkdir(parents=True)
    (other / "CLAUDE.md").write_text("# Notes\n", encoding="utf-8")
    settings.write_text("{}", encoding="utf-8")
    unclear = s.run([sys.executable, REPO / "scripts/heal-journal-guard.py", "--find-vault"]).stdout.strip()
    check(unclear == "", "with two vaults an update does not guess", unclear)
    # Theirs is on the Desktop and lost its scripts; the other one is some code project.
    desktop = s.home / "Desktop/Cerebro"
    empty = desktop / META / "scripts"
    empty.mkdir(parents=True)
    (s.home / ".claude.json").write_text(json.dumps({"projects": {str(desktop): {}, str(other): {}}}), encoding="utf-8")
    shutil.move(str(s.meta), str(s.home / ".away"))
    find = [sys.executable, REPO / "scripts/heal-journal-guard.py", "--find-vault"]
    unclear = s.run(find).stdout.strip()
    check(unclear == "", "an opened vault with no scripts still counts as a second one", unclear)
    (desktop / ".claude").mkdir()
    (desktop / ".claude/settings.json").write_text(json.dumps(
        {"hooks": {"Stop": hook(f"bash '{(empty / 'session-end-hook.sh').as_posix()}'")}}, ensure_ascii=False), encoding="utf-8")
    theirs = s.run(find).stdout.strip()
    check(bool(theirs) and Path(theirs).resolve() == desktop.resolve(), "and wins when its settings name it", theirs)
    # One vault whose accents the disk and Claude Code's list spell in two ways.
    shutil.rmtree(desktop)
    shutil.rmtree(other)
    accents = s.home / "Documents" / unicodedata.normalize("NFD", "Cerebro Ñandú")
    (accents / META / "scripts").mkdir(parents=True)
    (s.home / ".claude.json").write_text(json.dumps(
        {"projects": {str(s.home / "Documents" / unicodedata.normalize("NFC", accents.name)): {}}}), encoding="utf-8")
    theirs = s.run(find).stdout.strip()
    check(bool(theirs) and Path(theirs).resolve().samefile(accents), "a vault with accents in its name counts once", theirs)
    shutil.rmtree(accents)
    shutil.move(str(s.home / ".away"), str(s.meta))
    s.sync_vault_scripts()
    named = s.run([sys.executable, REPO / "scripts/heal-journal-guard.py", "--find-vault"]).stdout.strip()
    check(bool(named) and Path(named).resolve() == s.vault, "naming it once is enough", named)


def their_folder_names_work(s: Student) -> None:
    """Setup names the folders in their language, and everything finds them there."""
    folder, month = {"en": ("\U0001f4d3 Journals", "December 2026"),
                     "es": ("\U0001f4d3 Diarios", "diciembre de 2026")}[s.lang]
    for made_before in s.vault.glob("*Journals"):
        shutil.rmtree(made_before)
    day = (dt.date.today() - dt.timedelta(days=5)).isoformat()
    entry = s.vault / folder / month / "One day.md"
    entry.parent.mkdir(parents=True)
    entry.write_text(f"---\ntype: journal\ncreationDate: {day}T21:00\nfloor: Peace\nfloor_level: High\n---\nHi\n",
                     encoding="utf-8")
    built = s.run([sys.executable, s.meta / "scripts/build-journal-index.py", "--vault-root", s.vault])
    index = s.meta / "journal-index.json"
    check(index.is_file() and "One day" in index.read_text(encoding="utf-8"),
          f"the weekly review finds their entries in {folder[2:]}", built.stdout + built.stderr)
    out = s.run([sys.executable, s.meta / "scripts/journal-preflight.py"]).stdout
    check(f"context {day}" in out, "the journal knows when they last wrote", out[:500])
    shutil.rmtree(s.meta / ".journal-context", ignore_errors=True)
    saved = s.hook("warn-journal-saved-without-context.py", {
        "tool_name": "Write", "tool_input": {"file_path": entry.as_posix(), "content": entry.read_text(encoding="utf-8")}})
    check("preflight" in (saved.stdout + saved.stderr).lower(),
          "an entry saved without its context is noticed there too", saved.stdout + saved.stderr)
    skip = s.hook("block-skip-prefix-in-vault-write.py", {
        "tool_name": "Write", "tool_input": {"file_path": entry.as_posix(), "content": "Hi\n__SKIP not this\n"}})
    check(skip.returncode == 2, "a line they asked not to save is stopped there too", skip.stdout + skip.stderr)
    school = s.vault / "School/Reading Journal/Spring 2026/week 1.md"
    note = s.hook("warn-journal-saved-without-context.py", {
        "tool_name": "Write", "tool_input": {"file_path": school.as_posix(), "content": "Notes\n"}})
    check("preflight" not in (note.stdout + note.stderr).lower(), "a school note is not taken for a journal entry", note.stdout)

    # Other folders with a journal in their name, and a bare leftover, never win.
    others = [s.vault / n for n in ("Travel Journals", "Bullet Journal", folder[2:], "\u2708\ufe0f" + folder[1:])]
    for other in others:
        other.mkdir()
    built = s.run([sys.executable, s.meta / "scripts/build-journal-index.py", "--vault-root", s.vault])
    check("One day" in index.read_text(encoding="utf-8"), "and next to other folders it is still theirs",
          built.stdout + built.stderr)
    loose = entry.parent.parent / "Loose.md"
    loose.write_text(entry.read_text(encoding="utf-8"), encoding="utf-8")
    tidied = s.run([sys.executable, REPO / "scripts/organize-journals.py", "--vault-root", s.vault])
    made = [d.name for d in entry.parent.parent.iterdir() if d.is_dir() and (d / loose.name).is_file()]
    months = "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre".split()
    check(len(made) == 1 and (made[0].split()[0] in months) == (s.lang == "es"),
          "loose entries go into months in their language", [made, tidied.stdout, tidied.stderr])
    # A script that was copied without its neighbours, or next to an older one.
    for older in (None, "def find_meta_dir(*_):\n    return None\n"):
        alone = s.home / "alone/scripts"
        alone.mkdir(parents=True)
        for name in ("auto-wikilink.py", "extractors", "../hooks/_lib"):
            source = REPO / "scripts" / name
            if source.is_dir():
                (alone / name).mkdir(parents=True)
                for f in source.glob("*.py"):
                    shutil.copyfile(f, alone / name / f.name)
            else:
                shutil.copyfile(source, alone / name)
        if older:
            (alone / "_meta_resolver.py").write_text(older, encoding="utf-8")
        for script, name in ((alone / "auto-wikilink.py", "JOURNAL_DIR"), (alone / "extractors/person.py", "JOURNALS_ROOT")):
            found = s.run([sys.executable, "-c",
                           "import importlib.util, os, sys; sys.path[:0] = [os.path.dirname(sys.argv[1]), sys.argv[3]]; "
                           "spec = importlib.util.spec_from_file_location('c', sys.argv[1]); "
                           "c = importlib.util.module_from_spec(spec); spec.loader.exec_module(c); print(getattr(c, sys.argv[2]))",
                           script, name, alone.parent / "hooks"], VAULT_ROOT=str(s.vault), VAULT_ROOT_FORCE="1")
            check(found.returncode == 0 and (name == "JOURNAL_DIR" or Path(found.stdout.strip()).name == folder),
                  f"{script.name} works {'next to an older' if older else 'without its'} neighbour", found.stdout + found.stderr)
        shutil.rmtree(alone.parent)
    for other in others:
        other.rmdir()


def developer_checks_are_asked_for(s: Student) -> None:
    settings = s.home / ".claude/settings.json"

    def install(*args: str, **env: str) -> str:
        s.run([sys.executable, REPO / "scripts/install-hooks-user-level.py", "--hooks-source",
               REPO / "hooks.json", "--quiet", *args], **env)
        return settings.read_text(encoding="utf-8")

    dev = ("surface-dependabot-backlog", "warn-stale-dev-checkout", "surface-orphan-claude-branches")
    plain = install()
    check(not any(d in plain for d in dev) and "detect-closing-signal" in plain,
          "a student gets no checks meant for people who write code")
    # What a Windows update leaves out must not cost the hooks `-X utf8`.
    check(install(PATHEXT="") == plain, "an update writes the same hook commands as setup",
          re.findall(r'"command": "(.{0,60})', plain)[:1])
    if os.name == "nt":
        print("       hooks start with:", re.findall(r'"command": "(.{0,60})', plain)[0])
    check(all(d in install("--developer") and d in install() for d in dev),
          "whoever asks for them gets them, and keeps them after an update")
    check(install("--no-developer") == plain, "and can turn them off again")
    behind = s.run([sys.executable, REPO / "hooks/surface-deployed-hooks-behind.py"],
                   {"hook_event_name": "SessionStart"}, ABS_SKILL_DIR=str(REPO)).stdout
    check(not any(d in behind for d in dev), "and nobody nags them about what they left out", behind[:400])


STEPS = [their_own_logs_survive, session_notes_are_kept, odd_notes_are_safe,
         update_repairs_labels, one_meta_folder, their_choices_survive_an_update,
         goodbye_only_on_goodbye, documented_commands_run,
         reports_run_on_their_clock, first_weeks_check_in_once,
         private_until_they_say_yes, updates_reach_their_vault,
         their_folder_names_work, developer_checks_are_asked_for]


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
