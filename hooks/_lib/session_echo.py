"""Per-session echo suppression for ~/.claude/hooks.

WHY THIS EXISTS
---------------
Measured 2026-08-15 across 64 sessions of real transcripts: 153,000 characters
per session of hook output were BYTE-IDENTICAL repetition inside a single
session. The worst single case, `[CONTEXT.md auto-load]`, injected the same
8.4 KB block up to 55 times in one session — 88% of its volume was re-echo.

That is not a rendering problem and it must not be fixed by narrowing triggers.
The trigger is right: the model SHOULD get canonical terminology. The bug is
that an injector re-states bytes the context already holds. Re-injecting an
identical payload adds zero information and costs its full size every time.

WHAT THIS DOES / DOES NOT DO
----------------------------
DOES     suppress a payload whose bytes are identical to one this session
         already emitted under the same key.
DOES NOT suppress anything that CHANGED. A new or edited payload always
         emits — that is the whole point: speak when something is different,
         stay quiet when repeating yourself.
DOES NOT touch trigger conditions. Coverage is unchanged: every fact still
         reaches the model, exactly once, the first time it is true.

FAIL-OPEN BY CONSTRUCTION
-------------------------
Every error path returns True (emit). A broken dedup must degrade to today's
behaviour (noisy) and never to silence — losing a guard's message is a far
worse failure than repeating it. Codified: "Fail loud, never silent no-op".

CONCURRENCY
-----------
State is one small file per session and key: <STATE_DIR>/<session>/<key hash>,
holding the payload's digest. Claude Code runs a prompt's hooks at the same
time, so a single file per session, read and rewritten by each hook, lost
records (measured in review of tickets#8403: 5 blocks re-sent in 60 sessions
with three hooks running together, none when run one at a time). With a file
per key, no hook rewrites another's record. Each write goes to its own temp
file and lands with os.replace, so a reader never sees half a record. Per call
this is one small read + one small write — bounded work, no corpus walk, so it
stays safe under the many-concurrent-sessions workload ("Per-Session Work That
Fans Out Under Concurrency Is Bounded By Construction").
"""
from __future__ import annotations

import hashlib
import os
import tempfile
import time
from pathlib import Path

STATE_DIR = Path.home() / ".claude" / ".session-echo"
TTL_SECONDS = 3 * 86400
BYPASS_ENV = "SESSION_ECHO_BYPASS"


def _safe(session_id: str) -> str:
    return "".join(c for c in str(session_id) if c.isalnum() or c in "-_")[:80] or "unknown"


def _session_dir(session_id: str) -> Path:
    return STATE_DIR / _safe(session_id)


def _clear_dir(d: Path) -> None:
    """Remove a session's record files, then the folder. Only our own small files live there."""
    if not d.is_dir() or d.is_symlink():
        return
    for f in d.iterdir():
        try:
            f.unlink()
        except OSError:
            pass
    try:
        d.rmdir()
    except OSError:
        pass


def _prune(now: float) -> None:
    """Drop session folders older than the TTL, and files left by the old one-file-per-session layout. Bounded: the
    dir holds one small folder per recent session, and this runs only when a session's folder is new."""
    try:
        for p in STATE_DIR.iterdir():
            try:
                if now - p.lstat().st_mtime <= TTL_SECONDS:
                    continue
                if p.is_dir() and not p.is_symlink():
                    _clear_dir(p)
                elif p.name.endswith((".json", ".json.tmp")):
                    p.unlink()
            except OSError:
                pass
    except OSError:
        pass


def should_emit(key: str, payload: str, session_id: str | None) -> bool:
    """True if this exact payload has NOT already been emitted this session.

    key         stable identifier for the emitter (e.g. "context-md").
    payload     the text a change is judged by: the whole source, even when the
                emitter shows only part of it.
    session_id  from the hook's stdin JSON. Falsy -> always emit (fail-open).
    """
    if os.environ.get(BYPASS_ENV) == "1":
        return True
    if not session_id or not payload:
        return True
    try:
        digest = hashlib.sha1(payload.encode("utf-8", "replace")).hexdigest()[:16]
        folder = _session_dir(session_id)
        record = folder / hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16]
        try:
            if record.read_text(encoding="utf-8").strip() == digest:
                return False
        except (OSError, ValueError):
            pass  # no record yet, or unreadable: emit, and record it
        fresh = not folder.is_dir()
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(folder), prefix=".", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(digest)
            os.replace(tmp, record)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        if fresh:
            _prune(time.time())
        return True
    except Exception:
        # Any failure at all: emit. Never trade coverage for quiet.
        return True


def forget(session_id: str | None) -> None:
    """Drop what this session has emitted, so every payload emits again once.

    For a compaction (tickets#8403): the summary that replaces the conversation
    may not keep a block an injector added earlier, so after it the block must be
    allowed to land again. Fail-open like should_emit: on any error the state
    simply stays, and a missing record is already the "emit everything" state.
    """
    if not session_id:
        return
    try:
        _clear_dir(_session_dir(session_id))
    except Exception:
        pass
    try:
        (STATE_DIR / f"{_safe(session_id)}.json").unlink()  # the old one-file-per-session layout
    except Exception:
        pass
