# Portable idioms (macOS + Linux + Windows)

ai-brain-starter ships ~80 `*.sh` that users run on **macOS** (bash 3.2, BSD
coreutils) and **Linux** (bash 4+/5, GNU coreutils). CI runs on **ubuntu**. A
script that is green on a Mac can still fail on a user's Linux box, or on CI.
**Windows** users run bootstrap.ps1 + the Python hooks; section 5 below is the
Windows contract — read it before touching hooks.json, the installer, or any
hook that builds paths or spawns subprocesses.

`scripts/shellcheck.sh` (run in CI by the `shellcheck` job in
`.github/workflows/lint.yml`, and locally by `scripts/ci.sh`) catches most of the
quoting and correctness class. It does **not** catch the GNU-vs-BSD flag
differences below. Those are on you. Each has a reference implementation in this
repo.

## 1. File mtime/size: `stat`

GNU and BSD `stat` take different flags, and the failure mode is SILENT:

- GNU/Linux: `stat -c %Y FILE`  gives the epoch mtime
- BSD/macOS: `stat -f %m FILE`  gives the epoch mtime

The trap: GNU `stat -f` means `--file-system`. So `stat -f %m FILE` on Linux
does not fail the way a BSD-first `||` chain assumes. Measured directly
(GNU coreutils 9.4, `docker run --rm ubuntu:24.04 sh -c 'touch /f; stat -f %m
/f; echo rc=$?; stat -f%m /f; echo rc=$?'`), it actually **exits 1** either
way, not 0, but the exit code alone still doesn't save a BSD-first chain:

- Spaced (`stat -f %m FILE`): GNU's filesystem-mode stat treats `%m` itself
  as a second filesystem target, fails to resolve it, but has *already
  printed FILE's own filesystem-info block to stdout* before that failure.
  A caller combining `A || B` inside ONE command substitution gets that
  leaked block mixed into the result, non-numeric text same as if the exit
  code had lied.
- Glued (`stat -f%m FILE`): GNU's option parser sees `-f` (boolean) glued to
  a `%`, which isn't a valid option, and fails immediately with "invalid
  option" before touching any operand -- stdout stays clean here, which is
  why some glued-form BSD-first chains in this repo's history turned out to
  work by accident. Accident, not contract: a different coreutils build or
  a different `stat` (busybox, toybox) is not guaranteed to fail the same
  way, so treat both shapes as unsafe regardless of which one you're
  looking at.

Either way, relying on `||` (the exit code) does not reliably get you a
clean fallback. Validate that the result is numeric after each attempt.

This same trap applies to every BSD custom-format letter, not just `%m` --
measured identically for `%z` (size; GNU's paired form is `stat -c %s`).

Reference: `scripts/_session_close_guard.sh`, function `_close_lock_mtime`
(sibling `_close_lock_size` in the same file applies the identical shape to
`%z`/`%s`):

```bash
m=$(stat -c %Y "$1" 2>/dev/null)                                   # GNU/Linux
case "$m" in ''|*[!0-9]*) m=$(stat -f %m "$1" 2>/dev/null) ;; esac # BSD/macOS
case "$m" in ''|*[!0-9]*) m="" ;; esac   # neither gave a plain integer -> empty
```

Under `set -e`, add `|| true` inside each `$(...)`. On macOS `stat -c` fails,
and a bare assignment from a failing command exits the script on the spot.
`bootstrap.sh` died silently on every Mac re-run this way. The reference
function above is safe without it only because its callers run it inside
`$(...)`, where bash does not apply `set -e`.

A tracked shell script using the unsafe shape at any BSD format letter fails
`scripts/check-stat-portability.py`, wired into `scripts/ci.sh` and
`.github/workflows/lint.yml`.

## 2. Date arithmetic: `date`

- BSD/macOS: `date -v-7d +%Y-%m-%d`
- GNU/Linux: `date -d '7 days ago' +%Y-%m-%d`

Detect support, do not guess the platform:

Reference: `scripts/session-end-hook.sh`:

```bash
if date -v-7d +%Y-%m-%d >/dev/null 2>&1; then
  CUTOFF=$(date -v-7d +%Y-%m-%d)             # BSD/macOS
else
  CUTOFF=$(date -d '7 days ago' +%Y-%m-%d)   # GNU/Linux
fi
```

## 3. In-place edit: `sed -i`

`sed -i` is NOT portable. GNU is `sed -i 's/x/y/' f`; BSD requires an explicit
backup-suffix argument, `sed -i '' 's/x/y/' f`. Mixing the two either errors or
silently writes a stray backup file.

Do not use `sed -i` at all. Write to a temp file and `mv`:

```bash
sed 's/PLACEHOLDER/value/' template > "$tmp" && mv "$tmp" dest
```

Reference: `scripts/install-closed-loop-daemon.sh` and
`scripts/install-vault-daily-maintenance.sh` both substitute placeholders via a
temp file precisely because `sed -i` differs across macOS and GNU.

## 4. bash 3.2 (macOS ships it)

macOS ships **bash 3.2** (2007) as `/bin/bash`, and many users invoke hooks and
scripts under it. Avoid bash-4-only features, or guard them:

- No `mapfile` / `readarray -d` (the `-d` delimiter flag is bash 4.4+). Build
  arrays with a NUL-delimited read loop instead:
  `files=(); while IFS= read -r -d '' f; do files+=("$f"); done < <(... -print0)`.
  Reference: `scripts/shellcheck.sh` and `scripts/ci.sh` both build their file
  lists this way.
- `"${arr[@]}"` on an **empty** array under `set -u` errors on bash 3.2/4.3.
  Guard with `if [ "${#arr[@]}" -eq 0 ]; then ...; fi` before expanding.
- No associative arrays (`declare -A`).
- No `${var^^}` / `${var,,}` case conversion (bash 4+). Use `tr`.

## 5. Windows (native, not WSL)

Claude Code on native Windows executes hook commands under PowerShell 5.1,
PowerShell 7, cmd.exe, or Git Bash depending on version + configuration. NO
POSIX one-liner survives all four:

- `||` / `&&` — parse error in PowerShell 5.1.
- `[ -f X ] && ...` — POSIX test; fails everywhere on Windows.
- `2>/dev/null` — `/dev/null` does not exist; cmd/PowerShell try to open it as
  a file path.
- `python3` — not a real command on stock Windows; the PATH entry may be the
  Microsoft Store alias STUB that opens the Store instead of running.
- A QUOTED first token (`"C:\...\python.exe" args`) — string literal, not an
  invocation, in PowerShell.

The one command shape all four shells parse identically: **a bare PATH command
followed by quoted arguments.** Rules that follow from this:

1. **hooks.json stays POSIX** — the installer (`install-hooks-user-level.py`)
   rewrites every command at install time on Windows into
   `<interpreter> "<abs>/scripts/hook_runner.py" --fallback silent "<abs>/<hook>.py"`.
   `hook_runner.py` reproduces the shell forms' failure-masking (missing script
   -> fallback JSON; exit 2 blocks propagate; other failures -> fallback JSON).
   New hooks need NO Windows-specific wiring as long as they are plain
   `if [ -f <script> ] && [ -r <script> ]; then python3 <script>; fi` template
   commands. The installer always renders `--fallback silent` and the runner has
   no allow form (any other mode behaves as silent), so no Windows entry answers
   Claude Code's permission prompt. tests/integration/test_windows_platformize.sh
   (T9) and scripts/test_hook_runner_single_interpreter.py pin the runner side;
   scripts/test_hooks_json_never_answers_allow.py is POSIX-only and does not
   cover Windows rendering.

   `<interpreter>` is `py -3` (else `python` / `python3`): it finds whichever
   Python is installed, so hooks survive an upgrade. An absolute path saves 21 ms
   per hook but stops every hook, the updater too, when that Python goes; it is
   written only with ABS_WIN_ABS_INTERPRETER=1, space-free (8.3-shortened if
   needed) and ASCII. Path or `-X utf8`, `_token_parses_in_every_shell()` executes
   it in every shell present on that machine before it is written (Git's bash,
   never the one in System32 that starts Linux). Forward slashes, never backslashes: a backslash is an ESCAPE in
   Git Bash, which turns `C:\PROGRA~1\PY~1\python.exe` into `C:PROGRA~1PY~1python.exe`.

2. **ONE interpreter per hook, never two.** `hook_runner.py` COMPILES AND RUNS
   the hook in its own process, as `__main__`. It must never spawn the hook as
   a child: that cost a second CPython startup on every single tool call (~92 ms
   on a 2019-class Windows laptop with live AV). `scripts/test_hook_runner_single_interpreter.py`
   fails on any `subprocess` / `sys.executable` / `os.exec*` / `os.spawn*` in
   that file, and on a hook that reports a different pid than the runner.
   Exec-replacing is not the alternative: it throws away the masking code, which
   is the only reason the wrapper exists.
3. **bash-only hooks are omitted on Windows** by the installer (reported in its
   summary). A hook that must reach Windows needs a Python implementation.
4. **In hook Python code**: never hardcode `/tmp` (use `tempfile.gettempdir()`;
   exception: a path a POSIX-only bash producer writes literally), never spawn
   `python3`/`/usr/bin/python3` (use `sys.executable`), never call `ps`, `kill`,
   `launchctl`, `pbcopy`, `osascript` without an `os.name != "posix"` early
   silent exit, and normalize `str(path).replace("\\", "/")` before matching
   markers like `/.claude/worktrees/`.
5. **User-facing fix commands** must be per-platform: `py -3 ...` /
   `powershell -ExecutionPolicy Bypass -File "<abs>.ps1"` on Windows (absolute
   paths — `~`, `$HOME`, `%USERPROFILE%` each expand in only SOME shells),
   `python3` / `bash ...` elsewhere. References: `surface-deployed-hooks-behind.py`
   (`FIX_CMD`), `surface-backup-status.py` (`_BACKUP_PREFIX`).
6. **.ps1 counterparts** exist for the user-run machinery: bootstrap,
   vault-backup, relocate-vault, relocate-machinery-sidecar, drift-check,
   update-check, preflight, diagnose. The auto-update pipeline
   (`ai-brain-auto-update.py`, `sync-skills.py`, `install-hooks-user-level.py`,
   `hook_runner.py`) is pure Python — one implementation for all platforms;
   the same-named `.sh` files are thin delegators kept for old wirings.

## What shellcheck DOES catch (so you do not have to memorize it)

Unquoted expansions (SC2086), `cd` without `|| exit` (SC2164), useless `eval`
(SC2294), redirection ordering (SC2069), masked return values (SC2155), and more,
at error + warning severity. Run it before you push:

```bash
bash scripts/shellcheck.sh
# or the full local gate (py_compile + integration tests + shellcheck):
bash scripts/ci.sh
```

A genuine false-positive is silenced at the source line with an inline shellcheck
disable directive carrying a one-line reason, never by lowering the severity gate.
