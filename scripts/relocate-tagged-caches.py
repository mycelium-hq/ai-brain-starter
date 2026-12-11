#!/usr/bin/env python3
"""Cache-only sidecar for plain-folder vaults; shared by the paired shell CLIs.

Only a valid CACHEDIR.TAG is positive cache evidence. No Git command is run.
Discovery is bounded and never follows links. Cache reads and backup verification
use the shared bounded reader. Stop cache writers before applying a plan.
"""
# exit-contract: ENFORCING
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import stat
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
from _lib.safe_read import safe_read_bytes, safe_read_text  # noqa: E402
from _lib.worktree_safety import (  # noqa: E402
    DRIVEFS_ROOTS_DB, detect_cloud_sync, drive_mirror_root_paths,
)

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

SIGNATURE = b"Signature: 8a477f597d28d172789f06886806bc55"
MAX_ENTRIES = 20_000
MAX_TOTAL_BYTES = 128 * 1024 * 1024
SCAN_SECONDS = 15.0


def readonly_call(action):
    """Only read-only work belongs here: a timed-out daemon may finish later."""
    result = queue.Queue()
    def run():
        try:
            result.put((True, action()))
        except Exception as exc:
            result.put((False, exc))
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(SCAN_SECONDS)
    if worker.is_alive():
        raise ValueError("metadata planning incomplete: time budget reached; no clean verdict")
    ok, value = result.get_nowait()
    if not ok:
        raise value
    return value


def within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def local_destination(path: Path) -> None:
    """Check physical placement and expose unavailable live provider state.

    Advisory callers retain their existing fail-open reader. This mutating
    caller bounds the whole provider probe and requests its strict verdict.
    No Drive installation/config directory is a normal portable no-config case;
    an existing directory with missing or malformed config is uncertainty.
    """
    result = queue.Queue()

    def probe():
        try:
            db = Path(os.environ.get("WORKTREE_SAFETY_DRIVEFS_DB", str(DRIVEFS_ROOTS_DB)))
            configured = "WORKTREE_SAFETY_DRIVEFS_DB" in os.environ or db.parent.exists()
            roots = drive_mirror_root_paths(db, strict=True) if configured else []
            cloud = detect_cloud_sync(path)
            if cloud or any(within(path.resolve(), Path(root).resolve()) for root in roots):
                raise ValueError(f"sidecar is inside cloud sync: {path}")
            result.put(None)
        except Exception as exc:
            result.put(exc)

    worker = threading.Thread(target=probe, daemon=True)
    worker.start()
    worker.join(5.0)
    if worker.is_alive():
        raise ValueError("provider configuration could not be verified within 5 seconds")
    verdict = result.get_nowait()
    if verdict is not None:
        raise ValueError(f"cannot verify local sidecar: {verdict}")


def walk(root: Path):
    """No-follow metadata walk; an incomplete scan refuses rather than claiming clean."""
    deadline = time.monotonic() + SCAN_SECONDS
    count = 0
    def fail(exc):
        raise exc
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        count += len(dirs) + len(files) + 1
        if count > MAX_ENTRIES or time.monotonic() > deadline:
            raise ValueError("scan incomplete: directory/time budget reached; no clean verdict")
        dirs[:] = sorted(d for d in dirs if not (Path(directory) / d).is_symlink())
        yield Path(directory), dirs, sorted(files)


def candidates(vault: Path) -> list[Path]:
    found = []
    for directory, dirs, files in walk(vault):
        if "CACHEDIR.TAG" not in files:
            continue
        marker = safe_read_bytes(directory / "CACHEDIR.TAG", timeout=2.0, max_bytes=4096)
        if not marker.ok:
            raise ValueError(f"cache marker unreadable: {directory} ({marker.status})")
        if not marker.data.startswith(SIGNATURE):
            continue
        if directory == vault:
            raise ValueError("the vault root itself is tagged; refusing to relocate the notes root")
        found.append(directory)
        dirs[:] = []
    return found


def snapshot(root: Path) -> dict[str, tuple[int, bytes | None]]:
    """Read only positively identified caches; refuse links/special/oversize files."""
    tree = {}
    total = 0
    for directory, dirs, files in walk(root):
        # os.walk prunes symlink directories; inspect all entries independently
        # so a link inside a cache can never silently disappear from its backup.
        for entry in directory.iterdir():
            info = entry.lstat()
            rel = str(entry.relative_to(root))
            if stat.S_ISDIR(info.st_mode) and not entry.is_symlink():
                tree[rel] = (stat.S_IMODE(info.st_mode), None)
            elif stat.S_ISREG(info.st_mode):
                data = safe_read_bytes(entry, timeout=2.0, max_bytes=64 * 1024 * 1024)
                if not data.ok:
                    raise ValueError(f"cache read refused: {entry} ({data.status})")
                total += len(data.data)
                if total > MAX_TOTAL_BYTES:
                    raise ValueError("cache backup exceeds the bounded byte budget")
                tree[rel] = (stat.S_IMODE(info.st_mode), data.data)
            else:
                raise ValueError(f"cache contains a link or special file: {entry}")
    return tree


def writable_source(source: Path, vault: Path) -> None:
    for path in (source, *source.parents):
        info = path.stat()
        immutable = getattr(stat, "UF_IMMUTABLE", 0) | getattr(stat, "SF_IMMUTABLE", 0)
        if getattr(info, "st_flags", 0) & immutable or not info.st_mode & 0o222:
            raise ValueError(f"read-only or provider-protected path; left untouched: {path}")
        if path == vault:
            return
    raise ValueError("cache source escaped the vault")


def write_backup(destination: Path, tree: dict) -> None:
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    for rel, (mode, data) in tree.items():
        path = destination / rel
        if data is None:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(mode)
    for rel, (mode, data) in sorted(tree.items(), key=lambda item: len(Path(item[0]).parts), reverse=True):
        if data is None:
            (destination / rel).chmod(mode)
    if readonly_call(lambda: snapshot(destination)) != tree:
        raise ValueError("cache backup verification failed; original left in place")


def save_record(path: Path, record: dict) -> None:
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    if os.name != "nt":
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def safe_output(path: Path, sidecar: Path) -> None:
    # Every output leg stays beneath the physically verified sidecar. Existing
    # child symlinks are refused even if their current target happens to be local.
    if path.resolve() != path or not within(path, sidecar):
        raise ValueError(f"sidecar child is redirected or outside its root: {path}")
    local_destination(path)


def rollback_plan(vault: Path, sidecar: Path, record_path: Path) -> list:
    content = safe_read_text(record_path, timeout=2.0, max_bytes=1_000_000)
    if not content.ok:
        raise ValueError("no readable cache-only relocation record")
    record = json.loads(content.text)
    if record.get("schema") != "cache-sidecar/1" or record.get("vault") != str(vault):
        raise ValueError("cache-only record does not belong to this vault")
    actions = []
    for row in reversed(record["moves"]):
        source = vault / row["relative"]
        target = Path(row["target"])
        if not within(source, vault) or source == vault or ".." in source.parts:
            raise ValueError("unsafe cache source in relocation record")
        safe_output(target, sidecar)
        if source.parent.resolve() != source.parent:
            raise ValueError("cache source parent was redirected")
        linked = source.is_symlink()
        if linked:
            if source.resolve() != target:
                raise ValueError("cache link no longer points to its recorded target")
            if not target.is_dir():
                raise ValueError("recorded cache target is missing; link and record retained")
        elif source.exists():
            if target.exists():
                raise ValueError("both cache source and target exist; refusing overwrite")
            continue
        elif not target.is_dir():
            raise ValueError("cache source and target are missing; relocation record retained")
        actions.append((source, target, linked))
    return actions


def prepare(args):
    """Read-only whole-plan preflight, including metadata calls that may stall."""
    vault, sidecar = args.vault.resolve(), args.sidecar.expanduser().resolve()
    if within(sidecar, vault) or within(vault, sidecar):
        raise ValueError("vault and sidecar must be separate trees")
    if within(vault, DRIVEFS_ROOTS_DB.parent.resolve()):
        raise ValueError("provider-managed storage is outside cache-only remediation")
    if os.path.lexists(vault / ".git"):
        raise ValueError("cache-only mode requires a plain folder without .git")
    guard = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).with_name("check-vault-target.py")),
         "--porcelain", "--for-init", str(vault)],
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    if guard.returncode:
        raise ValueError(f"vault target refused: {guard.stdout.strip()}")
    local_destination(sidecar)
    slug = hashlib.sha256(os.fsencode(vault)).hexdigest()[:16]
    state = sidecar / "cache-only" / slug
    record_path = state / "relocation.json"
    safe_output(state, sidecar)
    if args.rollback:
        return record_path, {}, [], rollback_plan(vault, sidecar, record_path)
    record = {"schema": "cache-sidecar/1", "vault": str(vault), "moves": []}
    if record_path.exists():
        content = safe_read_text(record_path, timeout=2.0, max_bytes=1_000_000)
        if not content.ok:
            raise ValueError("existing relocation record unreadable")
        record = json.loads(content.text)
        if record.get("schema") != "cache-sidecar/1" or record.get("vault") != str(vault):
            raise ValueError("existing cache relocation record does not match")
    plan = []
    total_bytes = 0
    for source in candidates(vault):
        writable_source(source, vault)
        if source.resolve() != source:
            raise ValueError("cache source was redirected")
        tree = snapshot(source)
        total_bytes += sum(len(data) for _, data in tree.values() if data is not None)
        if total_bytes > MAX_TOTAL_BYTES:
            raise ValueError("complete cache plan exceeds the bounded byte budget")
        key = hashlib.sha256(os.fsencode(source.relative_to(vault))).hexdigest()[:16]
        target, backup = state / "caches" / key, state / "backups" / key
        safe_output(target, sidecar)
        safe_output(backup, sidecar)
        if target.exists() or backup.exists():
            raise ValueError(f"prior cache target/backup exists; inspect or roll back first: {source}")
        row = {"relative": str(source.relative_to(vault)), "target": str(target), "backup": str(backup)}
        plan.append((source, target, backup, tree, row))
    return record_path, record, plan, []


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path)
    parser.add_argument("--sidecar", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        record_path, record, plan, undo = readonly_call(lambda: prepare(args))
        if args.rollback:
            if not args.dry_run:
                for source, target, linked in undo:
                    if linked:
                        source.unlink()
                    target.rename(source)
                record_path.unlink()
            print("Cache-only rollback complete; verified backups retained.")
            return 0
        if not plan:
            print("No eligible CACHEDIR.TAG-marked caches found; no changes made. Untagged paths were not classified.")
            return 0
        for source, target, backup, tree, row in plan:
            if args.dry_run:
                print(f"DRY cache-only: verified backup, then {source} -> {target}")
                continue
            # No worker that may outlive its deadline performs a mutation.
            write_backup(backup, tree)
            if readonly_call(lambda: snapshot(source)) != tree:
                raise ValueError("cache changed during backup; stop its writer and retry")
            target.parent.mkdir(parents=True, exist_ok=True)
            record["moves"].append(row)
            save_record(record_path, record)
            source.rename(target)
            try:
                source.symlink_to(target, target_is_directory=True)
            except OSError:
                target.rename(source)
                raise
            if not args.quiet:
                print(f"Cache relocated with verified backup: {source} -> {target}")
        print(f"Cache-only {'dry run' if args.dry_run else 'relocation'} complete: {len(plan)} tagged cache(s). Human records stay in place; no Git commands run.")
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"ERROR cache-only remediation refused: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
