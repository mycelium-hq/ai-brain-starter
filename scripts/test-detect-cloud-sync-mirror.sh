#!/usr/bin/env bash
# Negative-control test for Drive "Mirror" root detection in the SHARED
# detect_cloud_sync (MYC-1130). A guard earns trust only by failing on the thing
# it catches: a Google Drive for Desktop Mirror root (sync_type=1) sits at a
# NATIVE path invisible to the path markers, so the DriveFS roots DB is the only
# signal. This asserts (1) detect_cloud_sync flags a vault under a Mirror root,
# (2) a sync_type=2 (stream) root is NOT Mirror-flagged, (3) a missing DB
# fail-opens to None, and (4) the REAL SINK -- the INSTALL GUARD
# (scripts/check-cloud-sync.py) -- inherits it end-to-end via the
# WORKTREE_SAFETY_DRIVEFS_DB test seam. Pure stdlib (sqlite3 module, no CLI dep).
# Run: bash scripts/test-detect-cloud-sync-mirror.sh
set -u
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
exec python3 - "$REPO_ROOT" <<'PY'
import os, sys, subprocess, sqlite3, tempfile
from pathlib import Path

repo = Path(sys.argv[1])
sys.path.insert(0, str(repo / "hooks"))
from _lib.worktree_safety import detect_cloud_sync

SCHEMA = (
    "CREATE TABLE roots (root_id INTEGER PRIMARY KEY, metadata BLOB, "
    "media_id TEXT NOT NULL, title TEXT NOT NULL, root_path TEXT NOT NULL, "
    "account_token TEXT NOT NULL, sync_type INTEGER NOT NULL, "
    "destination INTEGER NOT NULL, medium INTEGER NOT NULL, state INTEGER NOT NULL, "
    "one_shot BOOL NOT NULL, is_my_drive BOOL NOT NULL, doc_id TEXT NOT NULL, "
    "last_seen_absolute_path TEXT NOT NULL)"
)
INS = ("INSERT INTO roots (media_id,title,root_path,account_token,sync_type,"
       "destination,medium,state,one_shot,is_my_drive,doc_id,last_seen_absolute_path) "
       "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)")

fails = 0
def check(label, cond):
    global fails
    print(f"[mirror-test] {'PASS' if cond else 'FAIL'}  {label}")
    if not cond:
        fails += 1

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    mirror_root = tmp / "MirrorDrive"
    vault = mirror_root / "Brain"
    vault.mkdir(parents=True)
    stream_root = tmp / "StreamDrive"
    stream_vault = stream_root / "Brain"
    stream_vault.mkdir(parents=True)
    db = tmp / "drivefs_roots.db"
    con = sqlite3.connect(db)
    con.execute(SCHEMA)
    con.execute(INS, ("m", "t", str(mirror_root), "a", 1, 0, 0, 0, 0, 1, "d", str(mirror_root)))
    con.execute(INS, ("m2", "t2", str(stream_root), "a", 2, 0, 0, 0, 0, 1, "d2", str(stream_root)))
    con.commit()
    con.close()

    # A live DriveFS writer can keep newly committed roots in its WAL.
    wal_db = tmp / "live_drivefs_roots.db"
    writer = sqlite3.connect(wal_db)
    writer.execute(SCHEMA)
    writer.commit()
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute(INS, ("m", "t", str(mirror_root), "a", 1, 0, 0, 0, 0, 1, "d", str(mirror_root)))
    writer.commit()
    try:
        immutable = sqlite3.connect(wal_db.as_uri() + "?immutable=1", uri=True)
        try:
            check("immutable control misses root committed in WAL",
                  immutable.execute("SELECT * FROM roots").fetchall() == [])
        finally:
            immutable.close()
        check("detect_cloud_sync sees root committed in live WAL",
              detect_cloud_sync(vault, _drivefs_db=wal_db) == "Google Drive (Mirror)")
        wal_env = dict(os.environ, WORKTREE_SAFETY_DRIVEFS_DB=str(wal_db))
        wal_result = subprocess.run(
            [sys.executable, str(repo / "scripts" / "check-cloud-sync.py"),
             "--porcelain", str(vault)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=wal_env,
        )
        check("install guard sees root committed in live WAL",
              wal_result.returncode == 1 and wal_result.stdout.startswith("CLOUD_SYNC_RISK"))
    finally:
        writer.close()

    # 1. function: a vault under a sync_type=1 Mirror root -> flagged
    check("detect_cloud_sync flags Mirror vault",
          detect_cloud_sync(vault, _drivefs_db=db) == "Google Drive (Mirror)")
    # 2. sync_type=2 (stream) root -> NOT a Mirror finding
    check("sync_type=2 stream not Mirror-flagged",
          detect_cloud_sync(stream_vault, _drivefs_db=db) is None)
    # 3. fail-open: a missing DB -> None
    check("missing DB -> fail-open None",
          detect_cloud_sync(vault, _drivefs_db=tmp / "nope.db") is None)

    # 4. REAL SINK: the install guard (check-cloud-sync.py) inherits it via env
    guard = repo / "scripts" / "check-cloud-sync.py"
    env = dict(os.environ, WORKTREE_SAFETY_DRIVEFS_DB=str(db))
    out = subprocess.run([sys.executable, str(guard), "--porcelain", str(vault)],
                         capture_output=True, text=True, env=env).stdout.strip()
    check(f"install guard flags Mirror vault (got {out!r})", out.startswith("CLOUD_SYNC_RISK"))
    out2 = subprocess.run([sys.executable, str(guard), "--porcelain", str(stream_vault)],
                          capture_output=True, text=True, env=env).stdout.strip()
    check(f"install guard OK for stream root (got {out2!r})", out2.startswith("OK_LOCAL"))

    # 5. Drive's settings exist but can't be read (damaged, or a layout Google changed):
    #    the lenient reader still says "no mirrors", so the install guard must say it
    #    can't tell instead of calling a possibly mirrored folder local (tickets#8355).
    damaged = tmp / "damaged.db"
    damaged.write_bytes(b"not a database, just bytes " * 64)
    changed = tmp / "changed.db"
    con = sqlite3.connect(changed)
    con.execute("CREATE TABLE mirror_folders (path TEXT)")
    con.commit(); con.close()
    for label, settings in (("damaged", damaged), ("changed layout", changed)):
        check(f"lenient detect_cloud_sync still reads a {label} file as no mirrors",
              detect_cloud_sync(vault, _drivefs_db=settings) is None)
        r = subprocess.run([sys.executable, str(guard), "--porcelain", str(stream_vault)],
                           capture_output=True, text=True,
                           env=dict(os.environ, WORKTREE_SAFETY_DRIVEFS_DB=str(settings)))
        check(f"install guard can't tell with {label} Drive settings (got {r.returncode} {r.stdout.strip()!r})",
              r.returncode == 3 and r.stdout.startswith("UNVERIFIED:"))
    # 6. Google Drive isn't set up here (no Drive folder at all): local disk is the truth.
    r = subprocess.run([sys.executable, str(guard), "--porcelain", str(stream_vault)],
                       capture_output=True, text=True,
                       env=dict(os.environ, WORKTREE_SAFETY_DRIVEFS_DB=str(tmp / "no-drive" / "DriveFS" / "root_preference_sqlite.db")))
    check(f"install guard OK with no Drive folder (got {r.returncode} {r.stdout.strip()!r})",
          r.returncode == 0 and r.stdout.startswith("OK_LOCAL"))
    # 7. Drive's folder is there but its settings file isn't (signed out, or moved by an
    #    update): the cache helper already calls this unverifiable, so the guard must too.
    signed_out = tmp / "signed-out" / "DriveFS"
    signed_out.mkdir(parents=True)
    r = subprocess.run([sys.executable, str(guard), "--porcelain", str(stream_vault)],
                       capture_output=True, text=True,
                       env=dict(os.environ, WORKTREE_SAFETY_DRIVEFS_DB=str(signed_out / "root_preference_sqlite.db")))
    check(f"install guard can't tell with Drive's folder but no settings file (got {r.returncode} {r.stdout.strip()!r})",
          r.returncode == 3 and r.stdout.startswith("UNVERIFIED:"))

print("[mirror-test] PASS" if fails == 0 else f"[mirror-test] FAIL ({fails})")
sys.exit(0 if fails == 0 else 1)
PY
