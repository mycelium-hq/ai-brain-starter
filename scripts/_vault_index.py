"""How aggregate-sessions.py and aggregate-decisions.py write their files.

Both rebuild a file that can also hold text somebody wrote. Two sessions that
close together run them at the same time, so one run at a time reads and writes.
"""

from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
from pathlib import Path
from typing import IO, Optional


def take_turn(meta_dir: Path, wait_seconds: float = 30) -> Optional[IO[bytes]]:
    """Wait for our turn in this vault. Keep what this returns until the files
    are written: closing it, or the end of the process, gives the turn back.
    None when another run is still busy after `wait_seconds`."""
    folder = meta_dir / "scripts"
    handle = open((folder if folder.is_dir() else meta_dir) / ".index.lock", "a+b")
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except (BlockingIOError, PermissionError):
            if time.monotonic() > deadline:
                handle.close()
                return None
            time.sleep(0.1)
        except OSError:  # this disk has no locks: go on, as before there was one
            return handle


def _copy_once(path: Path, name: str, data: bytes) -> Path:
    """Save `data` beside `path`, never over a file that is already there."""
    for n in range(1, 1000):
        copy = path.with_name(f"{name}{'' if n == 1 else f' {n}'}{path.suffix}")
        try:
            with open(copy, "xb") as fh:
                fh.write(data)
            return copy
        except FileExistsError:
            if copy.read_bytes() == data:  # saved before, by a run that then failed
                return copy
    raise OSError(f"too many copies of {path.name}")


def write_index(path: Path, text: str, marker: str, keep: int = 3) -> Optional[Path]:
    """Replace `path` with `text` in one step, after a backup. Call it with the
    turn in hand. Returns the backup, or None when there was nothing before.

    The newest `keep` backups stay. A file without `marker`, or that is not
    UTF-8, was written by somebody else: it is also copied to "<name>
    (original)", which stays."""
    path = path.resolve()
    backup = None
    if path.exists():
        before = path.read_bytes()
        try:
            ours = marker in before.decode("utf-8")
        except UnicodeDecodeError:  # saved again in an old Windows encoding
            ours = False
        if not ours:
            _copy_once(path, f"{path.stem} (original)", before)
        stamp = dt.datetime.now().strftime("%Y-%m-%d-%H%M%S")
        backup = _copy_once(path, f"{path.stem}.bak-{stamp}", before)
        for old in sorted(path.parent.glob(f"{path.stem}.bak-*{path.suffix}"),
                          key=lambda p: p.stat().st_mtime_ns, reverse=True)[keep:]:
            try:
                old.unlink()
            except OSError:
                pass
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".index-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, path.stat().st_mode if backup else 0o644)
        os.replace(tmp, path)
    except PermissionError:  # Windows, while another program has it open
        path.write_text(text, encoding="utf-8")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return backup
