#!/usr/bin/env python3
"""Nightly backups that send only what changed, with restic (tickets#9182).

The store restic writes to stays on this computer, outside every synced folder. Only its new files are copied to the
backup folder, by exact path, and the ones restic dropped are removed there. So a normal night sends about what
changed, and the backup folder alone is a complete restic repository:

    restic -r "<backup folder>/restic-store-<name>" restore latest:<vault path> --target <empty folder>

Nothing is listed in the backup folder: a macOS scheduled job may not list iCloud Drive (tickets#6500).

vault-backup.sh calls this. It never reads the passphrase: restic runs --password-command itself.

    vault_backup_restic.py run     --vault V --store S --copy C --keep N --password-command CMD [--exclude=PATTERN]...
    vault_backup_restic.py compare --vault V --copy C --password-command CMD [--exclude=PATTERN]...
"""
import argparse
import datetime
import filecmp
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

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
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def mirror(store, copy, listed_at, copy_file=shutil.copyfile):
    """Make `copy` hold what `store` holds. `listed_at` records what was put there, since `copy` may not be listed."""
    have, sent = store_files(store), _load(listed_at)
    added = added_bytes = 0
    os.makedirs(copy, exist_ok=True)
    for rel in sorted(have, key=_order):
        target = os.path.join(copy, rel)
        try:  # there and the right size (a file iCloud freed still says its size): nothing to send
            if sent.get(rel) == have[rel] and os.path.getsize(target) == have[rel]:
                continue
        except OSError:
            pass
        os.makedirs(os.path.dirname(target), exist_ok=True)
        partial = os.path.join(copy, ".partial-" + os.path.basename(rel))  # outside the repository's own folders
        copy_file(os.path.join(store, rel), partial)
        if os.path.getsize(partial) != have[rel]:
            raise Stop(f"the copy of {rel} came out the wrong size")
        os.replace(partial, target)
        sent[rel] = have[rel]
        _save(listed_at, sent)
        added += 1
        added_bytes += have[rel]
    stuck = []
    for rel in sorted((r for r in sent if r not in have), key=_order, reverse=True):
        try:
            os.remove(os.path.join(copy, rel))
        except FileNotFoundError:
            pass
        except OSError as problem:
            stuck.append(f"{rel}: {problem.strerror}")
            continue
        del sent[rel]
        _save(listed_at, sent)
    return added, added_bytes, stuck


UPLOADED_JS = """ObjC.import('Foundation');
function run(argv) {
  return argv.filter(function (p) {
    var value = Ref(), error = Ref();
    $.NSURL.fileURLWithPath(p).getResourceValueForKeyError(value, $.NSURLUbiquitousItemIsUploadedKey, error);
    return value[0] !== undefined && ObjC.unwrap(value[0]) === true;
  }).join('\\n');
}"""


def free_uploaded(copy):
    """Free the local copy of pieces iCloud says it has. Anything else stays on this computer."""
    if sys.platform != "darwin" or "/Library/Mobile Documents/" not in os.path.realpath(copy) + "/":
        return 0
    pieces = [os.path.join(copy, rel) for rel in store_files(copy) if rel.startswith("data/")]
    local = [p for p in pieces if os.stat(p).st_blocks]
    freed = 0
    for start in range(0, len(local), 100):
        said = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", UPLOADED_JS, *local[start:start + 100]],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        for path in said.stdout.splitlines():
            freed += subprocess.run(["/usr/bin/brctl", "evict", path], capture_output=True).returncode == 0
    return freed


def run(vault, store, copy, keep, command, excludes):
    vault = os.path.realpath(vault)
    check_store_place(store, vault)
    listed_at = store.rstrip("/\\") + ".sent.json"
    if not os.path.isfile(os.path.join(store, "config")):
        if os.path.isfile(os.path.join(copy, "config")):
            raise Stop(f"the store on this computer is gone but its copy exists. Put it back first:  cp -R \"{copy}\" \"{store}\"")
        os.makedirs(store, mode=0o700, exist_ok=True)
        restic(store, command, "init", capture=True)
    restic(store, command, "unlock", capture=True)  # a night cut short leaves its lock behind
    # 3: some file could not be read. The rest is saved, as tar does today.
    done = restic(store, command, "backup", "--json", "--host", HOST, *restic_excludes(vault, excludes), vault,
                  ok=(0, 3), capture=True)
    if done.returncode == 3:
        print(f"WARN some files could not be read: {' '.join(done.stderr.split())[-300:]}")
    new = next((json.loads(line).get("data_added", 0) for line in reversed(done.stdout.splitlines())
                if '"summary"' in line), 0)
    restic(store, command, "forget", "--group-by", "paths", "--keep-last", str(keep), "--prune",
           "--max-unused", "20%", capture=True)  # repacking more often would send old pieces again
    restic(store, command, "check", capture=True)  # a damaged store must not replace a good copy
    added, added_bytes, stuck = mirror(store, copy, listed_at)
    for line in stuck:
        print(f"WARN could not remove from the backup folder, will try again: {line}")
    print(f"OK   restic: {new / 1e6:.1f} MB new in the store, {added} files ({added_bytes / 1e6:.1f} MB) copied to the backup folder")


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
    when = max(s["time"] for s in latest)
    when = re.sub(r"\.\d+", "", when).replace("Z", "+00:00")
    taken = datetime.datetime.fromisoformat(when).timestamp()
    keep_in = os.path.expanduser("~/.cache/ai-brain-starter")
    os.makedirs(keep_in, exist_ok=True)
    out = tempfile.mkdtemp(prefix="restore-check-", dir=keep_in)
    try:
        restic(copy, command, "restore", f"latest:{vault}", "--no-lock", "--target", out, capture=True)
        same = changed = 0
        wrong = []
        for folder, folders, names in os.walk(vault):
            links = [d for d in folders if os.path.islink(os.path.join(folder, d))]
            for name in names + links:
                path = os.path.join(folder, name)
                rel = os.path.relpath(path, vault).replace(os.sep, "/")
                info = os.lstat(path)
                if _excluded(rel, excludes) or not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                    continue
                if info.st_mtime > taken - 2:  # written during or after that night's run
                    changed += 1
                    continue
                back = os.path.join(out, rel)
                if not os.path.lexists(back) and info.st_ctime > taken - 2:  # moved in since, with an old date
                    changed += 1
                    continue
                if stat.S_ISLNK(info.st_mode):
                    good = os.path.islink(back) and os.readlink(back) == os.readlink(path)
                else:
                    good = os.path.isfile(back) and filecmp.cmp(path, back, shallow=False)
                same += good
                if not good:
                    wrong.append(rel)
        if wrong or not same:
            raise Stop(f"the restore does NOT match the vault: {len(wrong)} files differ or are missing, {same} match. "
                       f"First: {wrong[:5]}")
        print(f"OK   restored from the backup folder alone: {same} files match the vault ({changed} changed since).")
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
            print(f"OK   freed {free_uploaded(a.copy)} uploaded pieces")
    except (Stop, OSError) as problem:
        print(f"ERROR {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
