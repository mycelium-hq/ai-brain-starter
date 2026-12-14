#!/usr/bin/env python3
"""Exercise the real recommendation and both plain-folder CLI entry paths."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hooks"))
from _lib.worktree_safety import drive_mirror_root_paths  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TAG = b"Signature: 8a477f597d28d172789f06886806bc55\n# Rebuildable cache\n"


class PlainFolderCache(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="plain-cache-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.vault = self.base / "Google Drive" / "Notes"
        self.vault.mkdir(parents=True)
        (self.vault / "CLAUDE.md").write_text("# Notes\n", encoding="utf-8")
        self.records = {}
        for directory in ("Meta/Sessions", "Meta/Worktree Snapshots", "Meta/logs", ".smart-env"):
            path = self.vault / directory / "record.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"Human record, keep here.\n")
            self.records[path] = path.read_bytes()
        self.cache = self.vault / "arbitrary-name" / "derived"
        self.cache.mkdir(parents=True)
        (self.cache / "CACHEDIR.TAG").write_bytes(TAG)
        (self.cache / "index.bin").write_bytes(b"derived index\x00")
        self.sidecar = self.base / "local-cache"
        self.db = self.base / "provider.db"
        with sqlite3.connect(self.db) as con:
            con.execute("CREATE TABLE roots(last_seen_absolute_path TEXT, root_path TEXT, sync_type INTEGER)")
        self.env = dict(os.environ, STANDING_REPORT_STATE_DIR=str(self.base / "said"), BRAIN_SIDECAR=str(self.sidecar),
                        WORKTREE_SAFETY_DRIVEFS_DB=str(self.db),
                        CLAUDE_PROJECT_DIR=str(self.vault),
                        WORKTREE_FREE_GB="0", WORKTREE_WARN="9999",
                        WORKTREE_FOOTPRINT_FILE_WARN="999999999",
                        ABS_DEV_ROOT=str(self.base / "empty-dev"),
                        WORKTREE_FOOTPRINT_CACHE=str(self.base / "footprint.json"))
        self.git_log = self.base / "git-called"
        spy = self.base / "bin"
        spy.mkdir()
        git = spy / "git"
        git.write_text("#!/bin/sh\nprintf '%s\\n' \"$*\" >> \"$GIT_SPY_LOG\"\nexit 97\n", encoding="utf-8")
        git.chmod(0o755)
        self.env.update(PATH=str(spy) + os.pathsep + os.environ["PATH"],
                        GIT_SPY_LOG=str(self.git_log))

    def run_cli(self, *flags, shell="bash"):
        if shell == "bash":
            cmd = ["bash", str(ROOT / "scripts/relocate-machinery-sidecar.sh"), str(self.vault), *flags]
        else:
            cmd = [shell, "-NoProfile", "-File", str(ROOT / "scripts/relocate-machinery-sidecar.ps1"), str(self.vault), *flags]
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True,
                              encoding="utf-8", timeout=30, cwd=self.base)

    def assert_records(self):
        self.assertFalse((self.vault / ".git").exists())
        for path, data in self.records.items():
            self.assertFalse(path.parent.is_symlink(), path)
            self.assertEqual(path.read_bytes(), data)
        self.assertFalse(self.git_log.exists(), "cache-only path executed Git")

    def assert_relocated(self):
        self.assertTrue(self.cache.is_symlink())
        self.assertTrue(self.sidecar in self.cache.resolve().parents)
        self.assertEqual((self.cache / "index.bin").read_bytes(), b"derived index\x00")
        records = list(self.sidecar.glob("cache-only/*/relocation.json"))
        self.assertEqual(len(records), 1)
        record = json.loads(records[0].read_text(encoding="utf-8"))
        backup = Path(record["moves"][0]["backup"])
        self.assertEqual((backup / "index.bin").read_bytes(), b"derived index\x00")
        self.assert_records()

    def test_actual_sessionstart_recommendation_is_safe_and_executable(self):
        # SessionStart may use Git for discovery; only remediation has a zero-Git contract.
        hook_env = dict(self.env, PATH=os.environ["PATH"], WORKTREE_FOOTPRINT_OS="posix")
        out = subprocess.run([sys.executable, "-B", str(ROOT / "hooks/worktree-footprint-signal.py")],
                             env=hook_env, input="", capture_output=True, text=True,
                             encoding="utf-8", timeout=30, cwd=self.vault)
        self.assertEqual(out.returncode, 0, out.stderr)
        ctx = json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"]
        recommended = ctx.split("DEFAULT FIX", 1)[1].splitlines()[1:]
        command = next(line.strip() for line in recommended if line.strip().startswith("bash "))
        argv = shlex.split(command)
        argv[1] = str(ROOT / "scripts" / Path(argv[1]).name)
        result = subprocess.run(argv, env=self.env, capture_output=True,
                                text=True, encoding="utf-8", timeout=30, cwd=self.base)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_relocated()

    def test_explicit_mode_and_rollback_preserve_plain_folder(self):
        result = self.run_cli("--cache-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_relocated()
        result = self.run_cli("--cache-only", "--rollback")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.cache.is_symlink())
        self.assertEqual((self.cache / "index.bin").read_bytes(), b"derived index\x00")
        self.assert_records()

    def test_unflagged_plain_folder_never_initializes_git(self):
        result = self.run_cli()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_relocated()

    @unittest.skipIf(os.name == "nt", "POSIX directory permission contract")
    def test_private_cache_backup_stays_private_with_normal_umask(self):
        prior = os.umask(0o022)
        try:
            self.cache.chmod(0o700)
            result = self.run_cli("--cache-only")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assert_relocated()
            self.assertEqual(self.cache.resolve().stat().st_mode & 0o777, 0o700)
            record_path = next(self.sidecar.glob("cache-only/*/relocation.json"))
            record = json.loads(record_path.read_text(encoding="utf-8"))
            backup = Path(record["moves"][0]["backup"])
            self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
            self.assertEqual((backup / "index.bin").read_bytes(), b"derived index\x00")
        finally:
            os.umask(prior)

    def test_dry_run_is_read_only(self):
        result = self.run_cli("--cache-only", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.sidecar.exists())
        self.assertFalse(self.cache.is_symlink())
        self.assert_records()

    def test_invalid_marker_does_not_make_human_folder_a_cache(self):
        (self.cache / "CACHEDIR.TAG").write_bytes(b"ordinary document, not a cache marker")
        result = self.run_cli("--cache-only")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.cache.is_symlink())
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_symlink_destination_inside_sync_is_refused(self):
        synced = self.vault.parent / "sidecar"
        synced.mkdir()
        self.sidecar.symlink_to(synced, target_is_directory=True)
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(synced.iterdir()), [])
        self.assertFalse(self.cache.is_symlink())
        self.assert_records()

    def test_unknown_provider_state_is_refused(self):
        self.db.write_bytes(b"not SQLite")
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sidecar.exists())
        self.assertFalse(self.cache.is_symlink())
        self.assert_records()

    def test_cache_symlink_contents_are_refused(self):
        (self.cache / "external").symlink_to(self.vault.parent, target_is_directory=True)
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.cache.is_symlink())
        self.assert_records()

    def test_read_only_cache_is_left_untouched(self):
        self.cache.chmod(0o555)
        self.addCleanup(self.cache.chmod, 0o755)
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o555)
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_interrupted_move_before_link_can_roll_back(self):
        result = self.run_cli("--cache-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.cache.unlink()  # emulate interruption after rename, before link
        result = self.run_cli("--cache-only", "--rollback")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.cache.is_symlink())
        self.assertTrue((self.cache / "index.bin").is_file())
        self.assert_records()

    def test_missing_target_does_not_discard_rollback_record(self):
        result = self.run_cli("--cache-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        target = self.cache.resolve()
        target.rename(target.with_name(target.name + "-held"))
        records = list(self.sidecar.glob("cache-only/*/relocation.json"))
        self.assertEqual(len(records), 1)
        result = self.run_cli("--cache-only", "--rollback")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.cache.is_symlink())
        self.assertTrue(records[0].is_file())
        self.assert_records()

    def test_redirected_sidecar_child_is_refused(self):
        self.sidecar.mkdir()
        redirected = self.vault.parent / "redirected"
        redirected.mkdir()
        (self.sidecar / "cache-only").symlink_to(redirected, target_is_directory=True)
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(redirected.iterdir()), [])
        self.assert_records()

    def test_fifo_marker_cannot_block_or_be_relocated(self):
        if not hasattr(os, "mkfifo"):
            self.skipTest("FIFO is unavailable")
        tag = self.cache / "CACHEDIR.TAG"
        tag.unlink()
        os.mkfifo(tag)
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_stalled_metadata_refuses_before_mutation(self):
        code = r"""
import importlib.util, pathlib, sys, time
spec = importlib.util.spec_from_file_location("cache_remedy", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.SCAN_SECONDS = 0.2
entered = mod.threading.Event()
original_join = mod.threading.Thread.join
def after_entry(thread, timeout=None):
    if timeout == mod.SCAN_SECONDS:
        if not entered.wait(10):
            raise AssertionError("injected metadata call was never entered")
    return original_join(thread, timeout)
mod.threading.Thread.join = after_entry
vault = pathlib.Path(sys.argv[2])
if sys.argv[4] == "scandir":
    original = mod.os.scandir
    def stalled(path):
        if pathlib.Path(path) == vault:
            pathlib.Path(sys.argv[5]).write_bytes(b"entered")
            entered.set()
            time.sleep(60)
        return original(path)
    mod.os.scandir = stalled
else:
    original = pathlib.Path.lstat
    def stalled(path, *args, **kwargs):
        if pathlib.Path(path).name == "index.bin":
            pathlib.Path(sys.argv[5]).write_bytes(b"entered")
            entered.set()
            time.sleep(60)
        return original(path, *args, **kwargs)
    pathlib.Path.lstat = stalled
raise SystemExit(mod.main([str(vault), "--sidecar", sys.argv[3]]))
"""
        for kind in ("scandir", "lstat"):
            with self.subTest(kind=kind):
                try:
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", code,
                         str(ROOT / "scripts/relocate-tagged-caches.py"),
                         str(self.vault), str(self.sidecar), kind, str(self.base / kind)],
                        env=self.env, capture_output=True, text=True,
                        encoding="utf-8", timeout=15,
                    )
                except subprocess.TimeoutExpired:
                    self.fail(f"stalled {kind} blocked cache remediation")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((self.base / kind).read_bytes(), b"entered")
                self.assertFalse(self.sidecar.exists())
                self.assert_records()

    def test_timed_out_read_only_plan_cannot_mutate_later(self):
        code = r"""
import importlib.util, pathlib, sys, time
spec = importlib.util.spec_from_file_location("cache_remedy", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.SCAN_SECONDS = 0.2
entered = mod.threading.Event()
original_join = mod.threading.Thread.join
def after_entry(thread, timeout=None):
    if timeout == mod.SCAN_SECONDS:
        if not entered.wait(10):
            raise AssertionError("delayed plan was never entered")
    return original_join(thread, timeout)
mod.threading.Thread.join = after_entry
release = mod.threading.Event()
finished = mod.threading.Event()
original = mod.candidates
original_prepare = mod.prepare
def delayed(vault):
    pathlib.Path(sys.argv[4]).write_bytes(b"entered")
    entered.set()
    if not release.wait(20):
        raise AssertionError("foreground never released the delayed plan")
    return original(vault)
def completed(args):
    result = original_prepare(args)
    finished.set()
    return result
mod.candidates = delayed
mod.prepare = completed
rc = mod.main([sys.argv[2], "--sidecar", sys.argv[3]])
release.set()
if not finished.wait(10):
    raise AssertionError("abandoned read-only plan did not finish")
raise SystemExit(rc)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code,
             str(ROOT / "scripts/relocate-tagged-caches.py"), str(self.vault),
             str(self.sidecar), str(self.base / "entered")],
            env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=15,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.base / "entered").read_bytes(), b"entered")
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_complete_cache_plan_has_one_total_byte_budget(self):
        second = self.vault / "second-tagged-cache"
        second.mkdir()
        (second / "CACHEDIR.TAG").write_bytes(TAG)
        (second / "index.bin").write_bytes(b"derived index\x00")
        code = r"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("cache_remedy", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.MAX_TOTAL_BYTES = 128
raise SystemExit(mod.main([sys.argv[2], "--sidecar", sys.argv[3]]))
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code,
             str(ROOT / "scripts/relocate-tagged-caches.py"), str(self.vault), str(self.sidecar)],
            env=self.env, capture_output=True, text=True, encoding="utf-8", timeout=3,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_live_mirror_root_rejects_destination(self):
        writer = sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO roots VALUES (?, ?, 1)", (str(self.sidecar), str(self.sidecar)))
        writer.commit()
        result = self.run_cli("--cache-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.sidecar.exists())
        self.assert_records()

    def test_strict_provider_read_distinguishes_missing_and_malformed(self):
        for db in (self.base / "missing.db", self.base / "malformed.db"):
            if db.name == "malformed.db":
                db.write_bytes(b"not SQLite")
            self.assertEqual(drive_mirror_root_paths(db), [])
            with self.assertRaises((OSError, sqlite3.Error)):
                drive_mirror_root_paths(db, strict=True)
        self.assertEqual(drive_mirror_root_paths(self.db, strict=True), [])

    def test_strict_provider_read_distinguishes_locked_config(self):
        writer = sqlite3.connect(self.db)
        self.addCleanup(writer.close)
        writer.execute("BEGIN EXCLUSIVE")
        self.assertEqual(drive_mirror_root_paths(self.db), [])
        with self.assertRaises(sqlite3.OperationalError):
            drive_mirror_root_paths(self.db, strict=True)

    def test_strict_provider_read_refuses_unknown_root_path(self):
        with sqlite3.connect(self.db) as con:
            con.execute("INSERT INTO roots VALUES ('', '', 1)")
        self.assertEqual(drive_mirror_root_paths(self.db), [])
        with self.assertRaises(ValueError):
            drive_mirror_root_paths(self.db, strict=True)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is not installed")
    def test_powershell_uses_the_same_safe_mode(self):
        result = self.run_cli("-CacheOnly", shell=shutil.which("pwsh"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_relocated()


if __name__ == "__main__":
    unittest.main()
