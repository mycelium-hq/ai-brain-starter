"""journal_words: what the person types while journaling, kept in the entry by plain code.

The journal used to save the first message at once and every later one at "the next
save", with the AI retyping all of them. Close the window in between and the last
messages were not in the entry; and retyping can change a word. Here each message is
added as it arrives, before the AI answers, and the AI never writes that section.

  keep(...)     a message was typed (UserPromptSubmit, or the Skill call that opens
                the journal when no command was typed)
  check(...)    the AI's turn ended (Stop): what it dropped or changed goes back in
  accept(...)   the person asked for words to be taken out: what is there now is right
  leave(...)    the last message was not for the journal: take it out, stop keeping
  join(...)     they are journaling after all: keep from their last message on

What it remembers of a session is in ~/.claude/journal-words/, not in the vault, so
words that could not be saved outlive a vault that can't be written. It goes away two
weeks after the last message, except while something in it is still unsaved.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sys
import tempfile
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
_PASTE_MARK = re.compile(r'(?m)^</?pasted_content id="[^"\n]*">(?:\n|\Z)')
_SKIP = re.compile(r"\A\s*__SKIP(?!\w)")
_VERBATIM = re.compile(r"(?i)\A#{2,4} .*(verbatim|word for word|palabra por palabra|textual|palavra por palavra|mot pour mot|wörtlich)")
_SECTION_END = re.compile(r"\A(?:#{1,6} |---\s*\Z|\*\*[^*\n]+:\*\*)")
_PANEL = re.compile(r"\A## Panel\b")
# Studio keeps an entry written on a phone in step with it, and rewrites it whole.
_RELAYED = "<!-- mycelium-journal "
_CREATED = re.compile(r"(?m)^creationDate:[ \t]*[\"']?(\d{4}-\d{2}-\d{2})")
_TYPE = re.compile(r"(?m)^type:[ \t]*[\"']?([\w-]+)")
_EN = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
       "November", "December")
_ES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
       "noviembre", "diciembre")


class NotSaved(Exception):
    """The words are not in the entry. `args[0]` says why, for the AI."""


def now() -> datetime.datetime:
    fixed = os.environ.get("JOURNAL_WORDS_NOW")  # tests
    return datetime.datetime.fromisoformat(fixed) if fixed else datetime.datetime.now().replace(microsecond=0)


def day_of(moment: datetime.datetime) -> str:
    return (moment - DAY_BOUNDARY).date().isoformat()


# ── what was typed ───────────────────────────────────────────────────────────

def typed(prompt: str) -> tuple[str, int]:
    """The person's words, exactly, and how many `__SKIP` lines were left out of them."""
    lines = _PASTE_MARK.sub("", prompt).split("\n")
    kept = [line for line in lines if not _SKIP.match(line)]
    return "\n".join(kept), len(lines) - len(kept)


def last_prompt(transcript: str | None) -> str:
    """The person's newest message in the chat's own record."""
    try:
        with open(transcript or "", encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
    except OSError:
        return ""
    for line in reversed(lines):
        if '"user"' not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") != "user" or row.get("isMeta") or row.get("isSidechain"):
            continue
        content = (row.get("message") or {}).get("content")
        if isinstance(content, list):
            if any(b.get("type") == "tool_result" for b in content if isinstance(b, dict)):
                continue
            content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
        if isinstance(content, str) and content.strip() and not _NOT_TYPED.match(content):
            return content
    return ""


# ── what this remembers of a session ─────────────────────────────────────────

def _state_dir() -> Path:
    return Path.home() / ".claude" / "journal-words"


def _state_path(session: str) -> Path:
    return _state_dir() / (hashlib.sha256(session.encode("utf-8")).hexdigest()[:32] + ".json")


def load(session: str) -> dict | None:
    try:
        return json.loads(_state_path(session).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save_state(session: str, state: dict) -> None:
    folder = _state_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    _write(_state_path(session), json.dumps(state, ensure_ascii=False), 0o600)
    old = (now() - FORGET_AFTER).isoformat()
    for path in folder.glob("*.json"):
        try:
            other = json.loads(path.read_text(encoding="utf-8"))
            if other.get("last", "") < old and not other.get("unsaved"):
                path.unlink()
        except (OSError, ValueError):
            continue


def _known_words(day: str) -> list[str]:
    """What every remembered session typed for that day (two chats can share an entry)."""
    words: list[str] = []
    for path in _state_dir().glob("*.json"):
        try:
            other = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if other.get("day") == day:
            words += other.get("words", [])
    return words


# ── the entry ────────────────────────────────────────────────────────────────

def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _write(path: Path, text: str, mode: int | None = None) -> None:
    """Whole or not at all: a crash never leaves half an entry."""
    if mode is None and path.exists():
        mode = path.stat().st_mode & 0o777
    fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode if mode is not None else 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _front(text: str) -> str:
    if not text.startswith("---"):
        return ""
    end = text.find("\n---", 3)
    return text[3:end] if end != -1 else ""


def _is_entry(path: Path, day: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return False
    if _RELAYED in text:
        return False
    front = _front(text)
    created, kind = _CREATED.search(front), _TYPE.search(front)
    return bool(created) and created.group(1) == day and (kind is None or kind.group(1) == "journal")


def _day_entries(journals: Path, day: str) -> list[Path]:
    """The day's entries, newest change first. Only files changed since that day began are
    opened, so a journal kept in the cloud is not downloaded to find tonight's."""
    since = datetime.datetime.fromisoformat(day).timestamp() - 86400
    found = []
    for path in [*journals.glob("*.md"), *journals.glob("*/*.md")]:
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
    there = {d.name.lower(): d for d in journals.iterdir() if d.is_dir()}
    return next((there[n.lower()] for n in names if n.lower() in there), journals / names[0])


def _journals(cwd: str | None, vault_arg: str | None) -> Path:
    """The journal folder: the vault the chat is in, else the one setup recorded."""
    vaults = []
    if cwd:
        vaults.append(find_meta_vault_root(Path(cwd)))
    for named in (vault_arg, os.environ.get("VAULT_ROOT")):
        # Setup writes the home folder here when it was given no vault: only a folder that
        # has a journal or a Meta folder of its own is a vault.
        root = Path(named).expanduser() if named and "[VAULT_PATH]" not in named else None
        if root is not None and root.is_dir() and (
                find_journal_dir(root) is not None or any(d.name.endswith("Meta") for d in root.iterdir() if d.is_dir())):
            vaults.append(root)
    vaults = [v for v in vaults if v is not None]
    for vault in vaults:
        found = find_journal_dir(vault)
        if found is not None:
            return Path(found)
    if not vaults:
        raise NotSaved("no notes folder was found from here")
    return vaults[0] / "📓 Journals"


def _quote(words: str) -> list[str]:
    return ["> " + line for line in words.split("\n")]


def _block(words: str, at: str) -> list[str]:
    return [f"*{at}*", *_quote(words), ""]


def _span(lines: list[str]) -> tuple[int, int] | None:
    """The words' section: its heading's line, and the line after its last."""
    start = next((i for i, line in enumerate(lines) if _VERBATIM.match(line)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if _SECTION_END.match(lines[i])), len(lines))
    return start, end


def _quoted(lines: list[str]) -> list[str]:
    out: list[list[str]] = []
    inside = False
    for line in lines:
        if line.startswith(">"):
            if not inside:
                out.append([])
            out[-1].append(line[2:] if line.startswith("> ") else line[1:])
        inside = line.startswith(">")
    return ["\n".join(q) for q in out]


def _missing(wanted: list[str], there: list[str]) -> list[str]:
    left = list(there)
    out = []
    for words in wanted:
        if words in left:
            left.remove(words)
        else:
            out.append(words)
    return out


def _with_section(text: str, section: list[str]) -> str:
    """`text` with its words' section replaced by `section`, or given one: before the panel,
    else at the end."""
    lines = text.split("\n")
    span = _span(lines)
    if span is None:
        panel = next((i for i, line in enumerate(lines) if _PANEL.match(line)), None)
        if panel is None:
            head = text if not text or text.endswith("\n") else text + "\n"
            return head + ("" if not head or head.endswith("\n\n") else "\n") + "\n".join(section)
        rule = next((i for i in range(panel - 1, -1, -1) if lines[i].strip()), panel)
        at = rule if lines[rule].strip() == "---" else panel
        span = (at, at)
    return "\n".join(lines[: span[0]] + section + lines[span[1]:])


def _added(section: list[str], blocks: list[str]) -> list[str]:
    """`section` with `blocks` after its last quoted message, before anything else in it."""
    last = max((i for i, line in enumerate(section) if line.startswith(">")), default=None)
    at = len(section) if last is None else last + 1
    if last is None and section and section[-1].strip() == "":
        at = len(section)
    gap = [] if section[at:at + 1] == [""] or at == len(section) and section[at - 1] == "" else [""]
    if section[at:at + 1] == [""]:
        at += 1
    return section[:at] + gap + blocks + section[at:]


def _section(text: str) -> list[str]:
    lines = text.split("\n")
    span = _span(lines)
    return lines[span[0]:span[1]] if span else [HEADING, ""]


def _fresh(moment: datetime.datetime, day: str) -> str:
    # An entry past midnight still carries its own day, which is how it is found again.
    created = moment if moment.date().isoformat() == day else datetime.datetime.fromisoformat(day + "T23:59")
    return (f"---\ntype: journal\ncreationDate: {created.strftime('%Y-%m-%dT%H:%M')}\nentry_status: captured\n---\n\n")


def _find(state: dict, journals: Path) -> Path | None:
    known = Path(state["entry"]) if state.get("entry") else None
    if known is not None and _is_entry(known, state["day"]):
        return known
    return next(iter(_day_entries(journals, state["day"])), None)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _put(state: dict, path: Path, text: str) -> None:
    _write(path, text)
    if _read(path) != text:
        raise NotSaved("the entry did not hold what was written to it")
    state["entry"] = str(path)
    state["section"] = _section(text)


def _repaired(state: dict, text: str) -> str:
    """The entry with every message it held when the turn began."""
    there = _quoted(_section(text))
    wanted = _quoted(state.get("section") or [])
    if not _missing(wanted, there):
        return text
    section = list(state["section"])
    # Another chat's words for the same day, added since, stay; a changed copy does not.
    for words in _missing(there, wanted):
        if words in _known_words(state["day"]):
            section = _added(section, _block(words, now().strftime("%H:%M")))
    return _with_section(text, section)


def _add(state: dict, journals: Path, moment: datetime.datetime) -> Path:
    """Every unsaved message into the day's entry."""
    path = _find(state, journals)
    if path is None:
        folder = _month_folder(journals, state["day"]) if journals.is_dir() else journals
        if folder == journals:
            folder = journals / f"{_EN[int(state['day'][5:7]) - 1]} {state['day'][:4]}"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{state['day']}.md"
        n = 2
        while path.exists():
            path, n = folder / f"{state['day']} {n}.md", n + 1
        text = _fresh(moment, state["day"])
        if state.get("turn_open") and state.get("section"):
            text = _with_section(text, state["section"])
        made = True
    else:
        text = _read(path)
        made = state.get("made") == _digest(text)
        if state.get("turn_open"):  # the last turn never ended, so nothing has checked it
            text = _repaired(state, text)
    blocks: list[str] = []
    for item in state["unsaved"]:
        blocks += _block(item["words"], item["at"])
    text = _with_section(text, _added(_section(text), blocks))
    _put(state, path, text)
    state["words"] = state.get("words", []) + [item["words"] for item in state["unsaved"]]
    state["unsaved"] = []
    state["made"] = _digest(text) if made else None
    return path


# ── the four calls ───────────────────────────────────────────────────────────

def starts(prompt: str) -> bool:
    return bool(_START.match(prompt))


def opens_journal(tool_input: dict) -> bool:
    return str((tool_input or {}).get("skill", "")).lstrip("/") in _SKILLS


def keep(session: str, prompt: str, cwd: str | None, vault: str | None, opening: bool = False,
         transcript: str | None = None) -> dict | None:
    """Put `prompt` in the entry. None: nobody is journaling here, or nobody typed this."""
    if not prompt.strip() or _NOT_TYPED.match(prompt):
        return None
    begin = opening or starts(prompt)
    state = load(session)
    if (state is None or state.get("left")) and not begin:
        return None
    moment = now()
    if state is None or state.get("left"):
        state = {"day": day_of(moment), "words": [], "unsaved": (state or {}).get("unsaved", [])}
    elif day_of(moment) != state["day"] and moment - datetime.datetime.fromisoformat(state["last"]) > SAME_SITTING:
        unsaved = state["unsaved"]
        state = {"day": day_of(moment), "words": [], "unsaved": unsaved}
    words, skipped = typed(prompt)
    first = not state["words"]
    if words.strip():
        state["unsaved"].append({"words": words, "at": moment.strftime("%H:%M")})
    state["last"] = moment.isoformat()
    state["where"] = [cwd, vault, transcript]
    result: dict = {"skipped": skipped, "path": None, "first": first, "error": None, "copy": True}
    # `/journal` alone says nothing yet: it goes in with the first real words, so opening
    # the journal and closing it again leaves no entry behind.
    waiting = bool(state["unsaved"]) and all(_BARE.match(item["words"]) for item in state["unsaved"]) and first
    if state["unsaved"] and not waiting:
        try:
            result["path"] = str(_add(state, _journals(cwd, vault), moment))
        except NotSaved as why:
            result["error"] = str(why)
        except (OSError, ValueError) as why:
            result["error"] = f"{type(why).__name__}: {why}"
    state["turn_open"] = True
    try:
        _save_state(session, state)
    except OSError:
        result["copy"] = False
    return result


def check(session: str) -> dict | None:
    """After the AI's turn: put back what it dropped or changed, and join a second file."""
    state = load(session)
    if state is None or state.get("left") or not state.get("entry") or not state.get("turn_open"):
        return None
    result: dict = {"path": state["entry"], "error": None}
    try:
        known = Path(state["entry"])
        journals = next((p for p in known.parents if p.name.endswith(_journal_names())), known.parent.parent)
        others = [p for p in _day_entries(journals, state["day"]) if p != known]
        if others and known.is_file() and state.get("made") == _digest(_read(known)):
            # The AI wrote its own file beside the one started here: the words move there.
            text = _read(others[0])
            wanted = _missing(_quoted(state["section"]), _quoted(_section(text)))
            if wanted:
                text = _with_section(text, state["section"])
            _put(state, others[0], text)
            state["made"] = None
            known.unlink()
        else:
            path = _find(state, journals)
            if path is None:
                raise NotSaved("today's entry is gone")
            text = _read(path)
            mended = _repaired(state, text)
            if mended != text:
                _put(state, path, mended)
            state["entry"], state["section"] = str(path), _section(mended)
            if state.get("made") != _digest(mended):
                state["made"] = None
        result["path"] = state["entry"]
        state["turn_open"] = False
    except NotSaved as why:
        result["error"] = str(why)
    except (OSError, ValueError) as why:
        result["error"] = f"{type(why).__name__}: {why}"
    _save_state(session, state)
    return result


def _journal_names() -> tuple[str, ...]:
    from _meta_resolver import JOURNAL_DIR_NAMES
    return tuple(JOURNAL_DIR_NAMES)


def accept(session: str) -> str:
    state = load(session)
    if state is None:
        return "This chat is not journaling."
    path = Path(state["entry"]) if state.get("entry") else None
    text = _read(path) if path is not None and path.is_file() else ""
    state["section"] = _section(text)
    state["words"] = [w for w in state.get("words", []) if w in _quoted(state["section"])]
    state["unsaved"], state["made"], state["turn_open"] = [], None, False
    _save_state(session, state)
    return "The entry stays as it is now."


def leave(session: str) -> str:
    state = load(session)
    if state is None:
        return "This chat is not journaling."
    path = Path(state["entry"]) if state.get("entry") else None
    if state["unsaved"]:
        state["unsaved"].pop()
    elif state["words"] and path is not None and path.is_file():
        words, text = state["words"].pop(), _read(path)
        section, quote = _section(text), _quote(words)
        for i in range(len(section) - len(quote), 0, -1):
            if section[i:i + len(quote)] == quote and section[i - 1:i] and section[i - 1].startswith("*"):
                after = i + len(quote)
                section = section[: i - 1] + section[after + 1 if section[after:after + 1] == [""] else after:]
                break
        if not _quoted(section) and state.get("made") == _digest(text):
            path.unlink()  # nothing but that message was ever in it
        else:
            _put(state, path, _with_section(text, section))
    state = {"day": state["day"], "last": state["last"], "words": [], "unsaved": state["unsaved"], "left": True,
             "where": state.get("where")}
    _save_state(session, state)
    return "That message is out of the journal, and nothing more from this chat goes in until they journal again."


def join(session: str) -> str:
    state = load(session)
    if state is None or not state.get("left"):
        return "Every message from this chat already goes in."
    cwd, vault, transcript = state.get("where") or (None, None, None)
    result = keep(session, last_prompt(transcript), cwd, vault, opening=True, transcript=transcript)
    if result is None or result["error"]:
        raise NotSaved((result or {}).get("error") or "their last message was not found in the chat's record")
    return f"Their last message is in the entry, and so is every one from here: {result['path']}"
