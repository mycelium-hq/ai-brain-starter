"""journal_words: what the person types while journaling, put in the entry by plain code.

The journal used to have the AI retype each message into the entry at "the next save".
Close the window before that and the last ones were not in it; and retyping can change a
word. Here each message is added as it arrives, before the AI answers.

This code only ever ADDS a message to an entry. It never replaces a section, so it can't
lose what another chat, another computer or the person put there. `leave` takes out the
one message it added last, and a file is deleted only while nothing but this code's own
three lines and quoted words were ever in it.

  keep    a message was typed (UserPromptSubmit), or the AI opened the journal without
          the command (PreToolUse on Skill)
  check   the AI's turn ended (Stop): a message that was there before the turn and isn't now
          goes back in, whatever dropped it.
  accept  the person asked for words to be taken out: they stay out, in every chat
  restore put back what went missing during an answer that never ended
  leave   the last message was not for the journal: take it out, stop keeping
  join    they are journaling after all, from their last message on

Who removed a message can't be told from the file, so this never guesses. Gone when an
answer ends: put back. Gone between two answers: the person did it, it stays out. Gone
after an answer that was interrupted: it could be either, so the person is told, in
whichever chat they journal next.

What it remembers is in ~/.claude/journal-words/, never in the vault:
  <chat>.json     which entry a chat is writing and the messages it held, for some hours
  waiting/*.json  a message on its way in. It is written here first, so a hook that is
                  killed halfway loses nothing: any later message or answer, in any chat,
                  takes it to the entry of the day it was typed. Gone once it is there.
"""
from __future__ import annotations

import contextlib
import datetime
import errno
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

_HERE = Path(__file__).resolve()
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent))
sys.path.insert(0, str(_HERE.parent.parent.parent / "scripts"))
from _lib.safe_read import safe_read_bytes  # noqa: E402
from vault_root import find_meta_vault_root  # noqa: E402
from _meta_resolver import find_journal_dir  # noqa: E402

DAY_BOUNDARY = datetime.timedelta(hours=3, minutes=45)  # a 2 AM entry belongs to the day before
SAME_SITTING = datetime.timedelta(hours=4)  # writing on past the boundary is still that night's entry
FORGET_AFTER = datetime.timedelta(days=14)
ANSWER_TAKES = datetime.timedelta(minutes=30)
FORGET_WORDS_AFTER = datetime.timedelta(hours=12)
HEADING = "### My responses to the panel (verbatim, every message I typed back in this session)"

# `/journal`, `/daily-journal`, with or without this plugin's own prefix. Mycelium
# Studio starts its copy as `/mycelium:daily-journal` and keeps the words itself.
_START = re.compile(r"\A\s*/(?:ai-brain-starter:)?(?:daily-)?journal(?=\s|\Z)")
_BARE = re.compile(r"\A\s*/\S+\s*\Z")
_SKILLS = {"daily-journal", "journal", "ai-brain-starter:daily-journal", "ai-brain-starter:journal"}
# Prompts Claude Code delivers that nobody typed.
_NOT_TYPED = re.compile(
    r"\A\s*(?:<(?:task-notification|agent-message|cross-session-message|teammate-message|side-sessions-event|"
    r"ci-monitor-event|system-reminder|scheduled-task|local-command-|command-)|\[SYSTEM NOTIFICATION)")
_COMMAND = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
_COMMAND_ARGS = re.compile(r"(?s)<command-args>(.*?)</command-args>")
# What an editor puts ahead of the message: the open file, the selected text.
_IDE = re.compile(r"(?s)\A(?:\s*<(ide_\w+)>.*?</\1>)+\n?")
_PASTE_MARK = re.compile(r'(?m)^</?pasted_content id="[^"\n]*">(?:\n|\Z)')
_SKIP = re.compile(r"\A\s*__SKIP(?!\w)")
_VERBATIM = re.compile(
    r"(?i)\A#{2,4} .*\b(verbatim|word for word|palabra por palabra|textual|textuales|literal|literales|palavra por palavra|mot pour mot|wörtlich)\b")
_SECTION_END = re.compile(r"\A(?:#{1,6} |---\s*\Z|\*\*[^*\n]+:\*\*)")
_PANEL = re.compile(r"\A## Panel\b")
_FENCE = re.compile(r"\A {0,3}(```|~~~)")
_LABEL = re.compile(r"\A\*[^*].*\*\s*\Z")
_CREATED = re.compile(r"(?m)^creationDate:[ \t]*[\"']?(\d{4}-\d{2}-\d{2})")
_TYPE = re.compile(r"(?m)^type:[ \t]*[\"']?([\w-]+)")
# Studio keeps an entry written on a phone in step with it, and rewrites it whole.
_RELAYED = "<!-- mycelium-journal "
_CLOCK = re.compile(r"\A\*(\d\d:\d\d)\*\s*\Z")
_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
       "November", "December")
_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
       "noviembre", "diciembre")


_BUSY = "another chat is saving at this moment"


class NotSaved(Exception):
    """The words are not in the entry. `args[0]` says why."""


def now() -> datetime.datetime:
    fixed = os.environ.get("JOURNAL_WORDS_NOW")  # tests
    return datetime.datetime.fromisoformat(fixed) if fixed else datetime.datetime.now().replace(microsecond=0)


def day_of(moment: datetime.datetime) -> str:
    return (moment - DAY_BOUNDARY).date().isoformat()


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


# ── what was typed ───────────────────────────────────────────────────────────

def typed(prompt: str) -> tuple[str, int]:
    """The person's words, exactly, and how many `__SKIP` lines were left out of them."""
    # Half of an emoji can't be written to any file; the rest of the message can.
    prompt = prompt.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    text = _PASTE_MARK.sub("", _IDE.sub("", prompt).replace("\r\n", "\n"))
    lines = text.split("\n")
    kept = [line for line in lines if not _SKIP.match(line)]
    return "\n".join(kept), len(lines) - len(kept)


def starts(prompt: str) -> bool:
    return bool(_START.match(_IDE.sub("", prompt)))


def opens_journal(tool_input: dict) -> bool:
    return str((tool_input or {}).get("skill", "")).lstrip("/") in _SKILLS


def _rows(transcript: str | None) -> list[dict]:
    """The chat's own record. Raises OSError when it can't be read."""
    rows = []
    with open(transcript or "", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and not row.get("isSidechain"):
                rows.append(row)
    return rows


def _prompt_in(row: dict) -> str | None:
    """What was sent in this row: "" when no person typed it, None when it isn't a message."""
    if row.get("type") != "user" or row.get("isMeta") or row.get("isCompactSummary"):
        return None
    content = (row.get("message") or {}).get("content")
    if isinstance(content, list):
        blocks = [b for b in content if isinstance(b, dict)]
        if any(b.get("type") == "tool_result" for b in blocks):
            return None
        content = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text"
                            and not b.get("text", "").lstrip().startswith("<system-reminder>"))
    if not isinstance(content, str) or not content.strip():
        return None
    command = _COMMAND.search(content) if content.lstrip().startswith("<command-") else None
    if command:
        args = _COMMAND_ARGS.search(content)
        words = args.group(1) if args else ""
        return "/" + command.group(1).lstrip("/") + (" " + words if words.strip() else "")
    return "" if _NOT_TYPED.match(content) else content


def last_prompt(transcript: str | None) -> str:
    """The message the AI is answering, "" when nobody typed it or it can't be read."""
    try:
        rows = _rows(transcript)
    except OSError:
        return ""
    return next((said for said in map(_prompt_in, reversed(rows)) if said is not None), "")


# ── what this remembers ──────────────────────────────────────────────────────

def _home() -> Path:
    return Path.home() / ".claude" / "journal-words"


_WORDS = ("held", "newest", "lost")  # the parts of a chat's record that hold what was typed


def _state_path(session: str) -> Path:
    return _home() / (_digest(session)[:32] + ".json")


def _json(path: Path) -> dict | None:
    """None: no such file. {}: it is there and can't be read."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def load(session: str) -> dict | None:
    """This chat, when it is journaling or was. A damaged record is still a chat that was."""
    state = _json(_state_path(session))
    if state is not None and not {"day", "last"} <= state.keys():
        moment = now()
        return {"day": day_of(moment), "last": moment.isoformat()}
    return state


def _save_state(session: str, state: dict) -> None:
    _home().mkdir(parents=True, exist_ok=True)
    os.chmod(_home(), 0o700)
    _write(_state_path(session), json.dumps(state), 0o600)


def _others(day: str) -> list[tuple[Path, dict]]:
    found = [(path, _json(path) or {}) for path in _home().glob("*.json")]
    return [(path, state) for path, state in found if state.get("day") == day]


def prune() -> None:
    """Forget the words a chat was looking after some hours later, and the chat two weeks
    later. Runs at the end of any chat's answer."""
    old, over = ((now() - age).isoformat() for age in (FORGET_AFTER, FORGET_WORDS_AFTER))
    for path in _home().glob("*.json"):
        with contextlib.suppress(OSError):
            state = _json(path) or {}
            last = state.get("last")  # none in a damaged one: the file's own date
            if (last or datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat()) < old:
                path.unlink()
            elif last and last < over and any(state.get(key) for key in _WORDS) and not _cut_off(state):
                state.update(dict.fromkeys(_WORDS))
                _write(path, json.dumps(state), 0o600)


@contextlib.contextmanager
def _turn():
    """One hook at a time: two chats can send at the same moment. Gives whether
    this one may write entries: beside another one, a waiting message could go in twice."""
    lock = _home() / ".lock"
    held = busy = False
    for _ in range(100):
        try:
            _home().mkdir(parents=True, exist_ok=True)
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            held = True
            break
        except FileExistsError:
            busy = lock.parent.is_dir()
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > 20:  # its hook was killed
                    lock.unlink()
            time.sleep(0.05)
        except OSError:
            if os.name != "nt":  # there, a lock being removed this moment says "denied" too
                break  # no folder to lock in: saving the words matters more
            time.sleep(0.05)
    try:
        yield held or not busy
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


# ── the entry ────────────────────────────────────────────────────────────────

def _read(path: Path) -> tuple[str, bool]:
    """The text with plain line ends, and whether the file has Windows ones. A file that is
    only in the cloud, or never answers, is given up on: the save is said to have failed."""
    got = safe_read_bytes(os.path.realpath(path), timeout=3, max_bytes=32_000_000)
    if not got.ok:
        why = {"offline-placeholder": "it is only in the cloud", "timeout": "it did not answer in time"}.get(got.status)
        raise NotSaved(f"{path.name} can't be read now" + (f": {why}" if why else ""))
    text = got.data.decode("utf-8")
    windows = "\r\n" in text and text.count("\n") == text.count("\r\n")
    return (text.replace("\r\n", "\n") if windows else text), windows


def _write(path: Path, text: str, mode: int | None = None) -> None:
    """Whole or not at all: a crash never leaves half a file. A link's target is written."""
    path = Path(os.path.realpath(path))
    if mode is None:
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _write_entry(path: Path, text: str, windows: bool) -> None:
    _write(path, text.replace("\n", "\r\n") if windows else text)
    try:
        there = _read(path)[0]
    except (NotSaved, ValueError):
        return  # it was written whole; a sync app has hold of it this moment
    if there != text and _missing(quotes(text), quotes(there)):
        raise NotSaved("the entry did not hold what was written to it")


def _front(text: str) -> str:
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    end = text.find("\n---", 3)
    return text[3:end] if text.startswith("---") and end != -1 else ""


def _is_entry(path: Path, day: str | None) -> bool:
    """A journal entry this may write, of `day` (None: of any day)."""
    try:
        text = _read(path)[0]
    except (NotSaved, ValueError):
        return False
    front = _front(text)
    created, kind = _CREATED.search(front), _TYPE.search(front)
    return (created is not None and day in (None, created.group(1)) and (kind is None or kind.group(1) == "journal")
            and _RELAYED not in text)


def _day_entries(journals: Path, day: str) -> list[Path]:
    """The day's entries, newest change first. Only files changed since that day began are
    opened, so a journal kept in the cloud is not downloaded to find tonight's."""
    since = datetime.datetime.fromisoformat(day).timestamp() - 86400
    found = []
    for pattern in ("*.md", "*/*.md", "*/*/*.md"):
        for path in journals.glob(pattern):
            try:
                changed = path.stat().st_mtime
            except OSError:
                continue
            if changed >= since and _is_entry(path, day):
                found.append((changed, path))
    return [path for _, path in sorted(found, key=lambda f: f[0], reverse=True)]


def _month_folder(journals: Path, day: str) -> Path:
    year, month = int(day[:4]), int(day[5:7]) - 1
    spanish = f"{_ES[month]} de {year}"
    names = [f"{_EN[month]} {year}", spanish, f"{_ES[month]} {year}"]
    if journals.name.endswith(("Diario", "Diarios")):
        names = [spanish, names[2], names[0]]
    there = {d.name.lower(): d for d in journals.iterdir() if d.is_dir()} if journals.is_dir() else {}
    return next((there[n.lower()] for n in names if n.lower() in there), journals / names[0])


def _recorded_vault() -> Path | None:
    """The vault setup recorded for this computer (heal-journal-guard.py reads the same file)."""
    try:
        named = (Path.home() / ".claude" / ".ai-brain-starter-vault").read_text(encoding="utf-8-sig").strip("\r\n")
    except (OSError, ValueError):
        return None
    return Path(named) if named else None


def _journals(cwd: str | None) -> Path:
    """The journal folder: of the vault this chat is in, else of the person's own vault. One
    is only ever made in the person's own: another vault this chat is in may be a team's."""
    # vault-root-ok: looked at after the vault this chat is in; first only to make a journal, never in a team's vault
    env = os.environ.get("VAULT_ROOT")
    own = Path(env).expanduser() if env else _recorded_vault()
    here = find_meta_vault_root(Path(cwd)) if cwd else None
    for vault in (here, own):
        if vault is not None and vault.is_absolute() and vault.is_dir():
            found = find_journal_dir(vault)
            if found is not None:
                return Path(found)
    home = own or here
    if home is None or not home.is_absolute():
        raise NotSaved("your notes folder was not found from here")
    if not home.is_dir() or not any(d.name.endswith("Meta") for d in home.iterdir() if d.is_dir()):
        raise NotSaved(f"your notes folder can't be reached now: {home}")
    return home / "📓 Journals"


# ── the words' section ───────────────────────────────────────────────────────

def _outside_code(lines: list[str]) -> list[bool]:
    out, fence = [], None
    for line in lines:
        mark = _FENCE.match(line)
        out.append(fence is None and mark is None)
        if mark and fence in (None, mark.group(1)):
            fence = mark.group(1) if fence is None else None
    # A fence nobody closed would hide the rest of the entry: then there is no code.
    return out if fence is None else [True] * len(lines)


def _span(lines: list[str]) -> tuple[int, int] | None:
    """The words' section: its heading's line, and the line after its last."""
    plain = _outside_code(lines)
    start = next((i for i, line in enumerate(lines) if plain[i] and _VERBATIM.match(line)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if plain[i] and _SECTION_END.match(lines[i])), len(lines))
    return start, end


def _blocks(lines: list[str]) -> list[tuple[int, int, str, str]]:
    """Each quoted message in the section: its first line, the line after it, the time above it, its words."""
    span = _span(lines)
    found, start, clock = [], None, ""
    for i in range(span[0], span[1] + 1) if span else ():
        quoted = i < span[1] and lines[i].startswith(">")
        if quoted and start is None:
            start = i
        elif not quoted and start is not None:
            words = "\n".join(line[2:] if line.startswith("> ") else line[1:] for line in lines[start:i])
            found.append((start, i, clock, words))
            start, clock = None, ""
        elif not quoted and i < span[1] and _CLOCK.match(lines[i]):
            clock = _CLOCK.match(lines[i]).group(1)
    return found


def quotes(text: str) -> list[list[str]]:
    """[time, words] of every message in the section."""
    return [[clock, words] for _, _, clock, words in _blocks(text.split("\n"))]


def _same(words: str) -> str:
    """How two copies of a message are compared: an editor may trim the end of a line."""
    return "\n".join(line.rstrip() for line in words.split("\n")).strip("\n")


def _added(text: str, words: str, at: str) -> str:
    """`text` with the message after the last one in its section. Nothing else changes."""
    lines = text.split("\n")
    if _span(lines) is None:
        plain = _outside_code(lines)
        panel = next((i for i, line in enumerate(lines) if plain[i] and _PANEL.match(line)), None)
        if panel is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ["", HEADING, "", ""] if lines else [HEADING, "", ""]
        else:
            rule = next((i for i in range(panel - 1, -1, -1) if lines[i].strip()), panel)
            here = rule if lines[rule].strip() == "---" else panel
            lines[here:here] = ([""] if here and lines[here - 1].strip() else []) + [HEADING, ""]
    span = _span(lines) or (len(lines), len(lines))
    blocks = _blocks(lines)
    if blocks:
        here = blocks[-1][1]
    else:  # after the heading and anything written under it
        here = span[1]
        while here > span[0] + 1 and not lines[here - 1].strip():
            here -= 1
    block = ["", f"*{at}*", *("> " + line for line in words.split("\n"))]
    if here >= len(lines) or lines[here].strip():
        block.append("")
    return "\n".join(lines[:here] + block + lines[here:])


def _without(text: str, words: str) -> str | None:
    """`text` without the last message that says exactly `words`, and its time. None: no such message."""
    lines = text.split("\n")
    block = next((b for b in reversed(_blocks(lines)) if _same(b[3]) == _same(words)), None)
    if block is None:
        return None
    start, end = block[0], block[1]
    label = next((i for i in range(start - 1, -1, -1) if lines[i].strip()), None)
    if label is not None and _LABEL.match(lines[label]):
        start = label
    if end < len(lines) and not lines[end].strip():
        end += 1
    return "\n".join(lines[:start] + lines[end:])


def _missing(wanted: list, there: list) -> list:
    """The [time, words] of `wanted` that `there` doesn't hold, each as often as it is short."""
    left, out = [_same(words) for _, words in there], []
    for clock, words in wanted:
        if _same(words) in left:
            left.remove(_same(words))
        else:
            out.append([clock, words])
    return out


# ── saving ───────────────────────────────────────────────────────────────────

def _fresh(day: str, at: str) -> str:
    # Past midnight an entry still carries its own day, which is how it is found again.
    clock = at if at >= "03:45" else "23:59"
    return f"---\ntype: journal\ncreationDate: {day}T{clock}\nentry_status: captured\n---\n"


def _find(day: str, journals: Path, known: str | None, held: list) -> Path | None:
    """The entry in use: where it was, else the day's file that holds its words (it was
    renamed), else the day's newest."""
    if known and Path(known).is_file():
        _read(Path(known))  # in the cloud only, say: then it is told, not started again in a second file
        if _is_entry(Path(known), None):
            return Path(known)
    found = _day_entries(journals, day)
    if held and len(found) > 1:
        found.sort(key=lambda path: len(_missing(held, quotes(_read(path)[0]))))
    return next(iter(found), None)


def _put(day: str, at: str, words: list, journals: Path, known: str | None = None, held: list = ()) -> tuple[Path, bool]:
    """The [time, words] into the day's entry, after what it holds. The entry, and whether it is new."""
    path = _find(day, journals, known, list(held))
    made = path is None
    if path is None:
        folder = _month_folder(journals, day)
        folder.mkdir(parents=True, exist_ok=True)
        names = [f"{day}.md"] + [f"{day} {n}.md" for n in range(2, 100)]
        path = next(folder / name for name in names if not (folder / name).exists())
        text, windows = _fresh(day, at), False
    else:
        text, windows = _read(path)
    for clock, said in words:
        text = _added(text, said, clock or at)
    _write_entry(path, text, windows)
    return path, made


def _wait(note: dict) -> Path:
    folder = _home() / "waiting"
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    path = folder / f"{time.time_ns()}.json"
    _write(path, json.dumps(note), 0o600)
    return path


def _waiting() -> list[tuple[Path, dict]]:
    return [(path, note) for path, note in ((p, _json(p)) for p in sorted((_home() / "waiting").glob("*.json")))
            if note and {"day", "at", "words"} <= note.keys()]


def _deliver(waits: Path | None, note: dict, held: list = ()) -> tuple[Path, bool]:
    """A message on its way, into its day's entry. Every chat of that day looks after it from
    then on, the one it was typed in too. The entry, and whether it is new."""
    if waits is not None and not os.access(waits.parent, os.W_OK):  # it could not be crossed off after
        raise NotSaved(f"the folder with the copies can't be changed: {waits.parent}")
    came, journals = [[note["at"], words] for words in note["words"]], _journals(note.get("cwd"))
    path = _find(note["day"], journals, note.get("entry"), list(held))
    there = quotes(_read(path)[0]) if path else []
    # Killed between writing the entry and crossing this off: it is in already.
    if path and note.get("over") is not None and not _missing(note["over"] + came, there):
        made = False
    else:
        if waits is not None:
            _write(waits, json.dumps({**note, "over": [one for one in there if _same(one[1]) in
                                                       {_same(words) for words in note["words"]}]}), 0o600)
        path, made = _put(note["day"], note["at"], came, journals, str(path) if path else None)
    if waits is not None:
        waits.unlink()
    _tell_others(note["day"], path, came, chat=note.get("chat"))
    return path, made


def _save_waiting() -> str | None:
    """Every message still waiting, into the entry of the day it was typed. Why not, if not.
    One that can't go in never holds up the others."""
    error = None
    for path, note in _waiting():
        try:
            _deliver(path, note)
        except (OSError, ValueError, NotSaved) as why:
            error = error or _why(why)
    return error


# ── the entry before and after an answer ─────────────────────────────────────

def _look(state: dict) -> None:
    """Remember what the entry holds now. When it can't be read now, what it held stays."""
    with contextlib.suppress(OSError, ValueError, NotSaved):
        state["held"] = quotes(_read(Path(state["entry"]))[0]) if state.get("entry") else []


def _ours(state: dict) -> bool:
    """Whether the entry is still just as this code left it: nobody else wrote in it. Asked before
    a message goes in, or what the AI wrote meanwhile would count as ours, and could be deleted."""
    with contextlib.suppress(OSError, ValueError, NotSaved):
        return bool(state.get("made")) and _digest(_read(Path(state["entry"]))[0]) == state["made"]
    return False


def _in_use(entry: Path, other: dict) -> bool:
    """Whether a chat writes in `entry`, or in one that is gone (renamed, or taken out): a day can
    have two entries, and each chat looks after its own."""
    own = other.get("entry")
    if not own:
        return False  # it looks once it has one
    try:
        return os.path.samefile(own, entry)
    except OSError:
        return not os.path.exists(own)


def _tell_others(day: str, entry: Path, came: list = (), went: str | None = None, chat: str | None = None) -> None:
    """The chats that look after `entry`: a message came into it, or was taken out. `chat` typed
    it, and may not know its entry yet. The chat that is saving now writes its own record after."""
    for path, other in _others(day):
        if path.name == chat and not other.get("entry"):
            other["entry"] = str(entry)
        if other.get("held") is not None and _in_use(entry, other):
            other["held"] += came
            if went is not None:
                other["held"] = _missing(other["held"], [["", went]])
            with contextlib.suppress(OSError):
                _write(path, json.dumps(other), 0o600)


def _gone(state: dict) -> list:
    """What the entry held at the last look and doesn't now."""
    held = state.get("held") or []
    if not held:
        return []
    path = _find(state["day"], _journals_of(state), state["entry"], held)
    return _missing(held, quotes(_read(path)[0]) if path else [])


def _cut_off(state: dict) -> list:
    """What went missing during an answer that never ended."""
    if not state.get("turn") or not state.get("entry"):
        return []
    try:
        return _gone(state)
    except (OSError, ValueError, NotSaved):
        return []


def _find_lost(session: str, state: dict, alone: bool) -> list[str]:
    """Collect what went missing in cut-off answers, this chat's and those of chats that have
    been quiet for a while (one that is not may be in the middle of its answer), looked at only
    when nobody else is saving. When there is news, every message `restore` would put back."""
    quiet, found = (now() - ANSWER_TAKES).isoformat(), False
    others = [(path, _json(path) or {}) for path in _home().glob("*.json") if alone and path != _state_path(session)]
    for path, chat in [(None, state), *((path, other) for path, other in others if other.get("last", "~") < quiet)]:
        gone = _cut_off(chat)
        if gone:
            state["lost"] = [*(state.get("lost") or []), {"day": chat["day"], "entry": chat["entry"], "words": gone}]
            found = True
            if path is not None:
                with contextlib.suppress(OSError):
                    _write(path, json.dumps({**chat, "turn": False, "held": None}), 0o600)
    return [words for lost in state["lost"] for _, words in lost["words"]] if found else []


def _journals_of(state: dict) -> Path:
    known = Path(state["entry"])
    journals = next((p for p in known.parents if p.name.endswith(_journal_names())), known.parent.parent)
    if not journals.is_dir():  # moved, or on a disk that is away: never started again at its old place
        raise NotSaved(f"your journal is not where it was: {journals}")
    return journals


def _mend(state: dict) -> None:
    """The answer ended: every message the entry held before it is there again."""
    if not state.get("entry"):
        return
    known, held, at = Path(state["entry"]), state.get("held") or [], now().strftime("%H:%M")
    journals = _journals_of(state)
    other = next((p for p in _day_entries(journals, state["day"]) if p != known), None)
    if other and state.get("made") and known.is_file() and _digest(_read(known)[0]) == state["made"]:
        # The AI wrote its own file beside the one started here: the words are added there.
        _put(state["day"], at, _missing(quotes(_read(known)[0]), quotes(_read(other)[0])), journals, str(other))
        known.unlink()
        state["entry"], state["made"] = str(other), None
        return
    path = _find(state["day"], journals, state["entry"], held)
    gone = _missing(held, quotes(_read(path)[0]) if path else [])
    if gone:
        path, _ = _put(state["day"], at, gone, journals, str(path) if path else None)
    state["entry"] = str(path) if path else None
    if path is None or state.get("made") != _digest(_read(path)[0]):
        state["made"] = None


def _journal_names() -> tuple[str, ...]:
    from _meta_resolver import JOURNAL_DIR_NAMES
    return tuple(JOURNAL_DIR_NAMES)


def _why(error: Exception) -> str:
    """For the person, so in plain words."""
    if isinstance(error, NotSaved):
        return str(error)
    code, where = getattr(error, "errno", None), getattr(error, "filename", None)
    folder = f": {Path(where).parent}" if where else ""
    if code in (errno.EACCES, errno.EPERM, errno.EROFS):
        return f"this folder can't be written to{folder}"
    return "the disk is full" if code == errno.ENOSPC else f"{getattr(error, 'strerror', None) or error}{folder}"


# ── what the hooks and the AI call ───────────────────────────────────────────

def keep(session: str, prompt: str, cwd: str | None, transcript: str | None = None, opening: bool = False) -> dict | None:
    """Put `prompt` in the entry. None: nobody is journaling here, or nobody typed this."""
    begin = opening or starts(prompt)
    if not begin and not _state_path(session).exists():
        return None
    with _turn() as alone:
        state = load(session)
        if not begin and (state is None or state.get("left")):
            return None
        result: dict = {"path": None, "error": None, "copy": None, "skipped": 0, "first": False, "paused": False,
                        "unread": False, "forgets": None, "lost": []}
        moment = now()
        fresh = state is None or bool(state.get("left"))
        state = {"day": day_of(moment), "lost": (state or {}).get("lost")} if fresh else state
        state["cwd"], state["transcript"] = cwd, transcript or state.get("transcript")
        result["lost"] = _find_lost(session, state, alone)
        nobody = not begin and (not prompt.strip() or bool(_NOT_TYPED.match(_IDE.sub("", prompt))))
        if not nobody and not fresh and day_of(moment) != state["day"] and (
                moment - datetime.datetime.fromisoformat(state["last"]) > SAME_SITTING):
            carried = {key: state.get(key) for key in ("cwd", "transcript", "lost")}
            if not begin:  # another day, in a chat left open: it may be about anything
                _save_state(session, {**carried, "day": state["day"], "last": moment.isoformat(), "left": True})
                return {**result, "paused": True}
            state, fresh = {**carried, "day": day_of(moment)}, True
        words, result["skipped"] = ("", 0) if nobody else typed(prompt)
        at = moment.strftime("%H:%M")
        said = [*(state.get("before") or []), words]
        if not nobody:
            state["newest"] = ""
        # `/journal` alone says nothing yet: it goes in with the first real words, so opening
        # the journal and closing it again leaves no entry behind.
        if words.strip() and _BARE.match(words) and not state.get("entry"):
            state["before"] = said
        elif words.strip():
            result["first"] = not state.get("entry")
            note = {"day": state["day"], "at": at, "words": said, "cwd": cwd, "entry": state.get("entry"),
                    "chat": _state_path(session).name}
            waits = None
            with contextlib.suppress(OSError):
                waits = _wait(note)
            ours = _ours(state)
            for path, older in _waiting() if alone else ():  # in the order they were typed
                if path != waits:
                    with contextlib.suppress(OSError, ValueError, NotSaved):
                        _deliver(path, older)
            try:
                if not alone:
                    raise NotSaved(_BUSY)
                path, made = _deliver(waits, note, state.get("held") or [])
                came = [[at, one] for one in said]
                text = None
                with contextlib.suppress(OSError, ValueError, NotSaved):
                    text = _read(path)[0]
                untouched = text is not None and (made or ours)
                state.update(entry=str(path), made=_digest(text) if untouched else None, held=(state.get("held") or []) + came)
                result["path"] = str(path)
            except (OSError, ValueError, NotSaved) as why:
                result["error"], result["copy"] = _why(why), str(waits) if waits else None
            state["before"], state["newest"] = None, words
        elif opening and not prompt.strip():
            result["unread"] = True
        _look(state)
        state["last"], state["turn"] = moment.isoformat(), True
        try:
            _save_state(session, state)
        except OSError as why:
            result["forgets"] = _why(why)
        return None if nobody and not result["lost"] else result


def check(session: str) -> str | None:
    """After the AI's turn. Why something of theirs is not in the journal, when it isn't."""
    if not _home().is_dir():
        return None
    with _turn() as alone:
        if not alone:
            return None  # what waits, waits for the next answer
        prune()
        error = _save_waiting()
        state = load(session)
        if state is None or state.get("left"):
            return None  # it was said in the chat it happened in
        try:
            _mend(state)
        except (OSError, ValueError, NotSaved) as why:
            error = error or _why(why)
        else:
            _look(state)
            state["turn"] = False
        with contextlib.suppress(OSError):  # said when the message was typed
            _save_state(session, state)
        return error


def _only(alone: bool) -> None:
    if not alone:
        raise NotSaved(_BUSY + "; run this again")


def accept(session: str) -> str:
    with _turn() as alone:
        _only(alone)
        state = load(session)
        if state is None or not state.get("entry"):
            return "This chat has no entry."
        for path, other in _others(state["day"]):
            if other.get("entry"):
                _look(other)
                other["lost"] = None
                _write(path, json.dumps(other), 0o600)
        return "The entry stays as it is now."


def restore(session: str) -> str:
    with _turn() as alone:
        _only(alone)
        state = load(session)
        if state is None or not state.get("lost"):
            raise NotSaved("nothing is remembered to put back; their words are still in the chat they typed them in")
        done = []
        while state["lost"]:
            lost = state["lost"][0]
            journals = _journals_of(lost)
            path = _find(lost["day"], journals, lost["entry"], [])
            back = _missing(lost["words"], quotes(_read(path)[0]) if path else [])
            if back:
                path, _ = _put(lost["day"], now().strftime("%H:%M"), back, journals, str(path) if path else None)
                _tell_others(lost["day"], path, back)
            state["lost"].pop(0)
            _look(state)
            _save_state(session, state)
            done.append(f"{len(back)} message(s) in {path}")
        return "Back in the entry: " + "; ".join(done)


def leave(session: str) -> str:
    with _turn() as alone:
        _only(alone)
        state = load(session)
        if state is None or state.get("left"):
            return "This chat is not journaling."
        words = state.get("newest")
        kept = next((path for path, note in reversed(_waiting()) if words and note["words"][-1] == words), None)
        if kept is None:
            _mend(state)  # nobody looks after the rest of this chat's words from here on
        entry = Path(state["entry"]) if state.get("entry") else None
        if words is None and entry is not None:
            raise NotSaved("their last message is no longer remembered here; take it out of the entry by hand")
        if kept is not None:
            kept.unlink()
        elif words and entry is not None:
            text, windows = _read(entry)
            without = _without(text, words)
            if without is None:
                raise NotSaved("their last message is not in the entry the way it was typed; take it out by hand")
            if state.get("made") == _digest(text) and all(_BARE.match(left) for _, left in quotes(without)):
                entry.unlink()  # nothing else was ever in it
            else:
                _write_entry(entry, without, windows)
            _tell_others(state["day"], entry, went=words)
        _save_state(session, {**{key: state.get(key) for key in ("day", "last", "cwd", "transcript", "lost")}, "left": True})
        return "That message is out of the journal, and nothing more from this chat goes in until they journal again."


def join(session: str) -> str:
    state = load(session)
    if state is None:
        return "This chat never journaled: use /journal."
    if not state.get("left"):
        return "Every message from this chat already goes in."
    words = last_prompt(state.get("transcript"))
    if not words:
        raise NotSaved("their last message was not found in the chat's record; add it to the entry yourself")
    result = keep(session, words, state.get("cwd"), state.get("transcript"), opening=True)
    if result is None or result["error"]:
        raise NotSaved((result or {}).get("error") or "it could not be saved")
    return f"Their last message is in the entry, and so is every one from here on: {result['path']}"
