#!/usr/bin/env python3
"""Controls for dev-build-reclaim (MYC-3727).

This script DELETES directories, so its controls are about what it REFUSES to
delete at least as much as what it reclaims. A reclaimer earns trust only by
preserving what it must never touch; every case below is a way this tool could
destroy real work.

  [0] idle worktree            -> node_modules/.venv/.next RECLAIMED (it works)
  [1] active worktree          -> nothing touched (in-flight work)
  [2] target/ without Cargo    -> PRESERVED (a source dir merely named "target")
  [3] target/ with Cargo.toml  -> RECLAIMED (real Rust output)
  [4] LIVE .session-lock       -> PRESERVED (a session is using it)
  [5] source + .git            -> never touched, ever
  [6] dry-run default          -> deletes NOTHING without --apply

Regressions this suite exists to keep closed (2026-08-05 — the disk still hit
2.3 GB free with the tool running green):

  [7] build-touched worktree   -> RECLAIMED (writing target/ must NOT read as an
                                  edit; the idle signal was contaminated by the
                                  very activity it was measuring)
  [8] edited-source worktree   -> PRESERVED (the [7] fix must not overreach)
  [9] pressure ladder          -> threshold tightens as free space falls
 [10] symlinked artifact       -> unlinked, and its TARGET never followed

Ported to the substrate with four controls the private original never had:

 [11] STALE .session-lock      -> does NOT protect (a crashed session must not
                                  shield a dead worktree's artifacts forever,
                                  which would defeat the 0-day pressure rung
                                  exactly when the disk is full)
 [12] proportional ladder      -> rungs scale with the VOLUME, so the tool is not
                                  calibrated to one machine's ~1 TB disk
 [13] truncated source walk    -> PRESERVED and REPORTED (a partial walk sees
                                  only a prefix of the source, so it can call an
                                  actively-edited worktree idle — an unmeasurable
                                  worktree must read as in-use, and say so)
 [18] process-probe cap        -> 120 s for this background job only (a 15 s
                                  cap overran under load, failed closed, and
                                  reclaimed nothing while the disk filled);
                                  hooks importing the module keep 15 s
 [20] roots                    -> without --dev-root, ~/dev, ~/code and
                                  ~/.codex/worktrees too (one machine filled
                                  ~/code while only ~/dev was ever looked at)
 [21] --auto-gc                -> the 30-minute check deletes nothing until
                                  its first report is a day old, and is a
                                  no-op on a disk with room
 [14] manifest honors the log-dir override (a test must never write into the
      operator's real audit trail, where a fixture is indistinguishable from a
      real reclaim)
 [19] grouping folder          -> each checkout inside it judged on its own (one
                                  active member must not shield idle siblings),
                                  and a git dependency in node_modules is never
                                  taken for a checkout
 [22] stale build variants     -> trimmed in a copy that is IN USE, pressure or
                                  not: a linked-binary variant not built in 24 h
                                  goes whole (binary, .d, .rcgu.o), each name's
                                  two newest stay whatever their age, libraries
                                  (and their loose objects) and build-script
                                  caches are never touched, an incremental
                                  cache's age is rustc's own session files, a
                                  symlinked target/ is never followed, a copy
                                  with a live process in it is preserved, the
                                  no-pressure path trims too, and --auto-gc
                                  banks the trim's own first-report day (one
                                  copy held 15 variants, 200 GB, 2026-11-14)

The shared Rust build folder (tickets#8205). `~/.cargo/config.toml` can point
every copy's builds at ONE folder with no checkout around it, which the walk
above never saw: its dry run said "nothing to trim" while that folder held
209 GB, 197 GB of it leftover debug objects inside variants the 24 h / two-newest
rule keeps:

 [23] standalone cargo targets -> a folder holding CACHEDIR.TAG and debug/deps
                                  under a root, or named by the cargo config,
                                  gets the variant trim in its debug/ only;
                                  release and triple profiles stay; a folder
                                  without the tag, a project folder and a symlink
                                  are never one; --dev-root names that root alone
 [24] its locks and its users  -> cargo's and the build wrapper's locks are held
                                  from the plan to the last delete, a build that
                                  holds one defers the trim, a process with a
                                  variant open or its cwd inside keeps it
 [25] leftover debug objects   -> a `<crate>-<hash>.*.rcgu.o` of a linked binary
                                  goes only when no Mach-O in deps/ or debug/ names
                                  it, nothing has it open and it is over 30 min
                                  old; libraries, build/, release and triple
                                  profiles are never touched; a debug map that
                                  cannot be read deletes nothing
 [26] a real binary            -> on macOS, a tiny rustc build: its leftovers go,
                                  its own objects stay, every object its debug
                                  map names still exists, and it still runs

Run: python3 scripts/test_dev_build_reclaim.py
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent
TOOL = SCRIPTS / "dev-build-reclaim.py"

# This suite walks a tree recursively (backdate) AND reads file content (the
# manifest), so it goes through the repo's shared cloud-safe primitive like every
# other recursive reader in the fleet — a dataless cloud placeholder must never
# be force-materialized just to run a test.
sys.path.insert(0, str(SCRIPTS.parent / "hooks"))
from _lib.safe_read import safe_read_text  # noqa: E402

FAILED: list[str] = []


def check(label: str, got, want) -> None:
    if got == want:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}: got {got!r}, want {want!r}")
        FAILED.append(label)


def ok(label: str, cond: bool) -> None:
    check(label, bool(cond), True)


def load_module():
    spec = importlib.util.spec_from_file_location("dev_build_reclaim", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mkwt(root: Path, name: str) -> Path:
    """Build a worktree tree. Backdate SEPARATELY and always last."""
    wt = root / name
    (wt / "src").mkdir(parents=True)
    (wt / ".git").mkdir()
    (wt / "src" / "main.ts").write_text("real source", encoding="utf-8")
    (wt / ".git" / "HEAD").write_text("gitdir: whatever", encoding="utf-8")
    (wt / "package.json").write_text("{}", encoding="utf-8")
    for art, child in (("node_modules", "pkg/i.js"), (".venv", "lib/p.py"),
                       (".next", "cache/c")):
        p = wt / art / Path(child).parent
        p.mkdir(parents=True)
        (wt / art / child).write_text("x", encoding="utf-8")
    return wt


def backdate(path: Path, days: float) -> None:
    """Age a whole worktree. Recursive by design: the tool measures idleness from
    the newest SOURCE entry (files and sub-dirs), not a fixed probe list, so
    aging only a couple of probes would leave real files reading as active.
    The root goes LAST — touching a child bumps its parent."""
    old = time.time() - days * 86400
    paths = sorted(path.rglob("*"), key=lambda p: -len(p.parts))
    for p in paths + [path]:
        try:
            os.utime(p, (old, old), follow_symlinks=False)
        except (OSError, NotImplementedError):
            pass


def run(root: Path, *args: str, log_dir: Path | None = None, env_extra: dict | None = None):
    # HOME is a throwaway folder: whatever the tool does, it never reads the real cargo
    # config or the real markers, so a bug in it cannot reach the machine's own build
    # folder (a mutation check once did, 2026-12-10).
    with tempfile.TemporaryDirectory() as home:
        env = {k: v for k, v in os.environ.items() if k not in ("ABS_DEV_ROOT", "CARGO_HOME")}
        env.update(HOME=home, USERPROFILE=home,
                   DEV_BUILD_RECLAIM_LOG_DIR=str(log_dir or (root / "_logs")), **(env_extra or {}))
        return subprocess.run(
            [sys.executable, str(TOOL), "--dev-root", str(root), *args],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)


# --- the shared Rust build folder (tickets#8205) ---------------------------------
MACHO_MAGIC = b"\xcf\xfa\xed\xfe"
HASH = "0123456789abcdef"
LEFTOVER_AGE_S = 2 * 3600          # well over the 30 minutes the tool waits


def cargo_target(root: Path, name: str = ".cargo-target-shared") -> Path:
    """What cargo leaves in a build folder with no checkout around it: CACHEDIR.TAG,
    debug/deps and its lock files; the build wrapper's lock sits at the top."""
    t = root / name
    (t / "debug" / "deps").mkdir(parents=True)
    (t / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n",
                                    encoding="utf-8")
    for lock in (".cargo-lock", ".cargo-build-lock", ".cargo-artifact-lock"):
        (t / "debug" / lock).touch()
    (t / ".dogfood-build.lock").touch()
    return t


def four_variants(deps: Path):
    """Four variants of one name, as (stale, kept) lists of files. Under the 24 h /
    two-newest rule the first two are stale. A variant is a binary and its .d, with
    no debug objects: those are [25]'s, and a plain file here is no Mach-O to read."""
    def one(hsh: str, hours_old: float) -> list:
        deps.mkdir(parents=True, exist_ok=True)
        stem = f"app_lib-{hsh * 16}"
        files = [deps / stem, deps / f"{stem}.d"]
        for f in files:
            f.write_bytes(b"x" * 1024)
        os.chmod(files[0], 0o755)
        old = time.time() - hours_old * 3600
        for f in files:
            os.utime(f, (old, old))
        return files
    return [one("a", 72), one("b", 48)], [one("c", 2), one("d", 0)]


def _flat(*groups):
    """Paths from nested lists of paths (a variant is a list of files)."""
    for g in groups:
        if isinstance(g, (list, tuple)):
            yield from _flat(*g)
        else:
            yield g


def all_exist(*groups) -> bool:
    return all(p.exists() for p in _flat(*groups))


def none_exist(*groups) -> bool:
    return not any(p.exists() for p in _flat(*groups))


def manifest_rows(logs: Path) -> list:
    rows: list = []
    for m in (sorted(logs.glob("build-reclaim-*.jsonl")) if logs.exists() else []):
        read = safe_read_text(m)
        rows += [json.loads(ln) for ln in (read.text or "").splitlines() if ln.strip()]
    return rows


def fake_nm(base: Path) -> str:
    """A PATH entry holding a `nm` that reads the fake Mach-O files below instead of
    a symbol table: each object path the file lists comes back as an OSO entry in
    `nm -ap`'s real layout, between ordinary symbol lines."""
    d = base / "fakebin"
    d.mkdir()
    script = d / "nm"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import fcntl, os, sys\n"
        "log = os.environ.get('NM_LOG')\n"
        "if log:   # note whether a build could take its lock right now: 'free' or 'locked'\n"
        "    d = os.path.dirname(sys.argv[-1])\n"
        "    d = os.path.dirname(d) if os.path.basename(d) == 'deps' else d\n"
        "    state = 'free'\n"
        "    fd = os.open(os.path.join(d, '.cargo-lock'), os.O_WRONLY)\n"
        "    try:\n"
        "        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "    except BlockingIOError:\n"
        "        state = 'locked'\n"
        "    os.close(fd)\n"
        "    open(log, 'a').write(state + '\\n')\n"
        "lines = open(sys.argv[-1], 'rb').read().split(b'\\n')\n"
        "if b'FAIL' in lines:\n"
        "    sys.exit(1)\n"
        "print('0000000100000000 T _main')\n"
        "for ln in lines[1:]:\n"
        "    if ln.strip():\n"
        "        print('0000000000000000 - 00 0001   OSO ' + ln.decode())\n"
        "print('0000000100000010 t _helper')\n", encoding="utf-8")
    os.chmod(script, 0o755)
    return str(d)


def with_path(entry: str) -> dict:
    return {"PATH": entry + os.pathsep + os.environ.get("PATH", "")}


def fake_macho(path: Path, names=(), fail: bool = False) -> Path:
    """A linked binary as far as the tool can tell: Mach-O magic, then the object
    paths its debug map names, one per line (`fail` makes the fake nm refuse it)."""
    body = MACHO_MAGIC + b"\n" + "\n".join(str(n) for n in names).encode() + b"\n"
    path.write_bytes(body + (b"FAIL\n" if fail else b""))
    os.chmod(path, 0o755)
    return path


def objects(deps: Path, crate: str, hsh: str, tags, age_s: float = LEFTOVER_AGE_S) -> list:
    out = []
    for tag in tags:
        deps.mkdir(parents=True, exist_ok=True)
        p = deps / f"{crate}-{hsh * 16}.{tag}.rcgu.o"
        p.write_bytes(b"o" * 2048)
        os.utime(p, (time.time() - age_s,) * 2)
        out.append(p)
    return out


def run_home(home: Path, *args: str, fakebin: str | None = None):
    """The tool as a user runs it (no --dev-root), with HOME in a temp dir so the
    real cargo config and the real dev roots are never read."""
    env = {k: v for k, v in os.environ.items() if k not in ("ABS_DEV_ROOT", "CARGO_HOME")}
    env.update(HOME=str(home), USERPROFILE=str(home),
               DEV_BUILD_RECLAIM_LOG_DIR=str(home / "_logs"))
    if fakebin:
        env.update(with_path(fakebin))
    return subprocess.run([sys.executable, str(TOOL), *args], capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=120)


def run_without_fcntl(root: Path, *args: str):
    """The tool on a platform that has no file locks (Windows): `import fcntl` fails."""
    with tempfile.TemporaryDirectory() as home:
        env = {k: v for k, v in os.environ.items() if k not in ("ABS_DEV_ROOT", "CARGO_HOME")}
        env.update(HOME=home, USERPROFILE=home, DEV_BUILD_RECLAIM_LOG_DIR=str(root / "_logs"))
        stub = ("import runpy, sys; sys.modules['fcntl'] = None; sys.argv = sys.argv[1:]; "
                "runpy.run_path(sys.argv[0], run_name='__main__')")
        return subprocess.run([sys.executable, "-c", stub, str(TOOL), "--dev-root", str(root), *args],
                              capture_output=True, text=True, encoding="utf-8", env=env,
                              timeout=120)


def standalone_controls(mod) -> None:  # noqa: C901
    import fcntl

    # ---- [23] a build folder with no checkout around it gets the variant trim ----
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        # Release and triple profiles hold the same shape of old variant, and stay.
        rel_stale, rel_keep = four_variants(t / "release" / "deps")
        tri_stale, tri_keep = four_variants(t / "aarch64-apple-darwin" / "debug" / "deps")
        r = run(root, "--min-idle-days", "9999")                       # dry-run
        ok("[23] the dry run names the build folder", ".cargo-target-shared" in r.stdout)
        ok("[23] and what it would trim", "WOULD TRIM: 2 stale" in r.stdout)
        ok("[23] and deletes nothing", all_exist(stale, keep))
        r = run(root, "--apply", "--min-idle-days", "9999")
        ok("[23] --apply trims the variants not built in 24 h", none_exist(stale))
        ok("[23] the recent and the newest variants stay", all_exist(keep))
        ok("[23] release and triple profiles are left alone",
           all_exist(rel_stale, rel_keep, tri_stale, tri_keep))
        ok("[23] the apply is reported", "TRIMMED: 2 stale" in r.stdout)
        check("[23] every trimmed variant is in the manifest",
              [x.get("kind") for x in manifest_rows(root / "_logs")].count("stale-build-variant"), 2)
        r = run(root, "--json", "--min-idle-days", "9999")
        check("[23] a second run finds nothing", json.loads(r.stdout)["trim"]["variants"], 0)

    # What is NOT a build folder: each would lose its stale variants if it were.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as td2:
        root = Path(td)
        untagged = root / "untagged"                    # debug/deps, but no CACHEDIR.TAG
        u = four_variants(untagged / "debug" / "deps")
        project = cargo_target(root, "project-folder")  # tagged, but it is a project
        (project / "Cargo.toml").write_text("[package]", encoding="utf-8")
        p = four_variants(project / "debug" / "deps")
        repo = cargo_target(root, "repo-folder")
        (repo / ".git").mkdir()
        g = four_variants(repo / "debug" / "deps")
        real = cargo_target(Path(td2), "real-target")   # a real one, outside the root
        lk = four_variants(real / "debug" / "deps")
        try:
            (root / "linked-target").symlink_to(real, target_is_directory=True)
            linked = True
        except (OSError, NotImplementedError):
            linked = False
        try:                       # tagged, but its debug/deps is a link out of the folder
            ld_target = cargo_target(root, "linked-deps")
            shutil.rmtree(ld_target / "debug" / "deps")
            outside = Path(td2) / "outside-deps"
            ld = four_variants(outside)
            (ld_target / "debug" / "deps").symlink_to(outside, target_is_directory=True)
            linked_deps = True
        except (OSError, NotImplementedError):
            linked_deps = False
        run(root, "--apply", "--min-idle-days", "9999")
        if linked_deps:
            ok("[23] a build folder whose debug/deps is a link is not followed", all_exist(*ld))
        ok("[23] a folder without cargo's CACHEDIR.TAG is not a build folder", all_exist(*u))
        ok("[23] a project folder (Cargo.toml) is never one", all_exist(*p))
        ok("[23] nor is a checkout (.git)", all_exist(*g))
        if linked:
            ok("[23] a symlink to a build folder is never followed", all_exist(*lk))
        else:
            print("  skip [23] symlinks unavailable on this platform")

    # The cargo config's target-dir: a build folder outside every root.
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        (home / ".cargo").mkdir()
        conf = home / ".cargo" / "config.toml"
        other = home / "unrelated-root"
        other.mkdir()
        t = cargo_target(home / "elsewhere", "cfg-target")
        stale, keep = four_variants(t / "debug" / "deps")
        conf.write_text(f'[build]\ntarget-dir = "{t}"\n', encoding="utf-8")
        run_home(home, "--apply", "--min-idle-days", "9999", "--dev-root", str(other))
        ok("[23] --dev-root names that root alone: the cargo config is not read",
           all_exist(stale, keep))
        r = run_home(home, "--min-idle-days", "9999")
        ok("[23] without --dev-root the config's target-dir is in the plan",
           "cfg-target" in r.stdout and "WOULD TRIM: 2 stale" in r.stdout
           and all_exist(stale, keep))
        run_home(home, "--apply", "--min-idle-days", "9999")
        ok("[23] and is trimmed", none_exist(stale) and all_exist(keep))

        # A relative path reads from the folder above .cargo, as cargo reads it; quotes
        # and comments and other tables around the key do not matter.
        stale, keep = four_variants(t / "debug" / "deps")
        conf.write_text('# target-dir = "/never/this"\n[net]\nretry = 3\n\n[build]\njobs = 4\n'
                        "target-dir = 'elsewhere/cfg-target'   # shared by every copy\n",
                        encoding="utf-8")
        run_home(home, "--apply", "--min-idle-days", "9999")
        ok("[23] a relative target-dir in single quotes is read from above .cargo",
           none_exist(stale) and all_exist(keep))

        # No config, a config without the key, or a folder that is no build folder.
        stale, keep = four_variants(t / "debug" / "deps")
        for text in ("", "[net]\nretry = 3\n", f'[build]\ntarget-dir = "{home / "nowhere"}"\n'):
            conf.write_text(text, encoding="utf-8")
            r = run_home(home, "--apply", "--min-idle-days", "9999")
            ok("[23] a config that names no build folder trims nothing", all_exist(stale, keep)
               and r.returncode == 0)
        conf.unlink()
        r = run_home(home, "--apply", "--min-idle-days", "9999")
        ok("[23] no cargo config at all is fine", all_exist(stale, keep) and r.returncode == 0)

        # A dotfile manager's link at ~/.cargo/config.toml is followed to the real file.
        (home / "dotfiles").mkdir()
        (home / "dotfiles" / "cargo.toml").write_text(f'[build]\ntarget-dir = "{t}"\n',
                                                      encoding="utf-8")
        try:
            conf.symlink_to(home / "dotfiles" / "cargo.toml")
            r = run_home(home, "--min-idle-days", "9999")
            ok("[23] a cargo config that is a link to the real one is read",
               "cfg-target" in r.stdout and "WOULD TRIM: 2 stale" in r.stdout)
            conf.unlink()
        except (OSError, NotImplementedError):
            print("  skip [23] symlinked cargo config: symlinks unavailable on this platform")

        # A configured folder that sits inside a scanned root is planned once.
        (home / "code").mkdir()
        inside = cargo_target(home / "code")
        stale2, _ = four_variants(inside / "debug" / "deps")
        conf.write_text(f'[build]\ntarget-dir = "{inside}"\n', encoding="utf-8")
        r = run_home(home, "--min-idle-days", "9999")
        check("[23] a configured folder inside a scanned root is planned once",
              r.stdout.count("WOULD TRIM: 2 stale"), 1)

    # ---- [24] the locks, and the processes using the folder ----------------------
    ns = mod.argparse.Namespace(apply=True, apply_trim=True, auto_gc=False, json=True)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        env = {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}

        def trim_now() -> dict:
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(mod, "BUILD_LOCK_WAIT_S", 0.3), \
                 contextlib.redirect_stdout(io.StringIO()):
                return mod.trim(ns, root, time.time())

        for lock in (t / "debug" / ".cargo-lock", t / "debug" / ".cargo-build-lock",
                     t / "debug" / ".cargo-artifact-lock", t / ".dogfood-build.lock"):
            with open(lock, "ab") as holder:
                fcntl.flock(holder, fcntl.LOCK_EX)         # a build is running
                res = trim_now()
            ok(f"[24] a build holding {lock.name} defers the trim", all_exist(stale, keep))
            ok(f"[24] and the deferral names {lock.name}",
               any(lock.name in s for s in res["skipped"]))
        trim_now()
        ok("[24] once the locks are free the trim runs", none_exist(stale) and all_exist(keep))

    # Both locks are held at every delete, not just while planning.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        seen: list = []
        real_unlink = Path.unlink

        def spy(self, *a, **k):
            blocked = []
            for lock in (t / "debug" / ".cargo-lock", t / ".dogfood-build.lock"):
                with open(lock, "ab") as probe:
                    try:
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        blocked.append(False)
                    except BlockingIOError:
                        blocked.append(True)
            seen.append(all(blocked))
            return real_unlink(self, *a, **k)

        with mock.patch.dict(os.environ, {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}), \
             mock.patch.object(Path, "unlink", spy), contextlib.redirect_stdout(io.StringIO()):
            mod.trim(ns, root, time.time())
        ok("[24] the trim deleted the stale variants", none_exist(stale))
        ok("[24] cargo's lock and the wrapper's lock are held at every delete",
           bool(seen) and all(seen))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        with open(stale[0][0], "ab"):                     # a process has the binary open
            run(root, "--apply", "--min-idle-days", "9999")
        ok("[24] a variant a process has open is kept", all_exist(stale[0]))
        ok("[24] the other stale variant is trimmed", none_exist(stale[1]))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                                   cwd=str(t))
        try:
            time.sleep(0.5)
            r = run(root, "--apply", "--min-idle-days", "9999")
        finally:
            sleeper.kill()
            sleeper.wait()
        ok("[24] a build folder with a process inside it keeps its stale variants",
           all_exist(stale, keep))
        ok("[24] and that is reported", "preserved" in r.stdout)

    # ---- [25] leftover debug objects --------------------------------------------
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root, ".cargo-target-objects")
        debug = t / "debug"
        deps = debug / "deps"
        # a linked binary naming two of its five objects: the other three are leftovers
        a = objects(deps, "bin_a", "1", ["c0", "c1", "c2", "c3", "c4"])
        fake_macho(deps / f"bin_a-{'1' * 16}", [a[0], a[1]])
        # an old leftover goes, a fresh one stays although no binary names it yet (a build
        # may be linking it right now)
        b_old = objects(deps, "bin_b", "2", ["c0"])
        b_new = objects(deps, "bin_b", "2", ["c9"], age_s=300)
        b_named = objects(deps, "bin_b", "2", ["c1"])
        fake_macho(deps / f"bin_b-{'2' * 16}", [b_named[0]])
        # an object a process has open stays, its unnamed sibling goes
        c = objects(deps, "bin_c", "3", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_c-{'3' * 16}", [c[0]])
        # the uplifted binary in debug/ names an object the deps/ binary does not
        d = objects(deps, "bin_d", "4", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_d-{'4' * 16}", [d[1]])
        fake_macho(debug / "bin_d", [d[0]])
        # a debug map spelled through another path still names the object
        e = objects(deps, "bin_e", "5", ["c0", "c1"])
        fake_macho(deps / f"bin_e-{'5' * 16}", ["/via/a/link/deps/" + e[0].name])
        # a library's loose objects and archives are never touched, named or not
        lib = objects(deps, "lib_x", "6", ["c0", "c1"])
        lib_files = [deps / f"liblib_x-{'6' * 16}.rlib", deps / f"liblib_x-{'6' * 16}.rmeta",
                     deps / f"liblib_x-{'6' * 16}.dylib", deps / f"lib_x-{'6' * 16}.d"]
        for f in lib_files:
            f.write_bytes(b"l")
            os.utime(f, (time.time() - LEFTOVER_AGE_S,) * 2)
        # a binary with no debug map (stripped, or no Mach-O at all) proves nothing of its
        # group: its objects stay
        f_objs = objects(deps, "bin_f", "7", ["c0"])
        (deps / f"bin_f-{'7' * 16}").write_bytes(b"#!/bin/sh\n")
        os.chmod(deps / f"bin_f-{'7' * 16}", 0o755)
        # names that are not `<crate>-<16 hex>.*.rcgu.o`
        odd = [deps / "stray.rcgu.o", deps / "bin_a-short.c0.rcgu.o"]
        for f in odd:
            f.write_bytes(b"o")
            os.utime(f, (time.time() - LEFTOVER_AGE_S,) * 2)
        # build/, release and triple profiles, each with an unnamed old object of its own
        scope: list = []
        for sub in (debug / "build" / f"pkg-{'8' * 16}", t / "release" / "deps",
                    t / "aarch64-apple-darwin" / "debug" / "deps"):
            scope += objects(sub, "bin_g", "8", ["c0"])
            fake_macho(sub / f"bin_g-{'8' * 16}", [])
        # a stale variant whose binary names only one of its two objects: the variant trim
        # takes it whole, and the object trim must not count the other one again
        x_old = objects(deps, "bin_x", "a", ["c0", "c1"], age_s=72 * 3600)
        x_exe = fake_macho(deps / f"bin_x-{'a' * 16}", x_old[:1])
        os.utime(x_exe, (time.time() - 72 * 3600,) * 2)
        for h, hours in (("b", 1), ("c", 0)):
            ex = fake_macho(deps / f"bin_x-{h * 16}", [])
            os.utime(ex, (time.time() - hours * 3600,) * 2)

        gone_after = a[2:] + b_old + [c[2], d[2], e[1]]
        kept_after = (a[:2] + b_new + b_named + c[:2] + d[:2] + [e[0]] + lib + lib_files
                      + f_objs + odd + scope)
        envx = with_path(nm_dir)

        with open(c[1], "ab"):                            # a process has this object open
            r = run(root, "--json", "--min-idle-days", "9999", env_extra=envx)
            summary = json.loads(r.stdout)["trim"]
            check("[25] the dry run counts the leftover objects (not the stale variant's)",
                  summary.get("objects"), len(gone_after))
            check("[25] and the stale variant once", summary["variants"], 1)
            ok("[25] and deletes nothing", all_exist(gone_after, kept_after, x_old))
            r = run(root, "--min-idle-days", "9999", env_extra=envx)
            ok("[25] the text plan names the build folder and the objects",
               ".cargo-target-objects" in r.stdout
               and f"WOULD TRIM: {len(gone_after)} leftover debug object" in r.stdout)
            r = run(root, "--apply", "--min-idle-days", "9999", env_extra=envx)
        ok("[25] objects no binary names are deleted", none_exist(gone_after))
        ok("[25] objects a binary names stay: its own, the uplifted one's, one spelled "
           "through another path", all_exist(a[:2], d[:2], [e[0]], [c[0]]))
        ok("[25] a fresh object no binary names yet stays", all_exist(b_new))
        ok("[25] and the old one beside it that no binary names goes", none_exist(b_old))
        ok("[25] an object a process has open stays", all_exist([c[1]]))
        ok("[25] a library's objects and archives stay", all_exist(lib, lib_files))
        ok("[25] a group whose binary has no debug map stays", all_exist(f_objs))
        ok("[25] names outside `<crate>-<hash>.*.rcgu.o` stay", all_exist(odd))
        ok("[25] build/, release and triple profiles stay", all_exist(scope))
        ok("[25] the stale variant went whole, through the variant trim", none_exist(x_old)
           and not x_exe.exists())
        ok("[25] the apply is reported",
           f"TRIMMED: {len(gone_after)} leftover debug object" in r.stdout)
        rows = [x for x in manifest_rows(root / "_logs")
                if x.get("kind") == "unreferenced-debug-objects"]
        check("[25] the manifest says how many objects went", sum(x.get("count", 0) for x in rows),
              len(gone_after))
        ok("[25] and where and how big", bool(rows) and all(
            Path(x.get("worktree", "")).resolve() == t.resolve() and "size_mb" in x for x in rows))
        check("[25] and which", sorted(n for x in rows for n in x.get("names", [])),
              sorted(p.name for p in gone_after))
        r = run(root, "--json", "--min-idle-days", "9999", env_extra=envx)
        check("[25] a second run finds only the object that was open",
              json.loads(r.stdout)["trim"]["objects"], 1)
        run(root, "--apply", "--min-idle-days", "9999", env_extra=envx)
        ok("[25] and takes it once nothing has it open", none_exist([c[1]]))

    # A debug map that cannot be read proves nothing, so nothing goes.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        # the binary in deps/ reads fine and names one object; its uplifted copy cannot be
        # read, and may name another: so the unnamed third one must not go either
        h = objects(deps, "bin_h", "9", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_h-{'9' * 16}", [h[1]])
        fake_macho(t / "debug" / "bin_h", [h[0]], fail=True)
        r = run(root, "--apply", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
        ok("[25] a debug map that cannot be read deletes nothing", all_exist(h))
        ok("[25] and says so", "debug map" in r.stdout and "preserved" in r.stdout)

    # The locks are held at every object delete, too.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        k = objects(deps, "bin_k", "e", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_k-{'e' * 16}", [k[0]])
        seen = []
        real_unlink = Path.unlink

        def spy2(self, *a, **kw):
            blocked = []
            for lock in (t / "debug" / ".cargo-lock", t / ".dogfood-build.lock"):
                with open(lock, "ab") as probe:
                    try:
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        blocked.append(False)
                    except BlockingIOError:
                        blocked.append(True)
            seen.append(all(blocked))
            return real_unlink(self, *a, **kw)

        with mock.patch.dict(os.environ, dict(with_path(nm_dir),
                                              DEV_BUILD_RECLAIM_LOG_DIR=str(root / "_logs"))), \
             mock.patch.object(Path, "unlink", spy2), contextlib.redirect_stdout(io.StringIO()):
            mod.trim(ns, root, time.time())
        ok("[25] the leftovers went and the named object stayed",
           none_exist(k[1:]) and all_exist(k[:1]))
        ok("[25] cargo's lock and the wrapper's lock are held at every object delete",
           len(seen) >= 2 and all(seen))

    # --auto-gc, as the 30-minute check runs it: the first run that finds leftover objects
    # (and nothing else) only reports and banks its day; once that day is old it trims.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        home = Path(td)
        nm_dir = fake_nm(Path(tb))
        (home / "code").mkdir()
        t = cargo_target(home / "code")
        deps = t / "debug" / "deps"
        q = objects(deps, "bin_q", "c", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_q-{'c' * 16}", [q[0]])
        r = run_home(home, "--auto-gc", "--min-idle-days", "9999", fakebin=nm_dir)
        ok("[25] --auto-gc reports the leftover objects on its first run",
           "WOULD TRIM: 2 leftover debug object" in r.stdout)
        ok("[25] and deletes nothing that day", all_exist(q))
        marker = home / ".claude" / ".build-trim-first-report"
        ok("[25] and banks the day", marker.exists())
        if marker.exists():
            os.utime(marker, (time.time() - 2 * 86400,) * 2)
        r = run_home(home, "--auto-gc", "--min-idle-days", "9999", fakebin=nm_dir)
        ok("[25] a day later it trims them", none_exist(q[1:]) and all_exist(q[:1])
           and "TRIMMED: 2 leftover debug object" in r.stdout)

    # The delete re-checks each object itself: whatever the plan said, a file touched since,
    # or no plain file any more, is left alone.
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        old_o = objects(d, "bin_r", "d", ["c0"])[0]
        fresh_o = objects(d, "bin_r", "d", ["c1"], age_s=60)[0]
        precious = d / "precious.txt"
        precious.write_text("keep me", encoding="utf-8")
        link_o = d / f"bin_r-{'d' * 16}.c2.rcgu.o"
        gone_o = d / f"bin_r-{'d' * 16}.c3.rcgu.o"          # removed by someone since the plan
        try:
            link_o.symlink_to(precious)
            os.utime(link_o, (time.time() - LEFTOVER_AGE_S,) * 2, follow_symlinks=False)
            can_link = True
        except (OSError, NotImplementedError):
            can_link = False
        removed, errors = mod._remove_objects([old_o, fresh_o, link_o, gone_o])
        ok("[25] the delete re-checks: an old plain file goes",
           removed == [old_o] and not old_o.exists())
        ok("[25] an object touched since the plan stays", fresh_o.exists())
        ok("[25] an object already gone is no error", errors == [])
        if can_link:
            ok("[25] a link is neither removed nor followed",
               link_o.is_symlink() and precious.exists())

    # What is open is read from lsof; when it cannot say, nothing goes.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        stale, keep = four_variants(deps)
        m = objects(deps, "bin_m", "f", ["c0", "c1"])
        fake_macho(deps / f"bin_m-{'f' * 16}", [m[0]])
        # `busy` lists the folder this process holds open (lsof is only trusted once it shows
        # that), a file a process holds and a stranger's, and exits 1 as lsof does on a partly
        # unreadable table; `cut` is a listing that never mentions this process, and `other`
        # one where only another process has the folder open.
        here = t.resolve()
        for name, body in (("silent", "#!/bin/sh\nexit 1\n"),
                           ("busy", "#!/bin/sh\nprintf "
                                    "'p%s\\nn%s\\nn%s/debug/deps/held\\nn/elsewhere/f\\n' "
                                    f"\"$PPID\" '{here}' '{here}'\nexit 1\n"),
                           ("other", f"#!/bin/sh\nprintf 'p1\\nn%s\\n' '{here}'\n"),
                           ("cut", "#!/bin/sh\nprintf 'p1\\nn/elsewhere/f\\n'\n")):
            (Path(tb) / name).mkdir()
            (Path(tb) / name / "lsof").write_text(body, encoding="utf-8")
            os.chmod(Path(tb) / name / "lsof", 0o755)
        with mock.patch.dict(os.environ, with_path(str(Path(tb) / "silent"))):
            ok("[25] a process list that cannot be read is no answer",
               mod.open_files_under(t) is None)
        with mock.patch.dict(os.environ, with_path(str(Path(tb) / "busy"))):
            check("[25] what is open under the folder is listed, with the folders above it",
                  mod.open_files_under(t), {"debug/deps/held", "debug/deps", "debug"})
        with mock.patch.dict(os.environ, with_path(str(Path(tb) / "other"))):
            ok("[28] a listing that shows the folder open in another process only is no answer",
               mod.open_files_under(t) is None)
        with mock.patch.dict(os.environ, with_path(str(Path(tb) / "cut"))):
            ok("[28] a listing that never shows this process's own open folder is cut short, "
               "so no answer", mod.open_files_under(t) is None)
            env = {"PATH": os.pathsep.join([str(Path(tb) / "cut"), nm_dir, os.environ["PATH"]]),
                   "DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
                res = mod.trim(ns, root, time.time())
            ok("[28] and then nothing in the folder is deleted", all_exist(stale, keep, m))
            ok("[28] and that is reported", any("preserved" in s for s in res["skipped"]))
        env = dict(with_path(nm_dir), DEV_BUILD_RECLAIM_LOG_DIR=str(root / "_logs"))
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(mod, "open_files_under", lambda target: None), \
             contextlib.redirect_stdout(io.StringIO()):
            res = mod.trim(ns, root, time.time())
        ok("[25] without a list of open files nothing is deleted", all_exist(stale, keep, m))
        ok("[25] and that is reported", any("preserved" in s for s in res["skipped"]))

    # A debug map names a plain object by its path and an archive member as `lib.rlib(m.o)`,
    # and a folder name with a bracket in it does not confuse which is which.
    with tempfile.TemporaryDirectory() as tb:
        nm_dir = fake_nm(Path(tb))
        mapped = fake_macho(Path(tb) / "mapped", ["/a (b)/deps/libx-1.rlib(m.o)", "/p/deps/q.rcgu.o"])
        with mock.patch.dict(os.environ, with_path(nm_dir)):
            check("[25] a debug map names plain objects and archive members by base name",
                  mod.oso_names(mapped), {"m.o", "q.rcgu.o"})

    # A hung nm is cut off and counts as a debug map that cannot be read.
    with tempfile.TemporaryDirectory() as tb:
        (Path(tb) / "slow").mkdir()
        (Path(tb) / "slow" / "nm").write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
        os.chmod(Path(tb) / "slow" / "nm", 0o755)
        victim = fake_macho(Path(tb) / "victim")
        began = time.time()
        with mock.patch.dict(os.environ, with_path(str(Path(tb) / "slow"))), \
             mock.patch.object(mod, "NM_TIMEOUT_S", 1):
            try:
                mod.oso_names(victim)
                cut = False
            except OSError:
                cut = True
        ok("[25] a hung nm is cut off and counts as unreadable", cut and time.time() - began < 20)

    # ---- [27] a stale variant that a binary still names --------------------------
    # Cargo uplifts the latest build of a name to debug/<name>, as a copy or a hard link, and
    # that file's debug map names the variant's objects: deleting the variant would leave the
    # binary people run without file and line numbers.
    def stale_named(deps: Path, crate: str, hsh: str) -> list:
        """The oldest of a name's three variants (72 h; the other two are its newest two, so
        it is stale): its binary and the two objects its debug map names."""
        objs = objects(deps, crate, hsh, ["c0", "c1"], age_s=72 * 3600)
        exe = fake_macho(deps / f"{crate}-{hsh * 16}", objs)
        os.utime(exe, (time.time() - 72 * 3600,) * 2)
        for h, hours in (("e", 1), ("f", 0)):
            newer = fake_macho(deps / f"{crate}-{h * 16}", [])
            os.utime(newer, (time.time() - hours * 3600,) * 2)
        return [exe] + objs

    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root, ".cargo-target-uplift")
        copied = stale_named(t / "debug" / "deps", "up_copy", "a")
        fake_macho(t / "debug" / "up_copy", copied[1:2])      # the uplifted copy names one
        hard = stale_named(t / "debug" / "deps", "up_link", "b")
        try:
            os.link(hard[0], t / "debug" / "up_link")         # the uplift, as a hard link
            linked = True
        except (OSError, NotImplementedError):
            linked = False
        loose = stale_named(t / "debug" / "deps", "up_none", "c")     # nothing uplifted
        r = run(root, "--json", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
        check("[27] the plan holds only the variants no other binary names",
              json.loads(r.stdout)["trim"]["variants"], 1 if linked else 2)
        ok("[27] and the dry run deletes nothing", all_exist(copied, hard, loose))
        run(root, "--apply", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
        ok("[27] a stale variant the uplifted copy names stays whole", all_exist(copied))
        if linked:
            ok("[27] and so does one the uplifted hard link names", all_exist(hard))
        ok("[27] a stale variant nothing else names goes whole", none_exist(loose))

    # Not knowing is not a reason to delete: with a debug map unreadable, a stale variant that
    # holds objects stays (a plain one, with nothing to prove, still goes).
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        held = stale_named(t / "debug" / "deps", "up_bad", "a")
        fake_macho(t / "debug" / "up_bad", [], fail=True)     # its uplifted copy cannot be read
        plain, _ = four_variants(t / "debug" / "deps")
        r = run(root, "--apply", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
        ok("[27] a stale variant with objects stays while a debug map cannot be read",
           all_exist(held))
        ok("[27] and that is reported", "debug map" in r.stdout and "preserved" in r.stdout)
        ok("[27] a stale variant with no objects needs no proof and still goes", none_exist(plain))

    # ---- [28] open files are seen whatever case the folder is named in --------------
    # APFS ignores case and lsof prints the case on disk: a folder reached through another
    # spelling must not make every open file look like a stranger's.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        shout = root.with_name(root.name.upper())
        if shout != root and shout.exists():
            nm_dir = fake_nm(Path(tb))
            t = cargo_target(root)
            deps = t / "debug" / "deps"
            s = objects(deps, "Bin_S", "1", ["c0", "c1", "c2"])      # capitals: both sides fold
            fake_macho(deps / f"Bin_S-{'1' * 16}", [s[0]])
            with open(s[1], "ab"):                            # a process has this one open
                run(shout, "--apply", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
            ok("[28] an object a process has open stays when the folder is named in another "
               "case", all_exist(s[:2]))
            ok("[28] and the unnamed one beside it, which nothing has open, goes",
               none_exist([s[2]]))
        else:
            print("  skip [28] case: this volume tells names apart by case")

    # ---- [29] the build locks: never waited on while holding another, never taken idly --
    # A build takes cargo's locks in its own order, so the trim must not sit on one lock while
    # it waits for another: that stalls the build until the trim gives up.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        got: list = []
        free_meanwhile: set = set()

        def want_locks() -> None:
            with mod.build_locks(t) as blocked:
                got.append(blocked)

        with open(t / "debug" / ".cargo-artifact-lock", "ab") as holder, \
             mock.patch.object(mod, "BUILD_LOCK_WAIT_S", 2.5):
            fcntl.flock(holder, fcntl.LOCK_EX)                 # a build is running
            waiter = threading.Thread(target=want_locks)
            waiter.start()
            time.sleep(0.5)                                    # the trim is waiting for it now
            for lock in (t / ".dogfood-build.lock", t / "debug" / ".cargo-lock",
                         t / "debug" / ".cargo-build-lock"):
                for _ in range(20):
                    with open(lock, "ab") as probe:
                        try:
                            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            free_meanwhile.add(lock.name)
                            break
                        except BlockingIOError:
                            pass
                    time.sleep(0.02)
            waiter.join()
        check("[29] while it waits for one lock, a build can take each of the others",
              len(free_meanwhile), 3)
        check("[29] and the lock that was never free is the one named", got,
              ["debug/.cargo-artifact-lock"])

    # A running build makes a trim that has nothing to do wait for nothing.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        for f in _flat(stale):
            f.unlink()
        with open(t / "debug" / ".cargo-lock", "ab") as holder, \
             mock.patch.dict(os.environ, {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}), \
             mock.patch.object(mod, "BUILD_LOCK_WAIT_S", 5.0), \
             contextlib.redirect_stdout(io.StringIO()):
            fcntl.flock(holder, fcntl.LOCK_EX)                 # a build is running
            began = time.time()
            res = mod.trim(ns, root, time.time())
            waited = time.time() - began
        ok("[29] a trim with nothing to do does not wait for a running build", waited < 2.0)
        check("[29] and reports no build in its way", res["skipped"], [])

    # ---- [30] the manifest is open before anything is deleted ------------------------
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        stale, keep = four_variants(deps)
        z = objects(deps, "bin_z", "1", ["c0", "c1"])
        fake_macho(deps / f"bin_z-{'1' * 16}", [z[0]])
        not_a_folder = root / "the-log-folder-is-a-file"
        not_a_folder.write_text("x", encoding="utf-8")
        r = run(root, "--apply", "--min-idle-days", "9999", log_dir=not_a_folder,
                env_extra=with_path(nm_dir))
        ok("[30] a manifest that cannot be written deletes nothing", all_exist(stale, keep, z))
        ok("[30] and that is reported", "manifest" in r.stdout and "preserved" in r.stdout
           and r.returncode == 0)
        run(root, "--apply", "--min-idle-days", "9999", env_extra=with_path(nm_dir))
        ok("[30] with a manifest the same run deletes", none_exist(stale, z[1:])
           and all_exist(keep, z[:1]))

    # ---- [31] binaries are read while builds run, and only what changed under the locks --
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        n = objects(deps, "bin_n", "2", ["c0", "c1", "c2"])
        fake_macho(deps / f"bin_n-{'2' * 16}", [n[0]])
        fake_macho(t / "debug" / "bin_n", [n[0]])                # the uplifted copy
        nm_log = root / "nm.log"
        run(root, "--apply", "--min-idle-days", "9999",
            env_extra=dict(with_path(nm_dir), NM_LOG=str(nm_log)))
        ok("[31] the leftovers went", none_exist(n[1:]) and all_exist(n[:1]))
        check("[31] each binary was read once, while a build could take the locks",
              (safe_read_text(nm_log).text or "").split(), ["free", "free"])

    # A build that finishes while the plan is being made is seen before anything is deleted.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as tb:
        root = Path(td)
        nm_dir = fake_nm(Path(tb))
        t = cargo_target(root)
        deps = t / "debug" / "deps"
        v = objects(deps, "bin_v", "3", ["c0", "c1", "c2"])
        exe = fake_macho(deps / f"bin_v-{'3' * 16}", [v[0]])
        lsof_dir = Path(tb) / "building"
        lsof_dir.mkdir()
        (lsof_dir / "lsof").write_text(
            "#!/bin/sh\n"
            f"if [ ! -e '{root}/looked' ]; then : > '{root}/looked'; echo '{v[1]}' >> '{exe}'; fi\n"
            f"printf 'p%s\\nn%s\\n' \"$PPID\" '{t.resolve()}'\n", encoding="utf-8")
        os.chmod(lsof_dir / "lsof", 0o755)       # the first look: a build links, naming one more
        run(root, "--apply", "--min-idle-days", "9999",
            env_extra={"PATH": os.pathsep.join([str(lsof_dir), nm_dir, os.environ["PATH"]])})
        ok("[31] an object the binary came to name meanwhile stays, with the one it named before",
           all_exist(v[:2]))
        ok("[31] and the one still unnamed goes", none_exist(v[2:]))

    # ---- [32] no file locks on this platform: nothing is trimmed, and it says so --------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        t = cargo_target(root)
        stale, keep = four_variants(t / "debug" / "deps")
        r = run_without_fcntl(root, "--apply", "--min-idle-days", "9999")
        ok("[32] without file locks the shared folder is left alone", all_exist(stale, keep)
           and r.returncode == 0)
        ok("[32] and that is reported", "preserved" in r.stdout)

    # ---- [26] a real binary, on macOS --------------------------------------------
    if sys.platform == "darwin" and shutil.which("rustc") and shutil.which("nm"):
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as ts:
            root = Path(td)
            t = cargo_target(root, ".cargo-target-real")
            deps = t / "debug" / "deps"
            src = Path(ts) / "tiny.rs"
            src.write_text("mod a { pub fn f(x: u32) -> u32 { x + 1 } }\n"
                           "mod b { pub fn g(x: u32) -> u32 { x * 2 } }\n"
                           "fn main() { println!(\"{}\", b::g(a::f(1))); }\n", encoding="utf-8")
            built = subprocess.run(
                ["rustc", "--edition", "2021", "-g", "-C", "codegen-units=4",
                 "-C", "split-debuginfo=unpacked", "--crate-name", "tiny",
                 "-C", f"extra-filename=-{HASH}", "--out-dir", str(deps), str(src)],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300)
            own = sorted(deps.glob("*.rcgu.o"))
            ok("[26] the fixture is a real build with its objects kept", built.returncode == 0
               and len(own) >= 2)
            leftover = []
            for i in range(2):          # what an earlier build of this binary left behind
                p = deps / f"tiny-{HASH}.tiny.{'0' * 15}{i}-cgu.{i}.rcgu.o"
                p.write_bytes(b"o" * 2048)
                leftover.append(p)
            for p in own + leftover:
                os.utime(p, (time.time() - LEFTOVER_AGE_S,) * 2)
            r = run(root, "--apply", "--min-idle-days", "9999")
            ok("[26] the leftover objects of a real build are deleted", none_exist(leftover))
            ok("[26] the objects its debug map names are kept", all_exist(own))
            binary = deps / f"tiny-{HASH}"
            maps = subprocess.run(["nm", "-ap", str(binary)], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace").stdout.splitlines()
            named = [ln.split(" OSO ", 1)[1].strip() for ln in maps if " OSO " in ln]
            plain = [n for n in named if not n.endswith(")")]
            ok("[26] every plain object path its debug map names still exists",
               len(plain) == len(own) and all(os.path.exists(n) for n in plain))
            ran = subprocess.run([str(binary)], capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=60)
            ok("[26] and the binary still runs", ran.stdout.strip() == "4")
    else:
        print("  skip [26] real binary: needs macOS, rustc and nm")


def main() -> int:  # noqa: C901
    mod = load_module()

    # ---- [0] + [5] idle worktree reclaimed, source and git survive ----------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "idle-wt")
        backdate(wt, 30)
        run(root, "--apply", "--min-idle-days", "7")
        ok("[0] idle node_modules reclaimed", not (wt / "node_modules").exists())
        ok("[0] idle .venv reclaimed", not (wt / ".venv").exists())
        ok("[0] idle .next reclaimed", not (wt / ".next").exists())
        ok("[5] source file preserved", (wt / "src" / "main.ts").is_file())
        ok("[5] .git preserved", (wt / ".git" / "HEAD").is_file())

    # ---- [1] active worktree untouched -------------------------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "active-wt")          # deliberately NOT backdated
        run(root, "--apply", "--min-idle-days", "7")
        ok("[1] active worktree preserved", (wt / "node_modules").is_dir())

    # ---- [2] target/ without Cargo.toml is source, not output ---------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "src-target")
        (wt / "target" / "keep").mkdir(parents=True)
        (wt / "target" / "keep" / "f.txt").write_text("source!", encoding="utf-8")
        backdate(wt, 30)
        run(root, "--apply", "--min-idle-days", "7")
        ok("[2] target/ without Cargo.toml preserved",
           (wt / "target" / "keep" / "f.txt").is_file())

    # ---- [3] target/ with Cargo.toml is real build output ------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "rust-wt")
        (wt / "Cargo.toml").write_text("[package]", encoding="utf-8")
        (wt / "target" / "debug").mkdir(parents=True)
        (wt / "target" / "debug" / "bin").write_text("x", encoding="utf-8")
        backdate(wt, 30)
        run(root, "--apply", "--min-idle-days", "7")
        ok("[3] Rust target/ reclaimed", not (wt / "target").exists())

    # ---- [4] a LIVE session lock preserves ---------------------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "locked-wt")
        backdate(wt, 30)
        (wt / ".session-lock").touch()        # fresh: written AFTER backdating
        r = run(root, "--apply", "--min-idle-days", "7")
        ok("[4] live session lock preserved", (wt / "node_modules").is_dir())
        # Preserved for the RIGHT reason. The lock is machinery, not source: if
        # it counted toward the idle reading the worktree would be spared by the
        # idle threshold instead, the lock check would never run, and a stale
        # lock would then keep the worktree looking "active" for a whole idle
        # window after its session died.
        ok("[4] the preservation is REPORTED, not silent",
           "live session lock" in r.stdout)

    # ---- [11] a STALE session lock does NOT protect ------------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "stale-locked-wt")
        (wt / ".session-lock").touch()
        backdate(wt, 30)                      # ages the lock too
        run(root, "--apply", "--min-idle-days", "7")
        ok("[11] stale session lock does not shield artifacts forever",
           not (wt / "node_modules").exists())

    # ---- [6] dry-run deletes nothing ---------------------------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "dry-wt")
        backdate(wt, 30)
        r = run(root, "--min-idle-days", "7")
        ok("[6] dry-run deleted nothing", (wt / "node_modules").is_dir())
        ok("[6] dry-run says so", "WOULD RECLAIM" in r.stdout)

    # ---- [7] a BUILD must not disguise an abandoned worktree as active -----
    # THE 2026-08-05 REGRESSION. Worktree dormant 30d, then a compile writes into
    # target/ — which bumps the ROOT dir's mtime. A root-probe metric read that as
    # "active" and protected the artifact forever. Reclaim must still fire.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "built-wt")
        (wt / "Cargo.toml").write_text("[package]", encoding="utf-8")
        backdate(wt, 30)
        (wt / "target" / "debug").mkdir(parents=True)      # the "build", now
        (wt / "target" / "debug" / "bin").write_text("x", encoding="utf-8")
        ok("[7] precondition: target/ exists before the run", (wt / "target").is_dir())
        run(root, "--apply", "--min-idle-days", "7")
        ok("[7] build-touched worktree still reclaimed", not (wt / "target").exists())
        ok("[7] its node_modules reclaimed too", not (wt / "node_modules").exists())
        ok("[7] source still preserved", (wt / "src" / "main.ts").is_file())

    # ---- [8] a REAL source edit still protects (the [7] fix must not overreach)
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "edited-wt")
        backdate(wt, 30)
        (wt / "src" / "main.ts").write_text("someone is working here", encoding="utf-8")
        run(root, "--apply", "--min-idle-days", "7")
        ok("[8] edited worktree preserved", (wt / "node_modules").is_dir())

    # ---- [9] the absolute ladder tightens as free space falls --------------
    # Rungs raised 2026-10-16 (was 20/40/80/150 GB -> 0/1/3/7 d): the old
    # ladder held a 1 TB disk at ~5% free for days while worktrees arrived at
    # 5-15 GB each faster than any reached 3 days idle.
    got = [mod.ladder_idle_days(f) for f in (500, 249, 149, 79, 39)]
    check("[9] ladder: none/3/1/0.5/0 as free space falls",
          got, [None, 3.0, 1.0, 0.5, 0.0])
    check("[9] 41-65 GB free (the measured stall) is the half-day rung, not 3d",
          [mod.ladder_idle_days(f) for f in (41, 65)], [0.5, 0.5])

    # ---- [12] the ladder scales with the VOLUME, not one machine's disk ----
    # A flat 150 GB trigger is comfortable on a 500 GB laptop and a five-alarm
    # fire on a 4 TB workstation. Rungs are max(absolute, pct-of-volume).
    check("[12] 4 TB volume: top rung triggers at 27% (~1106 GB), not 250 GB",
          round(mod.ladder_caps(4096.0)[-1]), 1106)
    check("[12] 256 GB laptop keeps the absolute floors (proportional is smaller)",
          mod.ladder_caps(256.0), [40.0, 80.0, 150.0, 250.0])
    check("[12] 500 GB free on a 4 TB volume is PRESSURE (1d), not healthy",
          mod.ladder_idle_days(500.0, 4096.0), 1.0)
    check("[12] 300 GB free on a 4 TB volume (7%) tightens further, to 0.5d",
          mod.ladder_idle_days(300.0, 4096.0), 0.5)
    check("[12] the same 300 GB free on a 1 TB volume is healthy (no-op)",
          mod.ladder_idle_days(300.0, 1024.0), None)
    check("[12] a small disk still bottoms out at the 0-day rung",
          mod.ladder_idle_days(15.0, 256.0), 0.0)

    # ---- [18] the process probe gets a background-job cap -----------------
    # The shared 15 s cap is for interactive hooks. Under load lsof overran it,
    # the probe failed closed, and reclaim did nothing while the disk filled.
    ws = sys.modules.get("_lib.worktree_safety")
    check("[18] reclaim widens the process-probe cap to 120 s",
          getattr(ws, "PROCESS_PROBE_TIMEOUT", None), 120)
    fresh = subprocess.run(
        [sys.executable, "-I", "-c",
         "import sys; sys.path.insert(0, sys.argv[1]); "
         "import _lib.worktree_safety as w; print(w.PROCESS_PROBE_TIMEOUT)",
         str(SCRIPTS.parent / "hooks")],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    check("[18] a hook importing the module alone keeps the short 15 s cap",
          fresh.stdout.strip(), "15")

    # ---- [10] symlinked artifact unlinked, its target never followed -------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "sym-wt")
        outside = root / "outside-store" / "real"
        outside.mkdir(parents=True)
        (outside / "keep.txt").write_text("MUST SURVIVE", encoding="utf-8")
        import shutil as _sh
        _sh.rmtree(wt / "node_modules")
        try:
            (wt / "node_modules").symlink_to(root / "outside-store",
                                             target_is_directory=True)
        except (OSError, NotImplementedError):
            print("  skip [10] symlinks unavailable on this platform")
        else:
            backdate(wt, 30)
            run(root, "--apply", "--min-idle-days", "7")
            ok("[10] symlinked artifact unlinked",
               not (wt / "node_modules").exists() and not (wt / "node_modules").is_symlink())
            ok("[10] the link TARGET was never followed", (outside / "keep.txt").is_file())

    # ---- [13] a truncated source walk preserves, and says why --------------
    # Drives the REAL plan() with the bound lowered, because a control that only
    # checked the arithmetic would still pass if truncation were never wired to
    # the preserve decision.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "huge-wt")
        for i in range(40):
            (wt / "src" / f"f{i}.ts").write_text("x", encoding="utf-8")
        backdate(wt, 30)
        saved = mod.MAX_SOURCE_ENTRIES
        try:
            mod.MAX_SOURCE_ENTRIES = 3
            items, skipped = mod.plan(root, 7.0, time.time())
        finally:
            mod.MAX_SOURCE_ENTRIES = saved
        ok("[13] a worktree whose source cannot be measured is NOT reclaimed",
           items == [])
        ok("[13] and the preservation is reported, never a silent skip",
           any("only a prefix" in s for s in skipped))
        # ...and with the real bound the same worktree IS reclaimable, so [13]
        # proves truncation, not a broken fixture.
        items2, _ = mod.plan(root, 7.0, time.time())
        ok("[13] positive control: under the real bound it is reclaimable",
           len(items2) > 0)

    # ---- [16] an UNREADABLE source is unmeasurable, never "infinitely idle" --
    # Every lstat in the idle walk is guarded so one bad entry cannot abort a
    # fleet run. If they ALL fail, the newest-mtime stays 0.0 — which read as
    # infinitely idle and would delete the artifacts of a worktree the tool
    # could not measure at all. The guarded exception must not become a delete
    # authorization.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "unreadable-wt")
        backdate(wt, 30)
        real_lstat = mod.os.lstat

        def _deny(*_a, **_k):
            raise PermissionError(13, "Permission denied")

        try:
            mod.os.lstat = _deny
            items, skipped = mod.plan(root, 7.0, time.time())
        finally:
            mod.os.lstat = real_lstat
        ok("[16] a worktree whose source cannot be READ is not reclaimed",
           items == [])
        ok("[16] and the reason is reported, not a silent skip",
           any("could be read" in s for s in skipped))
        # Positive control: with lstat working, the same fixture IS reclaimable,
        # so [16] proves the unreadable path and not a dead fixture.
        items2, _ = mod.plan(root, 7.0, time.time())
        ok("[16] positive control: readable again, it is reclaimable",
           len(items2) > 0)

    # ---- [14] the manifest honors the log-dir override ---------------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "manifest-wt")
        backdate(wt, 30)
        logs = root / "audit-elsewhere"
        run(root, "--apply", "--min-idle-days", "7", log_dir=logs)
        manifests = list(logs.glob("build-reclaim-*.jsonl")) if logs.exists() else []
        ok("[14] a manifest was written to the override dir", len(manifests) == 1)
        if manifests:
            # A failed read is not an empty answer: classify it, never coalesce
            # to "" — an unreadable manifest would otherwise pass as "0 rows".
            read = safe_read_text(manifests[0])
            ok("[14] the manifest is readable", read.ok)
            rows = [json.loads(ln) for ln in (read.text or "").splitlines()
                    if ln.strip()]
            ok("[14] every reclaimed dir is in the audit trail", len(rows) >= 3)
            ok("[14] each row records what, how big, and how idle",
               all({"path", "size_mb", "idle_days", "ts"} <= set(r) for r in rows))

    # ---- [15] --min-free-gb keeps a healthy disk a strict no-op ------------
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "healthy-wt")
        backdate(wt, 30)
        r = run(root, "--apply", "--min-free-gb", "0")
        ok("[15] --min-free-gb 0 never deletes", (wt / "node_modules").is_dir())
        ok("[15] and reports the no-op", "no-op" in r.stdout)

    # ---- [20] copies outside the configured root are reclaimed too ----------
    # Sessions keep repo copies wherever they like. One machine piled 180 GB of
    # them into ~/code in 3 days while the only root any leg read was ~/dev.
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        (home / ".claude").mkdir()
        (home / ".claude" / "dev-hygiene.json").write_text(
            json.dumps({"dev_root": str(home / "work")}), encoding="utf-8")
        wts = {name: mkwt(home / name, "idle-wt") for name in ("work", "dev", "code")}
        # Codex keeps its copies as ~/.codex/worktrees/<task>/<repo>.
        wts[".codex/worktrees"] = mkwt(home / ".codex" / "worktrees" / "task-1", "repo")
        (home / "elsewhere").mkdir()
        backdate(home, 30)
        env = {k: v for k, v in os.environ.items() if k != "ABS_DEV_ROOT"}
        env.update(HOME=td, USERPROFILE=td, DEV_BUILD_RECLAIM_LOG_DIR=str(home / "_logs"))

        def run_home(*args: str):
            return subprocess.run(
                [sys.executable, str(TOOL), "--apply", "--min-idle-days", "7", *args],
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)

        run_home("--dev-root", str(home / "elsewhere"))
        ok("[20] --dev-root still names exactly one root",
           all((wt / "node_modules").is_dir() for wt in wts.values()))
        run_home()
        for name, wt in wts.items():
            ok(f"[20] an idle copy under ~/{name} reclaimed",
               not (wt / "node_modules").exists())

    # ---- [21] --auto-gc waits a day after its first report -----------------
    # The 30-minute check keeps the install screen's "from its second run": its
    # first run that finds something only reports, and it deletes nothing until
    # that report is a day old, as the daily pass would.
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        wt = mkwt(home / "dev", "idle-wt")
        backdate(wt, 30)
        env = dict(os.environ, HOME=td, USERPROFILE=td,
                   DEV_BUILD_RECLAIM_LOG_DIR=str(home / "_logs"))
        argv = [sys.executable, str(TOOL), "--auto-gc", "--min-idle-days", "7",
                "--dev-root", str(home / "dev")]
        marker = home / ".claude" / ".build-reclaim-first-report"
        r = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                           env=env, timeout=120)
        ok("[21] its first run only reports, and banks the date",
           (wt / "node_modules").is_dir() and "WOULD RECLAIM" in r.stdout
           and marker.is_file())
        first = marker.stat().st_mtime if marker.is_file() else None
        subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120)
        ok("[21] within the day it still only reports, keeping the first date",
           (wt / "node_modules").is_dir() and marker.is_file()
           and marker.stat().st_mtime == first)
        if marker.is_file():
            os.utime(marker, (time.time() - 2 * 86400,) * 2)
        subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                       env=env, timeout=120)
        ok("[21] once the first report is a day old it deletes",
           not (wt / "node_modules").exists())
        # The scheduled form (no pinned threshold) on a disk with room: the
        # pressure ladder must stop it even though it is now applying.
        wt2 = mkwt(home / "dev", "roomy-wt")
        backdate(wt2, 30)
        roomy = mock.Mock(total=1000 * 2**30, free=900 * 2**30)
        with mock.patch.object(mod, "disk", return_value=roomy), \
                mock.patch.object(mod, "FIRST_REPORT_MARKER", marker), \
                mock.patch.dict(os.environ, {"DEV_BUILD_RECLAIM_LOG_DIR": str(home / "_logs")}), \
                mock.patch.object(sys, "argv", ["dev-build-reclaim.py", "--auto-gc",
                                                "--dev-root", str(home / "dev")]), \
                contextlib.redirect_stdout(io.StringIO()):
            mod.main()
        ok("[21] on a disk with room it deletes nothing", (wt2 / "node_modules").is_dir())

    # ---- [17] the session lock is read in its REAL shape and REAL location ---
    # The guard that shipped probed `<wt>/.session-lock`. Measured 2026-08-06:
    # ZERO files of that name existed anywhere under the dev root, so the guard
    # was dead in production while reading as "no session here". These controls
    # use the shape session-lock.py actually writes — `.claude/.session-lock.json`,
    # a multi-session map keyed on `last_activity_at` — and the second puts it at
    # the git-common-dir root, where a sibling worktree's lock really lives.
    # Both would have passed silently before the fix.
    import subprocess as _sp
    from _lib.dev_repo_scan import has_live_session_lock as _live

    def lock_payload(age_sec: float, schema: str = "v2") -> dict:
        """A lock in the shape the WRITER actually produces.

        `v2` is what session-lock.py writes today: sessions is a **dict** keyed
        by session id. An earlier version of this control wrote a LIST, which is
        why it passed against a reader that could only handle lists — a control
        in the wrong shape proves nothing about the real file. The other shapes
        are kept because the reader must still handle a lock written by an older
        install mid-upgrade.
        """
        entry = {"started_at": time.time() - age_sec - 60,
                 "last_activity_at": time.time() - age_sec,
                 "cwd": "/tmp/x", "pid": 1234}
        if schema == "v2":
            return {"version": 2, "sessions": {"sid-1": entry}}
        if schema == "legacy-list":
            return {"version": 1, "sessions": [entry]}
        return {"session_id": "sid-1", **entry}          # v1 flat

    def write_real_lock(where: Path, age_sec: float, schema: str = "v2") -> None:
        (where / ".claude").mkdir(parents=True, exist_ok=True)
        (where / ".claude" / ".session-lock.json").write_text(
            json.dumps(lock_payload(age_sec, schema)), encoding="utf-8")

    # Every schema the lock has worn must read live. v2 is the load-bearing one:
    # the shipped reader iterated `sessions` as a list, so on the real v2 dict it
    # yielded string KEYS, failed every isinstance check, and reported "no live
    # session" on a file holding two.
    with tempfile.TemporaryDirectory() as td:
        probe = Path(td)
        for schema in ("v2", "legacy-list", "v1-flat"):
            (probe / ".claude").mkdir(parents=True, exist_ok=True)
            (probe / ".claude" / ".session-lock.json").write_text(
                json.dumps(lock_payload(5, schema)), encoding="utf-8")
            ok(f"[17] lock schema `{schema}` reads as LIVE", _live(probe))
        # ...and the pre-fix list-only parse is proven inadequate for v2.
        v2 = lock_payload(5, "v2")
        listish = [s for s in v2.get("sessions", []) if isinstance(s, dict)]
        ok("[17] a list-only parse finds ZERO entries in the real v2 lock",
           listish == [])

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = mkwt(root, "real-lock-wt")
        backdate(wt, 30)
        write_real_lock(wt, age_sec=5)
        ok("[17] a REAL .session-lock.json in the worktree is detected", _live(wt))
        # The load-bearing half: the RETIRED probe set would have found nothing,
        # so this control fails against the pre-fix code rather than passing anyway.
        ok("[17] and the retired `.session-lock` probe would have MISSED it",
           not (wt / ".session-lock").exists()
           and not (wt / ".claude" / ".session-lock").exists())
        items, skipped = mod.plan(root, 7.0, time.time())
        ok("[17] so the worktree is PRESERVED end-to-end", items == [])
        ok("[17] and reported as a live session lock",
           any("live session lock" in s for s in skipped))

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        # A sibling worktree keeps its lock at the MAIN checkout, never inside
        # itself. This is the case that was invisible in production.
        main = root / "mainrepo"
        main.mkdir()
        _sp.run(["git", "-C", str(main), "init", "-q"], check=True, capture_output=True)
        (main / "f.txt").write_text("x", encoding="utf-8")
        _sp.run(["git", "-C", str(main), "add", "-A"], check=True, capture_output=True)
        _sp.run(["git", "-C", str(main), "-c", "user.email=t@t", "-c", "user.name=t",
                 "commit", "-qm", "init"], check=True, capture_output=True)
        wt = root / "mainrepo-slug"
        _sp.run(["git", "-C", str(main), "worktree", "add", "-q", "--detach", str(wt)],
                check=True, capture_output=True)
        write_real_lock(main, age_sec=5)          # lock at the MAIN checkout only
        ok("[17] a worktree finds the lock at its git-common-dir root", _live(wt))
        write_real_lock(main, age_sec=99_999)     # same lock, now stale
        ok("[17] a STALE root lock does not shield forever", not _live(wt))

    # ---- [19] a folder that groups checkouts is judged per checkout ---------
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as td2:
        root = Path(td)
        idle = mkwt(root / "batch", "idle-wt")
        group = root / "day" / "chat" / "work" / "group"
        deep = mkwt(group, "clone")
        outside = mkwt(Path(td2), "outside-wt")
        backdate(root, 30)
        backdate(outside, 30)
        active = mkwt(root / "batch", "active-wt")   # created after: in use
        mkwt(group, "busy-clone")                    # so `day` is not idle whole
        plain = root / "plain"                       # no .git: one unit, as before
        (plain / "node_modules" / "dep" / ".git").mkdir(parents=True)
        (plain / "index.js").write_text("x", encoding="utf-8")
        backdate(plain, 30)
        try:
            (root / "batch" / "link").symlink_to(outside, target_is_directory=True)
            linked = True
        except (OSError, NotImplementedError):
            linked = False
        run(root, "--apply", "--min-idle-days", "7")
        ok("[19] idle checkout in a grouping folder reclaimed",
           not (idle / "node_modules").exists())
        ok("[19] its active sibling preserved", (active / "node_modules").is_dir())
        ok("[19] an idle checkout four levels below a busy one's group reclaimed",
           not (deep / "node_modules").exists())
        ok("[19] a git dependency in node_modules is not a checkout",
           not (plain / "node_modules").exists())
        ok("[19] source survives", (idle / "src" / "main.ts").is_file())
        if linked:
            ok("[19] a symlink in a grouping folder is never followed out of the root",
               (outside / "node_modules").is_dir())
        else:
            print("  skip [19] symlinks unavailable on this platform")

    # ---- [22] stale build variants are trimmed in copies that are in use ----
    def rust_copy(root: Path, name: str) -> Path:
        wt = mkwt(root, name)                       # NOT backdated: in use
        (wt / "Cargo.toml").write_text("[package]", encoding="utf-8")
        return wt

    def variant(deps: Path, crate: str, hsh: str, hours_old: float) -> list:
        deps.mkdir(parents=True, exist_ok=True)
        stem = f"{crate}-{hsh * 16}"
        files = [deps / stem, deps / f"{stem}.d", deps / f"{stem}.x1.rcgu.o",
                 deps / f"{stem}.x2.rcgu.o"]
        for f in files:
            f.write_bytes(b"x" * 1024)
        os.chmod(files[0], 0o755)
        old = time.time() - hours_old * 3600
        for f in files:
            os.utime(f, (old, old))
        return files

    def aged(path: Path, hours_old: float) -> Path:
        """An incremental cache whose rustc session files are `hours_old`, while
        its dirs read NOW, as after a copy of target/: the age must come from
        rustc's own files."""
        sess = path / "s-session"
        sess.mkdir(parents=True, exist_ok=True)
        old = time.time() - hours_old * 3600
        for f in ("dep-graph.bin", "work-products.bin"):
            (sess / f).write_bytes(b"x")
            os.utime(sess / f, (old, old))
        return path

    def library(deps: Path, crate: str, hsh: str, hours_old: float) -> list:
        """The real macOS layout: loose objects beside the .rlib."""
        stem = f"lib{crate}-{hsh * 16}"
        files = [deps / f"{stem}.rlib", deps / f"{stem}.rmeta", deps / f"{stem}.d",
                 deps / f"{crate}-{hsh * 16}.y1.rcgu.o", deps / f"{crate}-{hsh * 16}.d"]
        old = time.time() - hours_old * 3600
        for f in files:
            f.write_bytes(b"x")
            os.utime(f, (old, old))
        return files

    def layout(wt: Path) -> dict:
        deps = wt / "target" / "debug" / "deps"
        incr = wt / "target" / "debug" / "incremental"
        triple = wt / "target" / "aarch64-apple-darwin" / "debug" / "deps"
        return {
            "old_a": variant(deps, "app_lib", "a", 72),
            "old_b": variant(deps, "app_lib", "b", 48),
            "recent": variant(deps, "app_lib", "c", 2),
            "newest": variant(deps, "app_lib", "d", 0),
            "solo": variant(deps, "smoke", "e", 240),
            "pair_old": variant(deps, "bench", "5", 240),   # a name's two newest
            "pair_new": variant(deps, "bench", "6", 120),   # stay whatever their age
            "dash_old": variant(deps, "my-app", "7", 72),
            "dash_mid": variant(deps, "my-app", "8", 1),
            "dash_new": variant(deps, "my-app", "9", 0),
            "lib_old": library(deps, "dep", "1", 240),
            "lib_mid": library(deps, "dep", "3", 100),
            "lib_new": library(deps, "dep", "2", 0),
            "incr_old": [aged(incr / "app_lib-0abc", 72)],
            "incr_mid": [aged(incr / "app_lib-2mid", 1)],
            "incr_new": [aged(incr / "app_lib-1xyz", 0)],
            "bs_old": [aged(incr / "build_script_build-9zz", 72)],
            "bs_mid": [aged(incr / "build_script_build-7xx", 50)],
            "bs_new": [aged(incr / "build_script_build-8yy", 0)],
            "triple_old": variant(triple, "app_lib", "f", 72),
            "triple_mid": variant(triple, "app_lib", "b", 1),
            "triple_new": variant(triple, "app_lib", "0", 0),
        }

    def alive(paths: list) -> bool:
        return all(q.exists() for q in paths)

    def gone(paths: list) -> bool:
        return not any(q.exists() for q in paths)

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = rust_copy(root, "studio-wt")
        lay = layout(wt)
        r = run(root, "--min-idle-days", "9999")       # dry-run
        ok("[22] dry-run trims nothing", alive(lay["old_a"]) and alive(lay["incr_old"]))
        ok("[22] dry-run reports what it would trim", "WOULD TRIM: 5 stale" in r.stdout)
        r = run(root, "--apply", "--min-idle-days", "9999")
        ok("[22] a variant not built in 24 h goes whole (binary, .d, .rcgu.o)",
           gone(lay["old_a"]) and gone(lay["old_b"]))
        ok("[22] a variant built within 24 h stays", alive(lay["recent"]))
        ok("[22] the crate's newest variant stays", alive(lay["newest"]))
        ok("[22] a crate's only variant stays however old", alive(lay["solo"]))
        ok("[22] a name's two newest stay however old",
           alive(lay["pair_old"]) and alive(lay["pair_new"]))
        ok("[22] a binary name with dashes is covered",
           gone(lay["dash_old"]) and alive(lay["dash_mid"]) and alive(lay["dash_new"]))
        ok("[22] libraries and their loose objects are never touched",
           alive(lay["lib_old"]) and alive(lay["lib_mid"]) and alive(lay["lib_new"]))
        ok("[22] a stale incremental cache goes (aged by rustc's files, not its dir)",
           gone(lay["incr_old"]) and alive(lay["incr_mid"]) and alive(lay["incr_new"]))
        ok("[22] build-script caches are left alone",
           alive(lay["bs_old"]) and alive(lay["bs_mid"]) and alive(lay["bs_new"]))
        ok("[22] target/<triple>/<profile> is covered",
           gone(lay["triple_old"]) and alive(lay["triple_mid"]) and alive(lay["triple_new"]))
        ok("[22] the copy itself is in use and keeps its node_modules",
           (wt / "node_modules").is_dir())
        ok("[22] source and .git survive",
           (wt / "src" / "main.ts").is_file() and (wt / ".git" / "HEAD").is_file())
        ok("[22] the apply is reported", "TRIMMED: 5 stale" in r.stdout)
        mf = list((root / "_logs").glob("build-reclaim-*.jsonl"))
        kinds = [json.loads(line).get("kind") for m in mf
                 for line in (safe_read_text(m).text or "").splitlines() if line.strip()]
        check("[22] every trimmed variant is in the manifest",
              kinds.count("stale-build-variant"), 5)
        r = run(root, "--json", "--min-idle-days", "9999")
        check("[22] --json carries the trim summary", json.loads(r.stdout)["trim"]["variants"], 0)

    # A symlinked target/ is never followed: other copies may share it.
    with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as td2:
        root = Path(td)
        wt = rust_copy(root, "linked-wt")
        shared = Path(td2) / "shared-target"
        lay = layout(Path(td2) / "holder")
        os.rename(Path(td2) / "holder" / "target", shared)
        try:
            (wt / "target").symlink_to(shared, target_is_directory=True)
            linked = True
        except (OSError, NotImplementedError):
            linked = False
        if linked:
            run(root, "--apply", "--min-idle-days", "9999")
            ok("[22] a symlinked target/ is never followed",
               (shared / "debug" / "deps" / ("app_lib-" + "a" * 16)).is_file())
        else:
            print("  skip [22] symlinks unavailable on this platform")

    # The no-pressure path trims too, and --auto-gc banks the trim's own day.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = rust_copy(root, "roomy-wt")
        lay = layout(wt)
        roomy = shutil._ntuple_diskusage(1000 * 1024 ** 3, 100 * 1024 ** 3, 900 * 1024 ** 3)
        whole = root / "_markers" / "whole"
        trimm = root / "_markers" / "trim"
        env = {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}

        def call(**kw):
            ns = mod.argparse.Namespace(apply=False, auto_gc=False, min_idle_days=None,
                                        min_free_gb=None, json=True, dev_root=str(root))
            for k, v in kw.items():
                setattr(ns, k, v)
            out = io.StringIO()
            with mock.patch.object(mod, "disk", return_value=roomy), \
                 mock.patch.object(mod, "FIRST_REPORT_MARKER", whole), \
                 mock.patch.object(mod, "TRIM_FIRST_REPORT_MARKER", trimm), \
                 mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out):
                mod.reclaim(ns, root)
            return out.getvalue()

        out = call(auto_gc=True, apply_trim=False)
        ok("[22] --auto-gc's first trim finding only reports", alive(lay["old_a"]))
        ok("[22] and banks the trim's own day, not the whole-folder one",
           trimm.is_file() and not whole.exists())
        out = call(apply=True, apply_trim=True)
        body = json.loads(out)
        ok("[22] the no-pressure path trims", gone(lay["old_a"]) and alive(lay["newest"]))
        ok("[22] and prints ONE json object carrying the trim",
           "no pressure" in body.get("skipped", "") and body["trim"]["deleted"] == 5)
        ok("[22] the no-pressure path never reclaims a whole folder",
           (wt / "node_modules").is_dir())

    # The four safety branches around the trim, each on its own.
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        wt = rust_copy(root, "safety-wt")
        lay = layout(wt)
        ns = mod.argparse.Namespace(apply=True, apply_trim=True, auto_gc=False, json=True)
        with mock.patch.dict(os.environ, {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}):
            # (a) rebuilt between the plan and the delete -> kept
            planned = mod.trim_plan(root, time.time())
            for f in lay["old_a"]:
                os.utime(f, None)
            with mock.patch.object(mod, "trim_plan", return_value=planned), \
                 contextlib.redirect_stdout(io.StringIO()):
                t = mod.trim(ns, root, time.time())
            ok("[22] a variant rebuilt since the plan is kept at delete time",
               alive(lay["old_a"]) and gone(lay["old_b"]))
            ok("[22] and that is reported", any("rebuilt since the plan" in x for x in t["skipped"]))
            # (b) no process probe on this platform -> a live session lock skips the copy
            layout(rust_copy(root / "b", "locked-wt"))
            with mock.patch.object(mod._worktree_safety, "probe_supported", return_value=False), \
                 mock.patch.object(mod, "worktree_busy", return_value=None), \
                 mock.patch.object(mod, "has_live_session_lock", return_value=True):
                items, skipped = mod.trim_plan(root / "b", time.time())
            ok("[22] without a process probe, a live session lock skips the copy",
               not items and any("live session lock" in x for x in skipped))

    # (c) main() turns a day-old trim report into a trim, under --auto-gc
    with tempfile.TemporaryDirectory() as td:
        home = Path(td)
        wt = rust_copy(home / "code", "auto-wt")
        lay = layout(wt)
        marker = home / ".claude" / ".build-trim-first-report"
        marker.parent.mkdir(parents=True)
        marker.touch()
        two_days = time.time() - 2 * 86400
        os.utime(marker, (two_days, two_days))
        env = dict(os.environ, HOME=td, USERPROFILE=td,
                   DEV_BUILD_RECLAIM_LOG_DIR=str(home / "_logs"))
        subprocess.run([sys.executable, str(TOOL), "--auto-gc", "--min-idle-days", "9999",
                        "--dev-root", str(home / "code")],
                       capture_output=True, text=True, encoding="utf-8", env=env, timeout=120)
        ok("[22] --auto-gc trims once the trim's own report is a day old",
           gone(lay["old_a"]) and alive(lay["newest"]))

    # (d) the ladder reads free space after the trim
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        rust = rust_copy(root, "rust-wt")
        layout(rust)
        idle = mkwt(root, "idle-wt")
        backdate(idle, 30)
        full = shutil._ntuple_diskusage(1000 * 1024 ** 3, 970 * 1024 ** 3, 30 * 1024 ** 3)
        roomy = shutil._ntuple_diskusage(1000 * 1024 ** 3, 100 * 1024 ** 3, 900 * 1024 ** 3)
        ns = mod.argparse.Namespace(apply=True, apply_trim=True, auto_gc=False,
                                    min_idle_days=None, min_free_gb=None, json=True)
        with mock.patch.object(mod, "disk", side_effect=[full, roomy, roomy, roomy]), \
             mock.patch.dict(os.environ, {"DEV_BUILD_RECLAIM_LOG_DIR": str(root / "_logs")}), \
             contextlib.redirect_stdout(io.StringIO()):
            mod.reclaim(ns, root)
        ok("[22] a trim that freed the disk keeps the 0-day rung from reclaiming whole folders",
           (idle / "node_modules").is_dir())

    if os.name != "nt" and shutil.which("lsof"):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wt = rust_copy(root, "busy-wt")
            lay = layout(wt)
            sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                                       cwd=str(wt))
            try:
                time.sleep(0.5)
                r = run(root, "--apply", "--min-idle-days", "9999")
            finally:
                sleeper.kill()
                sleeper.wait()
            ok("[22] a copy with a live process in it keeps its stale variants",
               alive(lay["old_a"]) and alive(lay["incr_old"]))
            ok("[22] that preservation is reported",
               "stale build variants preserved" in r.stdout)
    else:
        print("  skip [22] busy copy: no process-cwd probe on this platform")

    if os.name != "nt" and shutil.which("lsof"):
        standalone_controls(mod)
    else:
        print("  skip [23]-[26] shared build folder: needs flock and lsof")

    if FAILED:
        print(f"\nFAILED — dev-build-reclaim (MYC-3727): {len(FAILED)} control(s)")
        for f in FAILED:
            print(f"  x {f}")
        return 1
    print("\nOK - dev-build-reclaim: reclaims idle build output; preserves "
          "in-flight work, live-locked worktrees, source-named target/, source "
          "and .git; a build cannot mask idleness; a stale lock cannot shield "
          "forever; the ladder scales with the volume; an unmeasurable worktree "
          "is preserved and reported; symlinks unlinked without being followed.")
    return 0


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): the failure output carries non-ASCII.
    # A test whose FAILURE output cannot print reads as a pass.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
