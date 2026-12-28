#!/usr/bin/env python3
"""Nightly backups that send only what changed, with restic (tickets#9182).

The store restic writes to stays on this computer, outside every synced folder. Only its new files are copied to the
backup folder, by exact path, so a normal night sends about what changed and the folder alone is a complete restic
repository. What restic itself was seen to drop leaves the folder on a later night, once everything that replaced it is
there (and, in iCloud, uploaded; in other folders, a week later). A file the store merely lost stops the run:

    restic -r "<backup folder>/restic-store-<name>" restore latest:<vault path> --target <empty folder>

Nothing is listed in the backup folder: a macOS scheduled job may not list iCloud Drive (tickets#6500).

vault-backup.sh calls this. It never reads the passphrase: restic runs --password-command itself.

    vault_backup_restic.py run     --vault V --store S --copy C --keep N --password-command CMD [--exclude=PATTERN]...
    vault_backup_restic.py compare --vault V --copy C --password-command CMD [--exclude=PATTERN]...
"""
# exit-contract: ENFORCING
import argparse
import contextlib
import datetime
import filecmp
import fnmatch
import glob
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks"))
from _lib.safe_read import safe_read_bytes, safe_read_text  # noqa: E402
HOLD_DAYS = 7  # where the folder cannot be asked what it has uploaded
BIG = 64_000_000  # above this, a file and its restored copy are not both held in memory
HOST = "vault-backup"  # one name for every night: a Mac changes its name, and old nights are counted per name
SYNCED = ("/Library/Mobile Documents/", "/Library/CloudStorage/", "/Dropbox/", "/OneDrive", "/Google Drive/")
# A restic repository is these. Copied in this order and removed in the reverse one, so the copy is whole at every
# moment: a night cut short leaves the night before restorable, never a list that names pieces which are not there.
ORDER = ("data", "keys", "config", "index", "snapshots")


class Stop(Exception):
    pass


def restic_path():
    """A scheduled job's PATH lacks Homebrew, so look there too."""
    found = shutil.which("restic")
    if not found:
        found = next((p for p in ("/opt/homebrew/bin/restic", "/usr/local/bin/restic") if os.access(p, os.X_OK)), None)
    return found


def restic(repo, command, *args, ok=(0,), capture=False):
    env = dict(os.environ, RESTIC_PASSWORD_COMMAND=command)
    env.pop("RESTIC_PASSWORD", None)
    env.pop("RESTIC_REPOSITORY", None)
    done = subprocess.run([restic_path(), "-r", repo, *args], env=env, stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if done.returncode not in ok:
        raise Stop(f"restic {args[0]} failed: {' '.join(done.stderr.split())[-400:]}")
    return done


def check_store_place(store, vault):
    real = os.path.realpath(store) + "/"
    if any(part in real for part in SYNCED):
        raise Stop(f"the store must not lie in a synced folder: {real}")
    if real.startswith(os.path.realpath(vault) + "/"):
        raise Stop("the store must not lie inside the vault")


def restic_excludes(vault, excludes):
    """tar's patterns as restic reads them: './x' (tar: from the vault's top) becomes the full path."""
    top = re.sub(r"([\\*?\[\]])", r"\\\1", vault)
    out = []
    for pattern in excludes:
        anchored = re.match(r"\^?\./(.*)$", pattern)
        if anchored and not any(c in anchored[1] for c in "*?["):
            out.append(f"--exclude={top}/{anchored[1]}")
        else:
            out.append(f"--exclude={anchored[1] if anchored else pattern}")
    return out


def store_files(store):
    """{path inside the repository: size}"""
    found = {}
    for kind in ORDER:
        top = os.path.join(store, kind)
        if os.path.isfile(top):
            found[kind] = os.path.getsize(top)
        for folder, _, names in os.walk(top):
            for name in names:
                path = os.path.join(folder, name)
                found[os.path.relpath(path, store).replace(os.sep, "/")] = os.path.getsize(path)
    return found


def _order(rel):
    return (ORDER.index(rel.split("/")[0]), rel)


def _load(path):
    read = safe_read_text(path, max_bytes=100_000_000, timeout=60)
    if not read.ok and read.status != "missing":  # taken as empty, everything would be sent again
        raise Stop(f"could not read {path}: {read.status}. If that file is damaged, delete it and run again.")
    try:
        return json.loads(read.text or "{}")
    except ValueError:
        return {}


def _save(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def _size(path):
    """A file iCloud freed still says its size."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def mirror(store, copy, listed_at, copy_file=shutil.copyfile):
    """Copy to `copy` what `store` holds and it lacks. Removes nothing (drop_old does).

    `listed_at` records what was put there, since `copy` may not be listed."""
    have, sent = store_files(store), _load(listed_at)
    added = added_bytes = 0
    os.makedirs(copy, exist_ok=True)
    for rel in sorted(have, key=_order):
        target = os.path.join(copy, rel)
        if sent.get(rel) == have[rel] and _size(target) == have[rel]:
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        partial = os.path.join(copy, ".partial-" + os.path.basename(rel))  # outside the repository's own folders
        copy_file(os.path.join(store, rel), partial)
        if _size(partial) != have[rel]:
            raise Stop(f"the copy of {rel} came out the wrong size")
        sent[rel] = have[rel]  # recorded before it is there: a file the record misses would stay for ever
        _save(listed_at, sent)
        os.replace(partial, target)
        added += 1
        added_bytes += have[rel]
    return added, added_bytes


def note_dropped(store, listed_at):
    """Add to the dropped list what restic itself removed since `.pruning` was written.

    Only those names may ever leave the copy."""
    before = _load(listed_at + ".pruning")
    if not before:
        return
    have, sent = store_files(store), _load(listed_at)
    dropped, now = _load(listed_at + ".dropped"), time.time()
    for rel in before:
        if rel in sent and rel not in have:
            dropped.setdefault(rel, now)
    _save(listed_at + ".dropped", dropped)
    os.remove(listed_at + ".pruning")


def lost(store, listed_at):
    """Files the copy was given that the store no longer has, though restic did not remove them."""
    have, dropped = store_files(store), _load(listed_at + ".dropped")
    return [r for r in _load(listed_at) if r not in have and r not in dropped]


def drop_old(store, copy, listed_at, ask=None, now=None):
    """Remove from `copy` what restic dropped from `store`, only once the copy can do without it.

    Called before tonight's backup, while the store is as the last night left it. Nothing goes unless every file the
    store holds is in the copy and, in iCloud, uploaded: uploads arrive in any order and a removal is quick. Where the
    folder cannot be asked, a dropped file also stays HOLD_DAYS. Returns what could not be removed."""
    have, sent, listed = store_files(store), _load(listed_at), _load(listed_at + ".dropped")
    dropped = {r: t for r, t in listed.items() if r in sent and r not in have}  # one put back is not dropped
    if dropped != listed:
        _save(listed_at + ".dropped", dropped)
    gone = sorted(dropped, key=_order, reverse=True)  # snapshots first
    if not gone or any(sent.get(r) != size or _size(os.path.join(copy, r)) != size for r, size in have.items()):
        return []
    now = time.time() if now is None else now
    up = (ask or uploaded)(copy, [os.path.join(copy, r) for r in have])
    if up is None:
        gone = [r for r in gone if now - dropped[r] >= HOLD_DAYS * 86400]
    elif len(up) < len(have):
        return []
    for rel in gone:
        try:
            os.remove(os.path.join(copy, rel))
        except FileNotFoundError:
            pass
        except OSError as problem:  # stop here: what it depends on has to stay with it
            return [f"{rel}: {problem.strerror}"]
        del sent[rel], dropped[rel]
        _save(listed_at, sent)
        _save(listed_at + ".dropped", dropped)
    return []


UPLOADED_JS = """ObjC.import('Foundation');
function run(argv) {
  return argv.filter(function (p) {
    var value = Ref(), error = Ref();
    $.NSURL.fileURLWithPath(p).getResourceValueForKeyError(value, $.NSURLUbiquitousItemIsUploadedKey, error);
    return value[0] !== undefined && ObjC.unwrap(value[0]) === true;
  }).join('\\n');
}"""


def uploaded(copy, paths):
    """The `paths` iCloud says it has, or None where that cannot be asked."""
    if sys.platform != "darwin" or "/Library/Mobile Documents/" not in os.path.realpath(copy) + "/":
        return None
    there = []
    for start in range(0, len(paths), 100):
        said = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", UPLOADED_JS, *paths[start:start + 100]],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        there += said.stdout.splitlines()
    return there


def free_uploaded(copy, listed_at):
    """Free the local copy of pieces iCloud says it has. Anything else stays on this computer."""
    pieces = [os.path.join(copy, r) for r in _load(listed_at) if r.startswith("data/")]  # never by listing the folder
    local = [p for p in pieces if os.path.exists(p) and getattr(os.stat(p), "st_blocks", 0)]
    freed = 0
    for path in uploaded(copy, local) or []:
        freed += subprocess.run(["/usr/bin/brctl", "evict", path], capture_output=True).returncode == 0
    return freed


def one_at_a_time(lock_at):
    """Held until the program ends."""
    lock = open(lock_at, "a", encoding="utf-8")
    try:
        import fcntl
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass
    except OSError:
        lock.close()
        raise Stop("another backup of this vault is running")
    return lock


def run(vault, store, copy, keep, command, excludes):
    vault = os.path.realpath(vault)
    check_store_place(store, vault)
    store = store.rstrip("/\\")
    listed_at = store + ".sent.json"
    os.makedirs(os.path.dirname(store), exist_ok=True)
    lock = one_at_a_time(store + ".lock")
    if not os.path.isfile(os.path.join(store, "config")):
        if any(os.path.exists(os.path.join(copy, name)) for name in ORDER + (".config.icloud",)):
            with contextlib.suppress(FileNotFoundError):  # a store put back is not the one restic was pruning
                os.remove(listed_at + ".pruning")
            raise Stop(f"the store on this computer is gone but its copy exists. Put it back first:  cp -Rf \"{copy}/.\" \"{store}\"")
        for kind in ("", ".dropped", ".pruning"):  # notes about a store and a copy that are both gone
            with contextlib.suppress(FileNotFoundError):
                os.remove(listed_at + kind)
        os.makedirs(store, mode=0o700, exist_ok=True)
        restic(store, command, "init", capture=True)
    else:
        if os.path.isfile(listed_at + ".pruning"):  # cut short while restic was removing
            restic(store, command, "unlock", capture=True)
            restic(store, command, "check", capture=True)
            note_dropped(store, listed_at)
        missing = lost(store, listed_at)
        if missing:
            raise Stop(f"the store on this computer is missing {len(missing)} files its copy has, so nothing was changed."
                       f" Put them back first:  cp -Rf \"{copy}/.\" \"{store}\"")
        for line in drop_old(store, copy, listed_at):
            print(f"WARN could not remove from the backup folder, will try again: {line}")
        waiting = [t for t in _load(listed_at + ".dropped").values() if time.time() - t > 14 * 86400]
        if waiting:
            print(f"WARN {len(waiting)} old files have waited over two weeks to leave the backup folder (is it uploading?)")
    restic(store, command, "unlock", capture=True)  # a night cut short leaves its lock behind
    done = restic(store, command, "backup", "--json", "--host", HOST, *restic_excludes(vault, excludes), vault,
                  ok=(0, 3), capture=True)
    summary = next((json.loads(line) for line in reversed(done.stdout.splitlines()) if '"summary"' in line), {})
    if done.returncode == 3:  # some file could not be read: like today's archive, the night does not count
        if summary.get("snapshot_id"):
            restic(store, command, "forget", summary["snapshot_id"], capture=True)  # or it would push a good one out
        raise Stop("some files could not be read, so no night was saved or dropped: "
                   + " ".join(done.stderr.split())[-300:])
    _save(listed_at + ".pruning", sorted(store_files(store)))
    restic(store, command, "forget", "--group-by", "paths", "--keep-last", str(keep), "--prune",
           "--max-unused", "20%", capture=True)  # repacking more often would send old pieces again
    note_dropped(store, listed_at)
    restic(store, command, "check", capture=True)  # a damaged store must not replace a good copy
    added, added_bytes = mirror(store, copy, listed_at)
    lock.close()
    print(f"OK   restic: {summary.get('data_added', 0) / 1e6:.1f} MB new in the store, "
          f"{added} files ({added_bytes / 1e6:.1f} MB) copied to the backup folder")


def _excluded(rel, excludes):
    """The same choice tar makes, worked out without restic, so a wrong pattern shows in the comparison."""
    parts = rel.split("/")
    for pattern in excludes:
        anchored = re.match(r"\^?\./(.*)$", pattern)
        body = anchored[1] if anchored else pattern
        if any(c in body for c in "*?["):
            if any(fnmatch.fnmatchcase(part, body) for part in parts):
                return True
        elif anchored:
            if rel == body or rel.startswith(body + "/"):
                return True
        elif body in parts:
            return True
    return False


def compare(vault, copy, command, excludes):
    """Restore the newest night from the backup folder alone into an empty folder and hold it against the vault."""
    vault = os.path.realpath(vault)
    latest = json.loads(restic(copy, command, "snapshots", "--no-lock", "--json", capture=True).stdout)
    if not latest:
        raise Stop("the backup folder holds no night yet")
    taken = max(datetime.datetime.fromisoformat(re.sub(r"\.\d+", "", s["time"]).replace("Z", "+00:00")).timestamp()
                for s in latest)  # as moments, never as text: a laptop travels through time zones
    keep_in = os.path.expanduser("~/.cache/ai-brain-starter")
    os.makedirs(keep_in, exist_ok=True)
    mine_only = f"restore-check-{os.path.basename(copy)}-"  # another vault may be checking at the same minute
    for left in glob.glob(os.path.join(glob.escape(keep_in), glob.escape(mine_only) + "*")):
        shutil.rmtree(left, ignore_errors=True)  # a check that was killed leaves a readable copy
    out = tempfile.mkdtemp(prefix=mine_only, dir=keep_in)

    def inside(path):
        return os.path.relpath(path, vault).replace(os.sep, "/")

    def unread(problem):
        raise Stop(f"could not look inside the vault: {problem.filename}: {problem.strerror}")

    def content(path, size):
        read = safe_read_bytes(path, max_bytes=size, timeout=600)
        return read.data if read.ok else None

    try:
        restic(copy, command, "restore", f"latest:{vault}", "--no-lock", "--target", out, capture=True)
        same = changed = 0
        wrong = []
        for folder, folders, names in os.walk(vault, onerror=unread):
            folders[:] = [d for d in folders if not _excluded(inside(os.path.join(folder, d)), excludes)]
            links = [d for d in folders if os.path.islink(os.path.join(folder, d))]
            for name in names + links:
                path = os.path.join(folder, name)
                rel = inside(path)
                info = os.lstat(path)
                if _excluded(rel, excludes) or not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                    continue
                if info.st_mtime > taken - 2:  # written during or after that night's run
                    changed += 1
                    continue
                back = os.path.join(out, rel)
                since = info.st_ctime > taken - 2  # moved in or rewritten since, with its old date
                if since and not os.path.lexists(back):
                    changed += 1
                    continue
                if stat.S_ISLNK(info.st_mode):
                    good = os.path.islink(back) and os.readlink(back) == os.readlink(path)
                elif info.st_size > BIG:
                    good = os.path.isfile(back) and filecmp.cmp(path, back, shallow=False)
                else:
                    mine = content(path, info.st_size)
                    theirs = content(back, os.path.getsize(back)) if os.path.isfile(back) else None
                    good = mine is not None and mine == theirs
                    since = since and mine is not None and theirs is not None  # unreadable is never «changed»
                same += good
                if since and not good:
                    changed += 1
                elif not good:
                    wrong.append(rel)
        if wrong:
            raise Stop(f"the restore does NOT match the vault: {len(wrong)} files differ, are missing or could not be "
                       f"read, {same} match. First: {wrong[:5]}")
        if not same or changed > same:
            raise Stop(f"too little could be compared: {same} files match, {changed} were touched since that night. "
                       "Make a new copy and check again")
        print(f"OK   restored from the backup folder alone: {same} files match the vault "
              f"({changed} touched since that night, not counted).")
    finally:
        shutil.rmtree(out, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("run", "compare", "free"))
    ap.add_argument("--vault", required=True)
    ap.add_argument("--copy", required=True)
    ap.add_argument("--store")
    ap.add_argument("--keep", type=int, default=7)
    ap.add_argument("--password-command", required=True)
    ap.add_argument("--exclude", action="append", default=[])
    a = ap.parse_args(argv)
    if not restic_path():
        print("ERROR restic is not installed (brew install restic)", file=sys.stderr)
        return 3
    try:
        if a.action == "run":
            run(a.vault, a.store, a.copy, max(a.keep, 1), a.password_command, a.exclude)
        elif a.action == "compare":
            compare(a.vault, a.copy, a.password_command, a.exclude)
        else:
            print(f"OK   freed {free_uploaded(a.copy, a.store.rstrip(chr(47)) + '.sent.json')} uploaded pieces")
    except (Stop, OSError) as problem:
        print(f"ERROR {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
