#!/usr/bin/env python3
"""Free this Mac's copy of backups iCloud already has (tickets#9182).

iCloud Drive keeps every backup in full on the Mac too, so a week of nightly backups fills the disk. This frees the
Mac's copy of the older ones (`brctl evict`). It never deletes a backup: each stays in iCloud, and macOS fetches it
again when it is opened. Nothing is freed unless macOS says, for that very file, that it is uploaded, is not being
uploaded and has no upload error. The newest two on the disk always stay there. Only on macOS 14 or newer: before it, a
freed file goes by another name (a hidden `.icloud` stub), so the backup could not find it again to delete it in time.

    vault_backup_icloud.py free  <backup folder>   snapshot paths on stdin, newest first
    vault_backup_icloud.py count <backup folder>   the same, only counted

Nothing is listed here: a macOS scheduled job may not list iCloud Drive (tickets#6500), so the caller names the files.
"""
# exit-contract: NOT-A-CHECKER -- frees disk space after a backup; exit codes: 0 done or nothing to do, 2 wrong usage
import json
import os
import platform
import subprocess
import sys

STAY = 2
SF_DATALESS = 0x40000000  # macOS: the file is in the cloud and only its name and size are here

STATE_JS = """ObjC.import('Foundation');
function run(argv) {
  function read(path, key) {
    var value = Ref(), error = Ref();
    if (!$.NSURL.fileURLWithPath(path).getResourceValueForKeyError(value, key, error)) return null;
    var said = value[0] === undefined ? undefined : ObjC.unwrap(value[0]);
    return said === undefined ? 'nothing' : typeof said === 'boolean' ? said : 'something';
  }
  return JSON.stringify(argv.map(function (path) {
    return [read(path, $.NSURLUbiquitousItemIsUploadedKey), read(path, $.NSURLUbiquitousItemIsUploadingKey),
            read(path, $.NSURLUbiquitousItemUploadingErrorKey)];
  }));
}"""


def in_icloud(folder):
    return sys.platform == "darwin" and "/Library/Mobile Documents/" in os.path.realpath(folder) + "/"


def can_free(folder):
    """Whether a file freed in this folder keeps its name (macOS 14). A version that can't be read is a no."""
    major = platform.mac_ver()[0].split(".")[0]
    return in_icloud(folder) and major.isdigit() and int(major) >= 14


def verdict(answer):
    """True: iCloud has all of it. False: not yet, or its upload failed. None: macOS didn't say."""
    if not isinstance(answer, list) or len(answer) != 3:
        return None
    is_up, going_up, problem = answer
    if not isinstance(is_up, bool) or not isinstance(going_up, bool) or problem is None:
        return None
    return is_up and not going_up and problem == "nothing"


def ask(paths):
    """What macOS says about each path, as `verdict` puts it."""
    said = []
    for start in range(0, len(paths), 100):
        part = paths[start:start + 100]
        try:
            done = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", STATE_JS, *part],
                                  capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            answers = json.loads(done.stdout) if done.returncode == 0 else []
        except (OSError, subprocess.SubprocessError, ValueError):
            answers = []
        if not isinstance(answers, list) or len(answers) != len(part):
            answers = [None] * len(part)
        said += [verdict(a) for a in answers]
    return said


def uploaded(folder, paths):
    """The `paths` iCloud says it has, or None where that cannot be asked."""
    if not in_icloud(folder):
        return None
    return [p for p, up in zip(paths, ask(paths)) if up is True]


def evict(path):
    """Free this Mac's copy. macOS itself refuses while the file isn't in iCloud."""
    try:
        return subprocess.run(["/usr/bin/brctl", "evict", path], capture_output=True, timeout=120).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def on_this_mac(path):
    """Whether the file's content is on this disk. Looking doesn't fetch it."""
    try:
        now = os.stat(path)
    except OSError:
        return False
    return not getattr(now, "st_flags", 0) & SF_DATALESS and getattr(now, "st_blocks", 1) != 0


def free(folder, newest_first):
    """Free the Mac's copy of all but the newest two that are on it. Returns what to tell the person, line by line."""
    if not can_free(folder):
        return []
    older = [p for p in newest_first if on_this_mac(p)][STAY:]
    said = ask(older)
    freed = refused = 0
    for path, up in zip(older, said):
        if up is True:
            if evict(path):
                freed += 1
            else:
                refused += 1
    lines = []
    if freed:
        lines.append(f"OK   Freed this Mac's copy of {freed} older snapshot(s). They stay in iCloud.")
    if refused:
        lines.append(f"WARN macOS did not free {refused} older snapshot(s), so they still take room on this Mac. "
                     "If \"Optimize Mac Storage\" is off in System Settings > iCloud > Drive, turning it on can help.")
    if said.count(False):
        lines.append(f"     {said.count(False)} older snapshot(s) stay on this Mac: iCloud does not have all of them yet.")
    if said.count(None):
        lines.append(f"WARN macOS did not say whether iCloud has {said.count(None)} older snapshot(s), so they stay on this Mac.")
    return lines


def count(folder, paths):
    if not in_icloud(folder):
        return []
    here = sum(on_this_mac(p) for p in paths)
    return [f"{here} on this Mac, {len(paths) - here} only in iCloud"]


def main(argv):
    if len(argv) != 2 or argv[0] not in ("free", "count"):
        print(__doc__, file=sys.stderr)
        return 2
    paths = [line.rstrip("\n") for line in sys.stdin if line.strip()]
    for line in (free if argv[0] == "free" else count)(argv[1], paths):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
