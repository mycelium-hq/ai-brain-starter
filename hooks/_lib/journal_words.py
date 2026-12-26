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
  check   the AI's turn ended (Stop): a message that was there before and that the AI's
          own edits dropped goes back in. One the person took out by hand stays out.
  accept  the person asked for words to be taken out: they stay out, in every chat
  leave   the last message was not for the journal: take it out, stop keeping
  join    they are journaling after all, from their last message on

What it remembers is in ~/.claude/journal-words/, never in the vault:
  <chat>.json     which entry a chat is writing, and, only while the AI answers, the
                  messages that entry held. After the answer only their fingerprints.
  waiting/*.json  a message that could not be saved. Any later message or answer, in any
                  chat, tries again, for the day it was typed. Kept until it is saved.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

_HERE = Path(__file__).resolve()
sys.path.insert(0, str(_HERE.parent))
sys.path.insert(0, str(_HERE.parent.parent.parent / "scripts"))
from vault_root import find_meta_vault_root  # noqa: E402
from _meta_resolver import find_journal_dir  # noqa: E402

DAY_BOUNDARY = datetime.timedelta(hours=3, minutes=45)  # a 2 AM entry belongs to the day before
SAME_SITTING = datetime.timedelta(hours=4)  # writing on past the boundary is still that night's entry
FORGET_AFTER = datetime.timedelta(days=14)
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
    r"(?i)\A#{2,4} .*\b(verbatim|word for word|palabra por palabra|textual|palavra por palavra|mot pour mot|wörtlich)\b")
_SECTION_END = re.compile(r"\A(?:#{1,6} |---\s*\Z|\*\*[^*\n]+:\*\*)")
_PANEL = re.compile(r"\A## Panel\b")
_FENCE = re.compile(r"\A {0,3}(```|~~~)")
_LABEL = re.compile(r"\A\*[^*].*\*\s*\Z")
_CREATED = re.compile(r"(?m)^creationDate:[ \t]*[\"']?(\d{4}-\d{2}-\d{2})")
_TYPE = re.compile(r"(?m)^type:[ \t]*[\"']?([\w-]+)")
# Studio keeps an entry written on a phone in step with it, and rewrites it whole.
_RELAYED = "<!-- mycelium-journal "
_WRITERS = {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "PowerShell"}
_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
       "November", "December")
_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
       "noviembre", "diciembre")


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
    text = _PASTE_MARK.sub("", _IDE.sub("", prompt).replace("\r\n", "\n"))
    lines = text.split("\n")
    kept = [line for line in lines if not _SKIP.match(line)]
    return "\n".join(kept), len(lines) - len(kept)


def starts(prompt: str) -> bool:
    return bool(_START.match(_IDE.sub("", prompt)))


def opens_journal(tool_input: dict) -> bool:
    return str((tool_input or {}).get("skill", "")).lstrip("/") in _SKILLS


def _rows(transcript: str | None, start: int = 0) -> list[dict]:
    """The chat's own record from byte `start` on. Raises OSError when it can't be read."""
    with open(transcript or "", "rb") as f:
        f.seek(start)
        data = f.read().decode("utf-8", "replace")
    rows = []
    for line in data.split("\n"):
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
    """Forget chats that ended two weeks ago, and within hours the words of one whose window
    closed before the answer (the entry has them). Runs at the end of any chat's answer."""
    old = (now() - FORGET_AFTER).isoformat()
    over = (now() - SAME_SITTING).isoformat()
    for path in _home().glob("*.json"):
        with contextlib.suppress(OSError):
            state = _json(path) or {}
            last = state.get("last")  # none in a damaged one: the file's own date
            if last and last < over and (state.get("held") or state.get("newest")):
                state["marks"] = [_digest(words) for words in state.get("held") or []]
                state["held"] = state["newest"] = None
                _write(path, json.dumps(state), 0o600)
            if (last or datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat()) < old:
                path.unlink()


@contextlib.contextmanager
def _turn():
    """One hook at a time: two chats can send at the same moment."""
    lock = _home() / ".lock"
    held = False
    for _ in range(60):
        try:
            _home().mkdir(parents=True, exist_ok=True)
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            held = True
            break
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > 20:  # its hook was killed
                    lock.unlink()
            time.sleep(0.05)
        except OSError:
            break  # no folder to lock in: saving the words matters more
    try:
        yield
    finally:
        if held:
            with contextlib.suppress(OSError):
                lock.unlink()


# ── the entry ────────────────────────────────────────────────────────────────

def _read(path: Path) -> tuple[str, bool]:
    """The text with plain line ends, and whether the file has Windows ones."""
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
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
    whole = text.replace("\n", "\r\n") if windows else text
    _write(path, whole)
    if _read(path)[0] != text:
        raise NotSaved("the entry did not hold what was written to it")


def _front(text: str) -> str:
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    end = text.find("\n---", 3)
    return text[3:end] if text.startswith("---") and end != -1 else ""


def _is_entry(path: Path, day: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    front = _front(text)
    created, kind = _CREATED.search(front), _TYPE.search(front)
    return (created is not None and created.group(1) == day and (kind is None or kind.group(1) == "journal")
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
    """The journal folder: of the vault this chat is in, else of the person's own vault."""
    env = os.environ.get("VAULT_ROOT")
    asked = [find_meta_vault_root(Path(cwd)) if cwd else None, Path(env).expanduser() if env else None, _recorded_vault()]
    vaults = []
    for vault in asked:
        with contextlib.suppress(OSError):
            if vault is not None and vault.is_absolute() and vault.is_dir():
                found = find_journal_dir(vault)
                if found is not None:
                    return Path(found)
                if any(d.name.endswith("Meta") for d in vault.iterdir() if d.is_dir()):
                    vaults.append(vault)
    if not vaults:
        raise NotSaved("your notes folder was not found from here")
    return vaults[-1] / "📓 Journals"  # the person's own, before the one this chat happens to be in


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


def _blocks(lines: list[str]) -> list[tuple[int, int, str]]:
    """Each quoted message in the section: its first line, the line after it, its words."""
    span = _span(lines)
    found, start = [], None
    for i in range(span[0], span[1] + 1) if span else ():
        quoted = i < span[1] and lines[i].startswith(">")
        if quoted and start is None:
            start = i
        elif not quoted and start is not None:
            words = "\n".join(line[2:] if line.startswith("> ") else line[1:] for line in lines[start:i])
            found.append((start, i, words))
            start = None
    return found


def quotes(text: str) -> list[str]:
    return [words for _, _, words in _blocks(text.split("\n"))]


def _added(text: str, words: str, at: str) -> str:
    """`text` with the message after the last one in its section. Nothing else changes."""
    lines = text.split("\n")
    if _span(lines) is None:
        plain = _outside_code(lines)
        panel = next((i for i, line in enumerate(lines) if plain[i] and _PANEL.match(line)), None)
        if panel is None:
            while lines and lines[-1] == "":
                lines.pop()
            lines += ["", HEADING, "", ""] if lines else [HEADING, "", ""]
        else:
            rule = next((i for i in range(panel - 1, -1, -1) if lines[i].strip()), panel)
            here = rule if lines[rule].strip() == "---" else panel
            lines[here:here] = ([""] if here and lines[here - 1] else []) + [HEADING, ""]
    span = _span(lines) or (len(lines), len(lines))
    blocks = _blocks(lines)
    if blocks:
        here = blocks[-1][1]
    else:  # after the heading and anything written under it
        here = span[1]
        while here > span[0] + 1 and lines[here - 1] == "":
            here -= 1
    block = ["", f"*{at}*", *("> " + line for line in words.split("\n"))]
    if here >= len(lines) or lines[here] != "":
        block.append("")
    return "\n".join(lines[:here] + block + lines[here:])


def _without(text: str, words: str) -> str | None:
    """`text` without the last message that says exactly `words`, and its time. None: no such message."""
    lines = text.split("\n")
    block = next((b for b in reversed(_blocks(lines)) if b[2] == words), None)
    if block is None:
        return None
    start, end = block[0], block[1]
    label = next((i for i in range(start - 1, -1, -1) if lines[i].strip()), None)
    if label is not None and _LABEL.match(lines[label]):
        start = label
    if end < len(lines) and lines[end] == "":
        end += 1
    return "\n".join(lines[:start] + lines[end:])


def _missing(wanted: list[str], there: list[str]) -> list[str]:
    left, out = list(there), []
    for words in wanted:
        if words in left:
            left.remove(words)
        else:
            out.append(words)
    return out


# ── saving ───────────────────────────────────────────────────────────────────

def _fresh(day: str, at: str) -> str:
    # Past midnight an entry still carries its own day, which is how it is found again.
    clock = at if at >= "03:45" else "23:59"
    return f"---\ntype: journal\ncreationDate: {day}T{clock}\nentry_status: captured\n---\n"


def _put(day: str, at: str, words: list[str], journals: Path, known: str | None = None) -> tuple[Path, bool]:
    """The words into the day's entry, after what it holds. The entry, and whether it is new."""
    path = Path(known) if known and _is_entry(Path(known), day) else next(iter(_day_entries(journals, day)), None)
    made = path is None
    if path is None:
        folder = _month_folder(journals, day)
        folder.mkdir(parents=True, exist_ok=True)
        names = [f"{day}.md"] + [f"{day} {n}.md" for n in range(2, 100)]
        path = next(folder / name for name in names if not (folder / name).exists())
        text, windows = _fresh(day, at), False
    else:
        text, windows = _read(path)
    for said in words:
        text = _added(text, said, at)
    _write_entry(path, text, windows)
    return path, made


def _wait(day: str, at: str, words: str, cwd: str | None) -> None:
    folder = _home() / "waiting"
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    note = {"day": day, "at": at, "words": words, "cwd": cwd, "since": time.time()}
    _write(folder / f"{time.time_ns()}.json", json.dumps(note), 0o600)


def _waiting() -> list[tuple[Path, dict]]:
    return [(path, note) for path, note in ((p, _json(p)) for p in sorted((_home() / "waiting").glob("*.json")))
            if note and {"day", "at", "words"} <= note.keys()]


def _save_waiting() -> str | None:
    """Every message still waiting, into the entry of the day it was typed. Why not, if not.
    One that can't go in never holds up the others."""
    error = None
    for path, note in _waiting():
        try:
            _put(note["day"], note["at"], [note["words"]], _journals(note.get("cwd")))
            path.unlink()
        except (OSError, ValueError, NotSaved) as why:
            error = error or _why(why)
    return error


# ── the AI's turn ────────────────────────────────────────────────────────────

def _size(transcript: str | None) -> int:
    try:
        return os.path.getsize(transcript or "")
    except OSError:
        return 0


def _snapshot(state: dict, answering: bool, text: str | None = None) -> None:
    """What the entry holds now. The words themselves only while the AI is answering."""
    try:
        there = quotes(_read(Path(state["entry"]))[0] if text is None else text) if state.get("entry") else []
    except (OSError, ValueError):
        there = []
    state["held"] = there if answering else None
    state["marks"] = [_digest(words) for words in there]
    state["read"] = _size(state.get("transcript"))
    if not answering:
        state["newest"] = None


def _ai_wrote(state: dict) -> bool:
    """Whether the AI's own tools worked on the entry since the last look. When the chat's
    record can't tell, yes: a message that comes back is better than one that is lost."""
    try:
        rows = _rows(state.get("transcript"), int(state.get("read") or 0))
    except OSError:
        return True
    entry = Path(state["entry"])
    names = [unicodedata.normalize("NFC", name) for name in (entry.stem, entry.parent.name)]
    for row in rows:
        content = (row.get("message") or {}).get("content") if row.get("type") == "assistant" else None
        for block in content if isinstance(content, list) else ():
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            if block.get("name") in ("Task", "Agent"):
                return True  # its own work is in another record
            said = unicodedata.normalize("NFC", json.dumps(block.get("input"), ensure_ascii=False))
            if block.get("name") in _WRITERS and any(name in said for name in names):
                return True
    return False


def _tell_others(session: str, day: str, words: list[str]) -> None:
    """A chat whose AI is working on the same entry now has these to look after too."""
    for path, other in _others(day):
        if path != _state_path(session) and other.get("held") is not None:
            other["held"] += words
            with contextlib.suppress(OSError):
                _write(path, json.dumps(other), 0o600)


def _held(state: dict, there: list[str]) -> list[str]:
    """The messages the entry held at the last look and doesn't hold now."""
    if state.get("held") is not None:
        return _missing(state["held"], there)
    gone = _missing(state.get("marks") or [], [_digest(words) for words in there])
    if not gone:
        return []
    try:  # after an answer only fingerprints are kept: the words are in the chat's record
        said = [typed(words)[0] for words in map(_prompt_in, _rows(state.get("transcript"))) if words]
    except OSError:
        return []
    return [words for words in said if _digest(words) in gone]


def _mend(state: dict) -> None:
    """Put back what the AI's edits dropped. What the person took out by hand stays out."""
    entry = state.get("entry")
    if not entry:
        return
    known = Path(entry)
    journals = next((p for p in known.parents if p.name.endswith(_journal_names())), known.parent.parent)
    others = [p for p in _day_entries(journals, state["day"]) if p != known]
    if others and state.get("made") and known.is_file() and _digest(_read(known)[0]) == state["made"]:
        # The AI wrote its own file beside the one started here: the words are added there.
        text, windows = _read(others[0])
        for words in _missing(quotes(_read(known)[0]), quotes(text)):
            text = _added(text, words, now().strftime("%H:%M"))
        _write_entry(others[0], text, windows)
        known.unlink()
        state["entry"], state["made"] = str(others[0]), None
        return
    path = known if _is_entry(known, state["day"]) else next(iter(others), None)
    gone = _held(state, quotes(_read(path)[0]) if path else [])
    if gone and _ai_wrote(state):
        path, _ = _put(state["day"], now().strftime("%H:%M"), gone, journals, str(path) if path else None)
    state["entry"] = str(path) if path else None
    if path is None or state.get("made") != _digest(_read(path)[0]):
        state["made"] = None


def _journal_names() -> tuple[str, ...]:
    from _meta_resolver import JOURNAL_DIR_NAMES
    return tuple(JOURNAL_DIR_NAMES)


def _why(error: Exception) -> str:
    return str(error) if isinstance(error, NotSaved) else f"{type(error).__name__}: {error}"


# ── what the hooks and the AI call ───────────────────────────────────────────

def keep(session: str, prompt: str, cwd: str | None, transcript: str | None = None, opening: bool = False) -> dict | None:
    """Put `prompt` in the entry. None: nobody is journaling here, or nobody typed this."""
    begin = opening or starts(prompt)
    if not begin and not _state_path(session).exists():
        return None
    with _turn():
        state = load(session)
        if not begin and (state is None or state.get("left")):
            return None
        result: dict = {"path": None, "error": None, "copy": True, "skipped": 0, "first": False, "paused": False,
                        "unread": False, "forgets": None}
        moment = now()
        fresh = state is None or bool(state.get("left"))
        if state is None or fresh:
            state = {"day": day_of(moment)}
        state["cwd"], state["transcript"] = cwd, transcript or state.get("transcript")
        if not begin and (not prompt.strip() or _NOT_TYPED.match(_IDE.sub("", prompt))):
            with contextlib.suppress(OSError, ValueError, NotSaved):
                _mend(state)
                _snapshot(state, answering=True)
                _save_state(session, state)
            return None
        if not fresh and day_of(moment) != state["day"] and (
                moment - datetime.datetime.fromisoformat(state["last"]) > SAME_SITTING):
            if not begin:  # another day, in a chat left open: it may be about anything
                state["left"] = True
                _save_state(session, {key: state.get(key) for key in ("day", "last", "cwd", "transcript", "left")})
                return {**result, "paused": True}
            state, fresh = {"day": day_of(moment), "cwd": cwd, "transcript": state["transcript"]}, True
        try:
            _mend(state)
        except (OSError, ValueError, NotSaved):
            pass  # the same trouble is met, and said, just below
        words, result["skipped"] = typed(prompt)
        at = moment.strftime("%H:%M")
        said = state.get("before") or []
        # `/journal` alone says nothing yet: it goes in with the first real words, so opening
        # the journal and closing it again leaves no entry behind.
        if words.strip() and _BARE.match(words) and not state.get("entry"):
            state["before"] = [*said, words]
        elif words.strip():
            result["first"] = not state.get("entry")
            _save_waiting()  # first, so the order holds; one still waiting is said when the turn ends
            try:
                path, made = _put(state["day"], at, [*said, words], _journals(cwd), state.get("entry"))
                text = _read(path)[0]
                untouched = made or bool(state.get("made"))
                state.update(entry=str(path), made=_digest(text) if untouched else None, before=None, newest=words)
                result["path"] = str(path)
                _tell_others(session, state["day"], [*said, words])
            except (OSError, ValueError, NotSaved) as why:
                result["error"] = _why(why)
                try:
                    for one in [*said, words]:
                        _wait(state["day"], at, one, cwd)
                    state["before"], state["newest"] = None, words
                except OSError:
                    result["copy"] = False
        elif opening and not prompt.strip():
            result["unread"] = True
        state["last"] = moment.isoformat()
        _snapshot(state, answering=True)
        try:
            _save_state(session, state)
        except OSError as why:
            result["forgets"] = _why(why)
        return result


def check(session: str) -> str | None:
    """After the AI's turn. Why something of theirs is not in the journal, when it isn't."""
    if not _home().is_dir():
        return None
    with _turn():
        prune()
        error = _save_waiting()
        state = load(session)
        if state is None or state.get("left"):
            return None  # it was said in the chat it happened in
        try:
            _mend(state)
            _snapshot(state, answering=False)
        except (OSError, ValueError, NotSaved) as why:
            error = error or _why(why)
        with contextlib.suppress(OSError):  # said when the message was typed
            _save_state(session, state)
        return error


def accept(session: str) -> str:
    with _turn():
        state = load(session)
        if state is None or not state.get("entry"):
            return "This chat has no entry."
        for path, other in [*_others(state["day"]), (_state_path(session), state)]:
            if other.get("entry"):
                _snapshot(other, answering=other.get("held") is not None)
                other["newest"] = None
                _write(path, json.dumps(other), 0o600)
        return "The entry stays as it is now. If they took back a message that was not saved yet, say so: it still waits."


def leave(session: str) -> str:
    with _turn():
        state = load(session)
        if state is None or state.get("left"):
            return "This chat is not journaling."
        words, entry = state.get("newest"), Path(state["entry"]) if state.get("entry") else None
        kept = next((path for path, note in reversed(_waiting()) if note["words"] == words), None) if words else None
        if kept is not None:
            kept.unlink()
        elif words and entry is not None:
            text, windows = _read(entry)
            without = _without(text, words)
            if without is None:
                raise NotSaved("their last message is not in the entry the way it was typed; take it out by hand")
            if state.get("made") == _digest(text) and all(_BARE.match(left) for left in quotes(without)):
                entry.unlink()  # nothing else was ever in it
            else:
                _write_entry(entry, without, windows)
        _save_state(session, {**{key: state.get(key) for key in ("day", "last", "cwd", "transcript")}, "left": True})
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
