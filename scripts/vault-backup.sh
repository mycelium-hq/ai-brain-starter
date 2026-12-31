#!/usr/bin/env bash
# exit-contract: ENFORCING

# vault-backup.sh — one-command, provider-agnostic, off-machine backup for a brain vault.
#
# The gap this closes: a brain in active daily use whose only copy is the local
# disk it runs on. The hourly git auto-snapshot is LOCAL-only (it refuses to run
# with a remote) — so without this, "I have snapshots" still means one disk
# failure = everything gone. This writes ONE compressed archive per run to a
# destination you already have (an external disk, or a Google Drive / Dropbox /
# OneDrive folder — your choice), so it is genuinely off-machine. One file, not
# the churning git object tree, so a cloud folder syncs it without a storm.
#
#   setup   pick a destination (+ optional encryption + a daily schedule), then
#           take the first snapshot immediately.
#   run     take one snapshot now (what the schedule calls; non-interactive).
#   verify  restore the newest snapshot to a temp dir and confirm it actually
#           extracts — a backup you have never restored is a hope, not a backup.
#   status  show where backups go, how fresh they are, and the canonical verdict.
#   schedule  check the daily schedule is REALLY installed with the OS scheduler
#           and repair it if not (non-interactive, no snapshot). This is the
#           reachable repair path: the self-heal must not live only inside
#           `setup`, because an install carrying a dead schedule is exactly the
#           one that never re-runs setup. (MYC-3528)
#
# Provider-agnostic: the destination is any folder path you give it. Encryption
# (--encrypt) is optional and uses gpg (or openssl), with the passphrase stored
# in your OS keychain when one is available. With NO keychain it falls back to a
# 0600 file (loudly, and `status` keeps reporting which of the two you have).
# Pure POSIX-ish bash + python3 for the small JSON bits (python3 is already a
# hard dependency of this repo).
#
# Usage:
#   bash vault-backup.sh setup  [--vault PATH] [--dest DIR] [--encrypt] [--keep N] [--schedule daily|none]
#                               [--exclude PATH]... [--exclude-ext EXT]...
#   bash vault-backup.sh run    [--vault PATH]
#   bash vault-backup.sh verify [--vault PATH]
#   bash vault-backup.sh status [--vault PATH]
#   bash vault-backup.sh schedule [--vault PATH]
#
# --exclude keeps one folder or file of THIS vault out of every archive (repeat it
# for several). PATH is relative to the vault root, no wildcards. It is saved in
# the config as "excludes", which is what the daily run reads, so it keeps holding
# after setup. Passing --exclude to setup replaces the saved list.
#
# --exclude-ext keeps every file of one type out of every archive, wherever it sits
# in the vault ("mp4", "mov": raw video that would otherwise dwarf the notes). EXT
# is letters and digits only, matched case-insensitively ("mov" also drops .MOV).
# Saved as "exclude_exts"; passing it to setup replaces that list too.
#
# Config:  ~/.claude/.vault-backup.conf  (JSON, keyed by resolved vault path)
# Marker:  ~/.claude/.vault-backup-last  (ISO8601 of the last successful run)
# Pass dir: VAULT_BACKUP_PASS_DIR overrides where the 0600 passphrase-fallback file
#           lives AND bypasses the OS keychain. Used by the round-trip self-test to
#           stay hermetic and not depend on ~/.claude existing. Defaults to ~/.claude.
set -uo pipefail

# Resolve this script's own directory so sibling helpers (vault-nested-repos.py)
# are found no matter where the script is invoked from. No hardcoded install
# path: the repo may live anywhere on a client's machine.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CONF="${VAULT_BACKUP_CONF:-$HOME/.claude/.vault-backup.conf}"
MARKER="${VAULT_BACKUP_MARKER:-$HOME/.claude/.vault-backup-last}"
# Every snapshot this tool wrote, one path per line, kept OUTSIDE the backup
# folder. rotate() reads it because a scheduled run may not be able to list
# that folder (tickets#6500); next to the config so a test's CONF isolates it.
# One file per backup folder (record_file), so jobs for different vaults that
# fire at the same minute never write the same file and need no lock.
RECORD="${VAULT_BACKUP_RECORD:-$CONF.snapshots}"
KEYCHAIN_SERVICE="ai-brain-starter-vault-backup"
ARCHIVE_STEM="vault-backup"

# Dirs that are regenerable machine-exhaust — never worth backing up, and the
# exact churn that would bloat the archive. Notes + .git history are kept.
# A "./" entry is a path under the vault root. A bare name matches at ANY depth:
# these caches sit next to whatever code made them, rarely at the vault root.
# GNU tar (Linux, Git Bash) anchors "./__pycache__" to the root, so a nested
# one went into the archive; bsdtar (macOS) already matched it anywhere.
EXCLUDES=(
  "./.claude/worktrees" ".smart-env" ".codegraph" "node_modules"
  ".venv" "__pycache__" ".pytest_cache" ".mypy_cache" ".ruff_cache"
  ".trash" ".DS_Store"
)

# ---------- tiny ui helpers (no-op color if not a tty) ----------
if [ -t 1 ]; then G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; B=$'\033[1m'; N=$'\033[0m'
else G=''; Y=''; R=''; B=''; N=''; fi
say()  { echo "$*"; }
ok()   { echo "${G}OK${N}   $*"; }
warn() { echo "${Y}WARN${N} $*"; }
die()  { echo "${R}ERROR${N} $*" >&2; exit 1; }

iso_now() { date -u +"%Y-%m-%dT%H:%M:%SZ"; }

# ---------- json conf helpers (python3 is a repo dependency) ----------
conf_get() { # <vault-key> <field> -> value or empty
  python3 - "$CONF" "$1" "$2" <<'PY'
import json, sys
conf_path, key, field = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    d = json.load(open(conf_path, encoding="utf-8-sig"))
except Exception:
    print(""); sys.exit(0)
e = (d.get("vaults") or {}).get(key) or {}
v = e.get(field, "")
print(v if v is not None else "")
PY
}

# The settings of every vault share one file, and every daily backup starts at 03:00, so two runs do write it at the
# same time (tickets#8787). One writer at a time, each with its own temporary file: sharing one, a run could read the
# other's half-written file as empty and write back only its own vault, and the other vaults' copies stopped. After 30
# seconds a run goes on without its turn: a lock left hanging on some disk must never stop a backup.
conf_write() { # set <vault-key> <field=value>... | list <vault-key> <field> <entry>...
  python3 - "$CONF" "$@" <<'PY'
import json, os, sys, time
conf_path, how, key, rest = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
os.makedirs(os.path.dirname(conf_path), exist_ok=True)
try:
    lock = open(conf_path + ".lock", "w")
except OSError:  # a lock file this account may not open (one a run by another account left behind): no turn, but never a stop
    lock = None
try:
    import fcntl
except ImportError:  # no file locks here: the temporary file still keeps the runs apart
    fcntl = None
for _ in range(600 if fcntl and lock else 0):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:  # another run is writing
        time.sleep(0.05)
    except OSError:  # this disk has no locks
        break
try:
    with open(conf_path, encoding="utf-8-sig") as f:  # the Windows version writes a byte-order mark
        d = json.load(f)
except FileNotFoundError:
    d = {}
except ValueError:  # not ours to guess at: kept next to it, never written over
    os.replace(conf_path, conf_path + ".unreadable")
    print("the backup settings could not be read; kept as %s.unreadable" % conf_path, file=sys.stderr)
    d = {}
e = d.setdefault("vaults", {}).setdefault(key, {})
if how == "list":
    e[rest[0]] = rest[1:]
else:
    for p in rest:
        f, _, v = p.partition("=")
        if v in ("true", "false"):
            e[f] = (v == "true")
        elif v.isdigit():
            e[f] = int(v)
        else:
            e[f] = v
tmp = "%s.tmp.%d" % (conf_path, os.getpid())
with open(tmp, "w") as f:
    json.dump(d, f, indent=2)
os.replace(tmp, conf_path)
PY
}

conf_set() { # <vault-key> <field=value>...  (values are strings unless int/bool-looking)
  conf_write set "$@"
}

# Per-vault excludes: folders or files of THIS vault that stay out of every archive
# (a huge media folder, a copy of something that is already backed up elsewhere).
# Stored as a JSON list under the vault's entry, so the scheduled `run` honours it
# with no flag.
# The same helpers hold "exclude_exts" (file types, see --exclude-ext) when that
# field is named: conf_get_excludes <vault-key> exclude_exts.
conf_get_excludes() { # <vault-key> [field] -> one saved entry per line (nothing when unset)
  python3 - "$CONF" "$1" "${2:-excludes}" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1], encoding="utf-8-sig"))
except Exception:
    raise SystemExit(0)
for p in ((d.get("vaults") or {}).get(sys.argv[2]) or {}).get(sys.argv[3]) or []:
    print(p)
PY
}

conf_set_excludes() { # <vault-key> <field> <entry>...  (replaces the saved list)
  conf_write list "$@"
}

# An exclude is a path under the vault root ("Big Folder", "Archive/2019"). Prints it
# normalised: no "./" prefix, no trailing "/", and a path that starts with the
# vault's own path made relative. Returns 1, reason on stderr, for anything else.
# No wildcards on purpose: tar reads "*" as a pattern, and one stray "*" would turn
# the backup into an empty archive that still passes every integrity check.
normalize_exclude() { # <entry> <vault> -> relative path on stdout
  local rel="$1" vault="$2"
  case "$rel" in "$vault"/*) rel="${rel#"$vault"/}";; esac
  while :; do
    case "$rel" in ./*) rel="${rel#./}";; */) rel="${rel%/}";; *) break;; esac
  done
  case "$rel" in
    ''|.|/*|..|../*|*/..|*/../*) echo "not a path inside the vault: '$1'" >&2; return 1;;
    *[*?[\\]*) echo "wildcards and backslashes are not supported in an exclude: '$1'" >&2; return 1;;
  esac
  printf '%s' "$rel"
}

# A file type to leave out ("mp4", ".MOV", "*.m4v"). Prints it normalised to the bare
# lowercase extension. Letters and digits only, 1-10 of them: the tar pattern is BUILT
# from it (exclude_ext_pattern), never taken from the user, so no entry can grow into
# a "*" that empties the archive. Returns 1, reason on stderr, for anything else.
normalize_exclude_ext() { # <entry> -> bare lowercase extension on stdout
  local ext="$1"
  case "$ext" in '*.'*) ext="${ext#\*.}";; .*) ext="${ext#.}";; esac
  case "$ext" in
    ''|*[!A-Za-z0-9]*) echo "a file type is letters and digits only, like 'mp4': '$1'" >&2; return 1;;
  esac
  [ "${#ext}" -le 10 ] || { echo "a file type is at most 10 characters: '$1'" >&2; return 1; }
  printf '%s' "$ext" | tr '[:upper:]' '[:lower:]'
}

# "mp4" -> "*.[mM][pP]4": case-insensitive on both GNU tar and bsdtar, which share no
# ignore-case flag for --exclude. Bracket classes work in both.
exclude_ext_pattern() { # <bare lowercase ext> -> tar --exclude pattern
  local ext="$1" out="*." c u i
  for ((i = 0; i < ${#ext}; i++)); do
    c="${ext:i:1}"; u="$(printf '%s' "$c" | tr '[:lower:]' '[:upper:]')"
    if [ "$c" = "$u" ]; then out="$out$c"; else out="${out}[$c$u]"; fi
  done
  printf '%s' "$out"
}

realpath_py() { python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$1"; }

slug_for() { # <vault-path> -> stable short slug for keychain acct / plist name
  local base hash
  base="$(basename "$1" | tr ' /' '__')"
  hash="$(printf '%s' "$1" | (md5 2>/dev/null || md5sum 2>/dev/null) | tr -d ' -' | cut -c1-8)"
  printf '%s-%s' "$base" "$hash"
}

# ---------- vault resolution ----------
resolve_vault() { # echoes resolved vault path; dies if not a dir
  local v="${1:-}"
  if [ -z "$v" ]; then v="${VAULT_PATH:-$PWD}"; fi
  [ -d "$v" ] || die "vault path is not a directory: $v"
  realpath_py "$v"
}

# ---------- passphrase (keychain-backed) ----------
store_passphrase() { # <slug> <passphrase>  -> store-kind on stdout; non-zero on failure
  local acct="$1" pass="$2"
  # VAULT_BACKUP_PASS_DIR set => use a 0600 file in that dir and bypass the OS
  # keychain entirely. Keeps the round-trip self-test hermetic (no real keychain
  # write, no dependence on ~/.claude pre-existing) and exercises the same
  # file-store path CI uses on Linux. (MYC-1804)
  if [ -z "${VAULT_BACKUP_PASS_DIR:-}" ]; then
    if command -v security >/dev/null 2>&1; then        # macOS Keychain
      security add-generic-password -a "$acct" -s "$KEYCHAIN_SERVICE" -w "$pass" -U >/dev/null 2>&1 \
        && { echo "keychain"; return 0; }
    fi
    if command -v secret-tool >/dev/null 2>&1; then      # Linux libsecret
      printf '%s' "$pass" | secret-tool store --label="$KEYCHAIN_SERVICE" \
        service "$KEYCHAIN_SERVICE" account "$acct" >/dev/null 2>&1 \
        && { echo "secret-tool"; return 0; }
    fi
  fi
  # Fallback: 0600 file. Loud about it — this is weaker than a keychain. Ensure the
  # parent dir exists and FAIL LOUD if the write does not land. Silently reporting
  # success here (the old bug) made `setup --encrypt` produce no archive on a fresh
  # box with no ~/.claude, and the real error got swallowed downstream. (MYC-1804)
  local store_dir="${VAULT_BACKUP_PASS_DIR:-$HOME/.claude}"
  local pf="$store_dir/.vault-backup-pass-$acct"
  mkdir -p "$store_dir" 2>/dev/null \
    || { warn "could not create passphrase store dir: $store_dir" >&2; return 1; }
  ( umask 077; printf '%s' "$pass" > "$pf" ) \
    || { warn "could not write passphrase file: $pf" >&2; return 1; }
  warn "No OS keychain found; passphrase stored in $pf (chmod 600). A keychain is safer." >&2
  echo "file:$pf"
}

get_passphrase() { # <slug> <store-kind> -> passphrase on stdout (non-interactive)
  local acct="$1" kind="$2"
  case "$kind" in
    keychain)     security find-generic-password -a "$acct" -s "$KEYCHAIN_SERVICE" -w 2>/dev/null ;;
    secret-tool)  secret-tool lookup service "$KEYCHAIN_SERVICE" account "$acct" 2>/dev/null ;;
    file:*)       cat "${kind#file:}" 2>/dev/null ;;
    *)            return 1 ;;
  esac
}

# ---------- the archive ----------
build_excludes() { # <vault> -> fills EXCL with what stays out of every backup, as tar options
  local vault="$1"
  EXCL=(); local e
  for e in "${EXCLUDES[@]}"; do EXCL+=("--exclude=$e"); done
  # Always exclude any prior archives that happen to live under the vault.
  EXCL+=("--exclude=./*.tar.gz" "--exclude=./*.tar.gz.gpg" "--exclude=./*.tar.gz.enc")

  # This vault's own excludes from the config, anchored at the vault root: leaving
  # out "Big Folder" must not also drop "Notes/Big Folder". GNU tar already anchors
  # "./Big Folder"; bsdtar (macOS) matches it at any depth unless the pattern starts
  # with "^", which GNU tar would read as a literal character. An entry that cannot be
  # used, or a folder that is gone, only warns: backing up too much is the safe way
  # for a backup tool to be wrong. The warnings go to stderr because the caller
  # captures this function's stdout as the archive path.
  local rel anchor="" tar_v; tar_v="$(tar --version 2>/dev/null)"
  case "$tar_v" in *bsdtar*|*libarchive*) anchor="^";; esac
  while IFS= read -r e; do
    [ -n "$e" ] || continue
    rel="$(normalize_exclude "$e" "$vault")" \
      || { warn "ignoring the excludes entry '$e' (reason above)" >&2; continue; }
    [ -e "$vault/$rel" ] || warn "excluded path is not in the vault (typo, or already gone?): $rel" >&2
    EXCL+=("--exclude=$anchor./$rel")
  done < <(conf_get_excludes "$vault")

  # File types left out (exclude_exts): a pattern on the file NAME, so it holds at
  # any depth, which is the point ("every .mp4", not "the .mp4s in one folder").
  while IFS= read -r e; do
    [ -n "$e" ] || continue
    rel="$(normalize_exclude_ext "$e")" \
      || { warn "ignoring the exclude_exts entry '$e' (reason above)" >&2; continue; }
    EXCL+=("--exclude=$(exclude_ext_pattern "$rel")")
  done < <(conf_get_excludes "$vault" exclude_exts)

  # FOREIGN CHECKOUTS NESTED IN THE VAULT — excluded by PROPERTY, not by name.
  #
  # `EXCLUDES` above is a denylist against an open set: it names
  # `./.claude/worktrees`, so it covers the Desktop app's worktrees and nothing
  # else. Measured on a real install: a second agent CLI used a directory the
  # list did not name, parked eleven checkouts of three unrelated repos in the
  # vault, and added 37 GB to the backup source — which pushed the offsite
  # provider past its storage cap and left the offsite copy stale for 50+ days.
  # Adding one more name fixes one tool and loses to the next.
  #
  # The scanner excludes only checkouts recoverable from a git remote; a nested
  # repo with NO remote is kept and reported, because the vault may be its only
  # copy. FAIL-OPEN: if the scan cannot run we back up MORE, never less.
  local nested; nested="$(mktemp)"
  if command -v python3 >/dev/null 2>&1 \
     && python3 "$SCRIPT_DIR/vault-nested-repos.py" --vault-root "$vault" \
          --relative --exclude-file "$nested" >/dev/null; then
    while IFS= read -r line; do
      case "$line" in ''|'#'*) continue;; esac
      EXCL+=("--exclude=$line")
    done < "$nested"
  else
    warn "nested-checkout scan unavailable — a foreign git checkout under a new"
    warn "directory name would be included in this archive."
  fi
  rm -f "$nested"
}

make_archive() { # <vault> <out-base-no-ext> <encrypt 0|1> <slug> <store-kind> -> echoes final path
  local vault="$1" outbase="$2" enc="$3" acct="$4" kind="$5"
  build_excludes "$vault"; local excl=("${EXCL[@]}")

  # Capture the encryption tool's stderr to a temp file so a failure surfaces the
  # REAL error (gpg/openssl/tar) instead of dying with a bare "encryption failed".
  # This is a BACKUP tool: a silent failure here is the difference between "I have
  # backups" and data loss, so the failure path must be diagnosable for a real user,
  # not just in the self-test. The passphrase is never written to stderr. (MYC-1804)
  local errf; errf="$(mktemp)"
  err_tail() { tr '\n' ' ' < "$errf" 2>/dev/null | sed 's/  */ /g; s/ *$//'; rm -f "$errf"; }

  if [ "$enc" = "1" ]; then
    local pass; pass="$(get_passphrase "$acct" "$kind")"
    [ -n "$pass" ] || { rm -f "$errf"; die "could not read backup passphrase from $kind"; }
    if command -v gpg >/dev/null 2>&1; then
      local out="$outbase.tar.gz.gpg"
      tar -cz "${excl[@]}" -C "$vault" . 2>/dev/null \
        | gpg --batch --yes --pinentry-mode loopback --passphrase "$pass" \
              -c --cipher-algo AES256 -o "$out" 2>"$errf" \
        && { rm -f "$errf"; echo "$out"; return 0; }
      rm -f "$out"  # never leave a partial archive behind (see the plain branch)
      die "gpg encryption failed: $(err_tail)"
    elif command -v openssl >/dev/null 2>&1; then
      local out="$outbase.tar.gz.enc"
      tar -cz "${excl[@]}" -C "$vault" . 2>/dev/null \
        | openssl enc -aes-256-cbc -pbkdf2 -salt -pass "pass:$pass" -out "$out" 2>"$errf" \
        && { rm -f "$errf"; echo "$out"; return 0; }
      rm -f "$out"
      die "openssl encryption failed: $(err_tail)"
    else
      rm -f "$errf"; die "--encrypt needs gpg or openssl; neither found"
    fi
  else
    local out="$outbase.tar.gz"
    tar -czf "$out" "${excl[@]}" -C "$vault" . 2>"$errf" && { rm -f "$errf"; echo "$out"; return 0; }
    # A failed tar (one unreadable file is enough) still leaves a file named like a
    # snapshot. Nothing ever rotates it, because rotate() only runs after a success,
    # so each failing night added one more until the destination filled up.
    rm -f "$out"
    die "tar failed: $(err_tail)"
  fi
}

mtime_of() { # <file> -> epoch seconds, or 0. GNU first, then BSD (PORTABILITY.md #1)
  local t
  t=$(stat -c %Y "$1" 2>/dev/null)
  case "$t" in ''|*[!0-9]*) t=$(stat -f %m "$1" 2>/dev/null) ;; esac
  case "$t" in ''|*[!0-9]*) t=0 ;; esac
  echo "$t"
}

valid_keep() { # <n> -> 0 when a whole number >= 1
  case "$1" in ''|*[!0-9]*) return 1 ;; esac
  [ "$1" -ge 1 ]
}

is_our_snapshot() { # <dest> <path> -> 0 when <path> is <dest>/vault-backup-<name> exactly
  # A prefix test, not a substring one: /backup must never claim the snapshots
  # of /mnt/usb/backup, and the name part may hold no further "/".
  local rest
  case "$2" in "$1/$ARCHIVE_STEM-"*) ;; *) return 1 ;; esac
  rest="${2#"$1/$ARCHIVE_STEM-"}"
  case "$rest" in ''|*/*) return 1 ;; esac
  return 0
}

record_file() { # <dest> -> this backup folder's own record file
  printf '%s.%s' "$RECORD" "$(printf '%s' "$1" | cksum | cut -d' ' -f1)"
}

record_snapshot() { # <dest> <path>
  ( umask 077; printf '%s\n' "$2" >> "$(record_file "$1")" ) 2>/dev/null || true
}

our_snapshots() { # <dest> -> every snapshot there, one path per line, newest first by mtime
  # What a listing of $dest can see PLUS every snapshot this tool recorded. A
  # launchd job on macOS cannot list iCloud Drive (the glob matches nothing,
  # silently) but can stat and delete a file by its exact path, so without the
  # record a scheduled run kept every snapshot: 18 of keep=7, 62 GB, on
  # 2026-11-14 (tickets#6500).
  local dest="$1" rec; rec="$(record_file "$1")"
  {
    ls -1 "$dest"/$ARCHIVE_STEM-* 2>/dev/null
    if [ -f "$rec" ]; then cat "$rec"; fi
  } | sort -u | while IFS= read -r f; do
    if is_our_snapshot "$dest" "$f" && [ -e "$f" ]; then
      printf '%s\t%s\n' "$(mtime_of "$f")" "$f"
    fi
  done | sort -rn | cut -f2-
}

rotate() { # <dest> <keep>
  # Delete past $keep by exact path; rewrite this folder's record with what is left.
  local dest="$1" keep="$2" rec tmp
  valid_keep "$keep" || { warn "keep must be a whole number of at least 1 (got '$keep'); nothing deleted"; return 0; }
  rec="$(record_file "$dest")"
  tmp="$rec.tmp.$$"
  our_snapshots "$dest" | {
    n=0; kept=""
    while IFS= read -r f; do
      n=$((n+1))
      if [ "$n" -le "$keep" ]; then
        kept="$kept$f
"
      elif ! err="$(rm -f "$f" 2>&1)" || [ -e "$f" ]; then
        warn "could not delete old snapshot: $f (${err##*: })"
        kept="$kept$f
"
      fi
    done
    (
      umask 077
      {
        if [ -f "$rec" ]; then  # another folder's lines, should two names collide
          while IFS= read -r line; do
            is_our_snapshot "$dest" "$line" || printf '%s\n' "$line"
          done < "$rec"
        fi
        printf '%s' "$kept"
      } > "$tmp"
    ) 2>/dev/null && mv -f "$tmp" "$rec" 2>/dev/null
    rm -f "$tmp" 2>/dev/null
  }
  return 0
}

free_old_copies() { # <dest>
  # In iCloud Drive every snapshot is on this Mac in full as well: a week of them
  # filled a disk twice (tickets#9182). Never fails the night, and runs once the
  # night is written down.
  our_snapshots "$1" | python3 "$SCRIPT_DIR/vault_backup_icloud.py" free "$1" || true
}

human_size() { # <file>
  # Byte size of $1, cross-platform. GNU/Linux `stat -c %s` first, then
  # BSD/macOS `stat -f %z`, validated -- see PORTABILITY.md #1. A `uname`
  # gate alone isn't validation: it says nothing about whether the chosen
  # stat call actually succeeded. Unknown -> empty input to awk, same as
  # this function already produced whenever its chosen stat call failed.
  local s
  s=$(stat -c %s "$1" 2>/dev/null)                        # GNU/Linux
  case "$s" in ''|*[!0-9]*) s=$(stat -f %z "$1" 2>/dev/null) ;; esac  # BSD/macOS
  case "$s" in ''|*[!0-9]*) s="" ;; esac  # neither gave a plain integer -> unknown
  printf '%s' "$s" \
    | awk '{ s=$1; u="B"; if(s>1073741824){s/=1073741824;u="GB"} else if(s>1048576){s/=1048576;u="MB"} else if(s>1024){s/=1024;u="KB"} printf "%.1f%s", s, u }'
}

# ============================ subcommands ============================

cmd_setup() {
  local vault="" dest="" encrypt=0 keep=7 schedule="daily" ex_given=() ext_given=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --vault) vault="$2"; shift 2;;
      --dest) dest="$2"; shift 2;;
      --encrypt) encrypt=1; shift;;
      --keep) keep="$2"; shift 2
              valid_keep "$keep" || die "--keep needs a whole number of at least 1 (got '$keep')";;
      --schedule) schedule="$2"; shift 2;;
      --exclude) ex_given+=("$2"); shift 2;;
      --exclude-ext) ext_given+=("$2"); shift 2;;
      *) die "unknown setup arg: $1";;
    esac
  done
  vault="$(resolve_vault "$vault")"
  say "${B}Backing up:${N} $vault"

  # Check every --exclude before anything is prompted or written. A typo would
  # otherwise only show up as the first snapshot trying to archive the very folder
  # that was meant to be left out.
  local ex rel ex_set=()
  for ex in ${ex_given[@]+"${ex_given[@]}"}; do
    rel="$(normalize_exclude "$ex" "$vault")" || die "unusable --exclude '$ex'"
    [ -e "$vault/$rel" ] || die "--exclude '$ex' is not in the vault (looked for $vault/$rel). Check the spelling."
    ex_set+=("$rel")
  done
  local ext_set=()
  for ex in ${ext_given[@]+"${ext_given[@]}"}; do
    rel="$(normalize_exclude_ext "$ex")" || die "unusable --exclude-ext '$ex'"
    ext_set+=("$rel")
  done

  # Destination — prompt if not given.
  if [ -z "$dest" ]; then
    say ""
    say "Where should the off-machine backup go? Give a folder you already have"
    say "somewhere OTHER than this machine's single disk — an external drive, or a"
    say "Google Drive / Dropbox / OneDrive folder (one daily file syncs fine; it is"
    say "the churning vault that must not go in cloud sync, not a single archive)."
    printf "Destination folder: "
    read -r dest
    [ -n "$dest" ] || die "no destination given"
  fi
  # Expand ~ and resolve.
  dest="${dest/#\~/$HOME}"
  mkdir -p "$dest" 2>/dev/null || die "could not create destination: $dest"
  dest="$(realpath_py "$dest")"

  # Refuse a destination INSIDE the vault — that is not off-machine at all.
  case "$dest/" in
    "$vault/"*) die "destination is inside the vault ($dest). Pick a folder off this machine.";;
  esac
  # Nudge (don't block) if the destination is not obviously off-machine.
  if printf '%s' "$dest" | grep -Eq '/(OneDrive|Dropbox|Google ?Drive|CloudStorage|Box|Mobile Documents)/|/Volumes/'; then
    ok "Destination looks off-machine (cloud folder or external volume)."
  else
    warn "Destination $dest may be on this same disk. That protects against accidental"
    warn "deletion but NOT against disk failure. An external drive or cloud folder is safer."
  fi

  local slug store_kind=""; slug="$(slug_for "$vault")"

  # Encryption passphrase (stored in keychain), if requested.
  if [ "$encrypt" = "1" ]; then
    command -v gpg >/dev/null 2>&1 || command -v openssl >/dev/null 2>&1 \
      || die "--encrypt needs gpg or openssl installed"
    local p1 p2
    # Do NOT promise the keychain here: whether one exists is not known until
    # store_passphrase() runs, a few lines down. Promising it at the moment the
    # user types the secret is the worst place to be wrong, so state the
    # conditional truth and let the WARN + `status` report what actually happened.
    printf "Set a backup passphrase (stored in your OS keychain when the machine has one): "
    read -rs p1; echo
    printf "Confirm passphrase: "
    read -rs p2; echo
    [ -n "$p1" ] || die "empty passphrase"
    [ "$p1" = "$p2" ] || die "passphrases do not match"
    store_kind="$(store_passphrase "$slug" "$p1")" \
      || die "could not store backup passphrase (see error above)"
    [ -n "$store_kind" ] || die "could not store backup passphrase (empty store kind)"
    ok "Passphrase stored ($store_kind). Daily runs read it from there, no prompt."
  fi

  # Persist config.
  conf_set "$vault" \
    "dest=$dest" "archive_stem=$ARCHIVE_STEM" "encrypt=$([ "$encrypt" = 1 ] && echo true || echo false)" \
    "keep=$keep" "keychain_account=$slug" "store_kind=$store_kind"
  if [ "${#ex_set[@]}" -gt 0 ]; then
    conf_set_excludes "$vault" excludes "${ex_set[@]}"
    ok "Left out of every snapshot: ${ex_set[*]}"
  fi
  if [ "${#ext_set[@]}" -gt 0 ]; then
    conf_set_excludes "$vault" exclude_exts "${ext_set[@]}"
    ok "File types left out of every snapshot: ${ext_set[*]}"
  fi
  ok "Saved config -> $CONF"

  # First snapshot immediately, so there is no configured-but-empty gap.
  say ""
  say "${B}Taking the first snapshot...${N}"
  cmd_run --vault "$vault" || die "first snapshot failed"

  # Schedule the daily run. install_schedule returns 0 ONLY when the OS scheduler
  # actually holds the job, so this success line is now a claim about launchd/cron
  # reality rather than about a file having been written. It also prints WHY it
  # could not schedule (never a bare "could not"), so a real user can act on it.
  if [ "$schedule" = "daily" ]; then
    if install_schedule "$vault" "$slug"; then
      ok "Daily backup scheduled (03:00 local), verified with the OS scheduler."
    else
      warn "No automatic schedule installed (reason above). Until that is fixed, run"
      warn "this yourself:  bash $0 run --vault \"$vault\""
    fi
  else
    say "No schedule installed (--schedule none). Run \`vault-backup.sh run\` when you want a snapshot."
  fi

  say ""
  ok "${B}Backup is live.${N} Now prove it restores (do this once):"
  say "    bash $0 verify --vault \"$vault\""
}

# ---------- only what changed, with restic (tickets#9182) ----------
# method: archive (default) | trial (archive as always, plus a restic copy that is restored and compared)
#         | restic (restic only; allowed once a trial has restored and matched).
pass_command() { # <slug> <store-kind> -> the command restic runs itself to read the passphrase
  case "$2" in
    keychain)    printf 'security find-generic-password -a "%s" -s "%s" -w' "$1" "$KEYCHAIN_SERVICE";;
    secret-tool) printf 'secret-tool lookup service "%s" account "%s"' "$KEYCHAIN_SERVICE" "$1";;
    file:*)      printf 'cat "%s"' "${2#file:}";;
    *)           return 1;;
  esac
}

restic_py() { # <run|compare|free> <vault> -> 0 ok, 3 restic not installed, 1 failed
  local action="$1" vault="$2" dest slug kind cmd keep name e args=()
  dest="$(conf_get "$vault" dest)"; kind="$(conf_get "$vault" store_kind)"
  slug="$(conf_get "$vault" keychain_account)"; [ -n "$slug" ] || slug="$(slug_for "$vault")"
  cmd="$(pass_command "$slug" "$kind")" || { warn "restic needs an encrypted backup: re-run setup with --encrypt" >&2; return 1; }
  keep="$(conf_get "$vault" keep)"; [ -n "$keep" ] || keep=7
  build_excludes "$vault"
  for e in "${EXCL[@]}"; do args+=("--exclude=${e#--exclude=}"); done
  name="restic-store-$slug"  # never "$ARCHIVE_STEM-*": rotate() counts those
  python3 "$SCRIPT_DIR/vault_backup_restic.py" "$action" --vault "$vault" --copy "$dest/$name" \
    --store "${VAULT_BACKUP_STORE_DIR:-$HOME/.local/share/ai-brain-starter/backup-store}/$slug" \
    --keep "$keep" --password-command "$cmd" "${args[@]}"
}

restic_trial() { # <vault>: copy with restic, restore it from the copy alone, compare. Never fails the night.
  local vault="$1"
  restic_py run "$vault" && restic_py compare "$vault" \
    && { conf_set "$vault" "restic_proven=$(iso_now)"; ok "restic is proven for this vault. To use it: bash $0 use restic --vault \"$vault\""; return 0; }
  warn "the restic trial did not pass (above). The usual backup is not affected."
  return 1
}

cmd_use() {
  local method="${1:-}" vault=""; shift 2>/dev/null || true
  while [ $# -gt 0 ]; do case "$1" in --vault) vault="$2"; shift 2;; *) shift;; esac; done
  vault="$(resolve_vault "$vault")"
  [ -n "$(conf_get "$vault" dest)" ] || die "vault not configured. Run setup first."
  case "$method" in
    archive|trial) ;;
    restic) [ -n "$(conf_get "$vault" restic_proven)" ] \
              || die "not yet: a restic copy has to be restored and match first. Run: bash $0 use trial, then bash $0 run";;
    *) die "use archive, trial or restic";;
  esac
  conf_set "$vault" "method=$method"
  ok "Method for $vault: $method"
}

cmd_run() {
  local vault=""
  while [ $# -gt 0 ]; do case "$1" in --vault) vault="$2"; shift 2;; *) shift;; esac; done
  vault="$(resolve_vault "$vault")"
  local dest; dest="$(conf_get "$vault" dest)"
  [ -n "$dest" ] || die "vault not configured for backup. Run: bash $0 setup --vault \"$vault\""
  [ -d "$dest" ] || die "backup destination is unreachable: $dest (external disk unplugged?)"
  local enc encbool keep slug kind
  encbool="$(conf_get "$vault" encrypt)"; enc=$([ "$encbool" = "True" ] || [ "$encbool" = "true" ] && echo 1 || echo 0)
  keep="$(conf_get "$vault" keep)"; [ -n "$keep" ] || keep=7
  slug="$(conf_get "$vault" keychain_account)"; [ -n "$slug" ] || slug="$(slug_for "$vault")"
  kind="$(conf_get "$vault" store_kind)"

  local method; method="$(conf_get "$vault" method)"
  if [ "$method" = "restic" ]; then
    local rc=0; restic_py run "$vault" || rc=$?
    if [ "$rc" = 0 ]; then
      restic_py free "$vault" || true
      conf_set "$vault" "last=$(iso_now)"
      ( umask 077; iso_now > "$MARKER" ) 2>/dev/null || true
      free_old_copies "$dest"  # the whole archives from before
      return 0
    fi
    [ "$rc" = 3 ] || exit 1
    warn "restic is missing, so tonight's backup is a whole archive as before."
  fi

  local stamp outbase out
  stamp="$(date +%Y%m%d-%H%M%S)"
  outbase="$dest/$ARCHIVE_STEM-$stamp"
  out="$(make_archive "$vault" "$outbase" "$enc" "$slug" "$kind")" || exit 1

  # Integrity sanity-check before declaring success.
  local sz; sz="$(human_size "$out")"
  if [ "$enc" = "0" ]; then
    tar -tzf "$out" >/dev/null 2>&1 || { rm -f "$out"; die "archive failed integrity check (corrupt tar.gz)"; }
  else
    # Can't list without decrypting; assert it is non-trivially sized.
    # Byte size of $out, cross-platform, GNU-first + validated (same pattern
    # as human_size() above; see PORTABILITY.md #1). Unknown size still
    # reads as "0" via the ${bytes:-0} default below, same fail-closed
    # intent as before: an unverifiable fresh backup is treated the same as
    # a suspiciously small one, and removed rather than trusted.
    local bytes
    bytes=$(stat -c %s "$out" 2>/dev/null)                        # GNU/Linux
    case "$bytes" in ''|*[!0-9]*) bytes=$(stat -f %z "$out" 2>/dev/null) ;; esac  # BSD/macOS
    case "$bytes" in ''|*[!0-9]*) bytes="" ;; esac  # neither gave a plain integer -> unknown
    [ "${bytes:-0}" -gt 256 ] || { rm -f "$out"; die "encrypted archive is suspiciously small"; }
  fi

  record_snapshot "$dest" "$out"
  rotate "$dest" "$keep"
  conf_set "$vault" "last=$(iso_now)"
  ( umask 077; iso_now > "$MARKER" ) 2>/dev/null || true
  ok "Snapshot: $out ($sz)"
  free_old_copies "$dest"
  [ "$method" != "trial" ] || restic_trial "$vault" || true
}

cmd_verify() {
  local vault=""
  while [ $# -gt 0 ]; do case "$1" in --vault) vault="$2"; shift 2;; *) shift;; esac; done
  vault="$(resolve_vault "$vault")"
  local dest; dest="$(conf_get "$vault" dest)"
  [ -n "$dest" ] || die "vault not configured. Run setup first."
  if [ "$(conf_get "$vault" method)" = "restic" ]; then
    restic_py compare "$vault" && { conf_set "$vault" "last_verify=$(iso_now)"; return 0; }
    die "restore FAILED (above)"
  fi
  local newest
  newest="$(ls -1t "$dest"/$ARCHIVE_STEM-* 2>/dev/null | head -1)"
  [ -n "$newest" ] || die "no snapshot found in $dest. Run: bash $0 run --vault \"$vault\""

  local tmp; tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' RETURN
  say "Restoring ${B}$newest${N} to a temp dir to prove it actually works..."

  case "$newest" in
    *.tar.gz)
      tar -xzf "$newest" -C "$tmp" 2>/dev/null || die "restore FAILED: archive did not extract" ;;
    *.tar.gz.gpg)
      local slug kind pass; slug="$(conf_get "$vault" keychain_account)"; kind="$(conf_get "$vault" store_kind)"
      pass="$(get_passphrase "$slug" "$kind")"; [ -n "$pass" ] || die "no passphrase to decrypt"
      gpg --batch --yes --pinentry-mode loopback --passphrase "$pass" -d "$newest" 2>/dev/null \
        | tar -xz -C "$tmp" 2>/dev/null || die "restore FAILED: could not decrypt + extract" ;;
    *.tar.gz.enc)
      local slug kind pass; slug="$(conf_get "$vault" keychain_account)"; kind="$(conf_get "$vault" store_kind)"
      pass="$(get_passphrase "$slug" "$kind")"; [ -n "$pass" ] || die "no passphrase to decrypt"
      openssl enc -d -aes-256-cbc -pbkdf2 -pass "pass:$pass" -in "$newest" 2>/dev/null \
        | tar -xz -C "$tmp" 2>/dev/null || die "restore FAILED: could not decrypt + extract" ;;
    *) die "unrecognized archive type: $newest" ;;
  esac

  local count; count="$(find "$tmp" -type f 2>/dev/null | wc -l | tr -d ' ')"
  [ "$count" -gt 0 ] || die "restore produced ZERO files — the backup is empty/broken"
  # Prefer a meaningful sentinel if the vault has one.
  local sentinel=""
  [ -f "$tmp/CLAUDE.md" ] && sentinel="CLAUDE.md"
  conf_set "$vault" "last_verify=$(iso_now)"
  ok "Restore verified: extracted $count file(s)${sentinel:+, $sentinel present}. Your backup actually restores."
}

# The REACHABLE repair path for the daily schedule.
#
# `install_schedule` self-heals, but for most of this fix's life it had exactly
# ONE caller: `cmd_setup`. That means the repair only ever fired for someone who
# chose to re-run setup — while the population carrying a dead schedule is
# precisely the population that never does. A capability with no production
# caller that the affected user actually reaches is not shipped. (MYC-3528 work
# item 2.)
#
# Non-interactive and cheap on purpose: no prompts, no snapshot, no config
# rewrite — so a hook, a cron line, or a human can run it safely and often.
# Exits non-zero when the schedule is NOT installed and could not be repaired,
# so a caller can branch on it instead of parsing prose.
cmd_schedule() {
  local vault=""
  while [ $# -gt 0 ]; do case "$1" in --vault) vault="$2"; shift 2;; *) shift;; esac; done
  vault="$(resolve_vault "$vault")"
  local dest; dest="$(conf_get "$vault" dest)"
  [ -n "$dest" ] || die "vault not configured for backup. Run: bash $0 setup --vault \"$vault\""
  local slug; slug="$(conf_get "$vault" keychain_account)"; [ -n "$slug" ] || slug="$(slug_for "$vault")"

  if install_schedule "$vault" "$slug"; then
    ok "Daily backup schedule is installed and held by the OS scheduler (03:00 local)."
  else
    warn "The daily backup schedule is NOT installed (reason above)."
    warn "Snapshots will only happen when you run:  bash $0 run --vault \"$vault\""
    return 1
  fi
}

cmd_status() {
  local vault="" enc_on=0
  while [ $# -gt 0 ]; do case "$1" in --vault) vault="$2"; shift 2;; *) shift;; esac; done
  vault="$(resolve_vault "$vault")"
  say "${B}Vault:${N} $vault"
  local dest; dest="$(conf_get "$vault" dest)"
  if [ -z "$dest" ]; then
    warn "No backup configured for this vault."
    say  "Set one up: bash $0 setup --vault \"$vault\""
  else
    say "${B}Destination:${N} $dest $([ -d "$dest" ] && echo "(reachable)" || echo "${R}(UNREACHABLE)${N}")"
    say "${B}Encrypted:${N}   $(conf_get "$vault" encrypt)    ${B}Keep:${N} $(conf_get "$vault" keep)"
    # What a snapshot does NOT contain is as much a part of the posture as where it goes.
    local left; left="$(conf_get_excludes "$vault" | paste -sd '|' - | sed 's/|/, /g')"
    [ -z "$left" ] || say "${B}Left out:${N}     $left"
    local left_ext; left_ext="$(conf_get_excludes "$vault" exclude_exts | sed 's/^/*./' | paste -sd '|' - | sed 's/|/, /g')"
    [ -z "$left_ext" ] || say "${B}File types:${N}   $left_ext left out"
    # Where the passphrase lives is part of the security posture, not a setup
    # detail. "Encrypted: true" on its own reads as safe even when the key fell
    # back to a file on the same disk as the backup. The setup-time warning is a
    # one-shot the user scrolls past; status is the surface they come back to, so
    # report the store kind every time and mark the fallback as weaker.
    # conf_get renders the JSON bool through python, so this reads "True", not
    # "true". Match every plausible spelling: a strict compare here fails open
    # (the line silently never prints) and looks exactly like a healthy status.
    case "$(conf_get "$vault" encrypt)" in true|True|TRUE|1|yes) enc_on=1;; *) enc_on=0;; esac
    if [ "$enc_on" = 1 ]; then
      local skind; skind="$(conf_get "$vault" store_kind)"
      case "$skind" in
        keychain|secret-tool|dpapi)
          say "${B}Passphrase:${N}  OS keychain ($skind)" ;;
        file:*)
          warn "Passphrase:  ${skind#file:}"
          warn "             chmod-600 file, NOT an OS keychain. Weaker: anyone who can"
          warn "             read your home dir can decrypt the backups. Install a keychain"
          warn "             (macOS: built in; Linux: libsecret/secret-tool) and re-run setup." ;;
        "")
          warn "Passphrase:  unknown (no store_kind recorded) - re-run setup to repair" ;;
        *)
          say "${B}Passphrase:${N}  $skind" ;;
      esac
    fi
    local last lastv n
    last="$(conf_get "$vault" last)"; lastv="$(conf_get "$vault" last_verify)"
    n="$(ls -1 "$dest"/$ARCHIVE_STEM-* 2>/dev/null | wc -l | tr -d ' ')"
    local where; where="$(our_snapshots "$dest" | python3 "$SCRIPT_DIR/vault_backup_icloud.py" count "$dest" 2>/dev/null)"
    say "${B}Snapshots:${N}   ${n:-0} in destination${where:+ ($where)}"
    local m; m="$(conf_get "$vault" method)"
    [ -z "$m" ] || say "${B}Method:${N}      $m (restic proven: $(conf_get "$vault" restic_proven | grep . || echo never))"
    say "${B}Last run:${N}    ${last:-never}"
    say "${B}Last verify:${N} ${lastv:-never  (run: bash $0 verify)}"
  fi
  # Canonical verdict from the single source of truth.
  local checker; checker="$(cd "$(dirname "$0")" && pwd)/check-vault-backup.py"
  # `|| true` here discarded the verdict of the single source of truth, so
  # `status` exited 0 over an unreachable destination or a never-verified
  # backup. This file's own cmd_schedule documents the opposite policy --
  # "Exits non-zero ... so a caller can branch on it instead of parsing prose"
  # -- and a cron line branching on `status` was silently getting green.
  local _verdict=0
  if [ -f "$checker" ]; then
    say ""
    python3 "$checker" "$vault" || _verdict=$?
  fi
  return "$_verdict"
}

# ---------- scheduling ----------
#
# THE CLASS THIS GUARDS AGAINST: "registered but dead" — every layer reports
# success over a schedule that can never fire. It shipped once on the Windows
# side (a task registered with `-File ""`; 25 days, zero snapshots, while setup
# printed "Backup is live"), was fixed there in #410/#453, and the SAME class had
# a live instance on both branches below. A schedule is only installed when the
# OS's scheduler actually holds it — writing the file is not installing it.
# (MYC-3528)

# WRITE the launchd job file. Built by python3's plistlib, NOT by a heredoc.
#
# The vault path is USER DATA: an `&`, `<` or `>` anywhere in it (a vault at
# "R & D Vault") made the old heredoc emit a plist that is not well-formed XML,
# so launchd refused to load it — while the FILE still existed, which was all
# the old success check looked at. Measured: `plutil -lint` exits 1 ("unknown
# ampersand-escape sequence") and plistlib raises ExpatError on that plist.
#
# The first fix here escaped the three characters in shell with `${s//&/&amp;}`.
# That was WRONG on a modern bash and nobody local could see it: since bash 5.2,
# a bare `&` in the REPLACEMENT half of `${var//pat/repl}` expands to the text
# that matched (ksh93 behaviour), so `${s//</&lt;}` yields `<lt;`. macOS ships
# bash 3.2, which has no such rule, so it passed on every local run and failed
# only on CI's ubuntu bash 5.2. The `&`→`&amp;` line survived by pure accident,
# because there the matched text IS `&`.
#
# So: do not hand-write XML from the shell at all. plistlib serialises a dict and
# cannot get escaping wrong, in any bash, on any platform. The read-back
# validator below already uses plistlib, so writer and reader now share one
# implementation of the format. (MYC-3528)
write_backup_plist() { # <plist> <label> <self> <vault> <logfile> -> 0 on success
  python3 - "$1" "$2" "$3" "$4" "$5" <<'PY'
import plistlib, sys
path, label, self_path, vault, logfile = sys.argv[1:6]
job = {
    "Label": label,
    "ProgramArguments": ["/bin/bash", self_path, "run", "--vault", vault],
    "StartCalendarInterval": {"Hour": 3, "Minute": 0},
    "StandardErrorPath": logfile,
    "StandardOutPath": logfile,
}
with open(path, "wb") as fh:
    plistlib.dump(job, fh)
PY
}

# Read a written plist BACK and report what is wrong with it, one problem per
# line; empty output means healthy. Parses the file only — no launchctl — so it
# is portable and unit-testable on any platform (CI is ubuntu, where `plutil`
# does not exist; plistlib ships with the python3 this repo already requires).
plist_problems() { # <plist> <label> <self> <vault> -> problem lines on stdout
  python3 - "$1" "$2" "$3" "$4" <<'PY'
import os, plistlib, sys
path, label, self_path, vault = sys.argv[1:5]
if not os.path.isfile(path):
    print("no launchd job file at %s" % path); raise SystemExit(0)
try:
    with open(path, "rb") as fh:
        d = plistlib.load(fh)
except Exception as e:
    # The reproducible case: an unescaped & / < / > from the vault path.
    print("not a readable plist (%s: %s)" % (type(e).__name__, e)); raise SystemExit(0)
if d.get("Label") != label:
    print("Label is %r, expected %r" % (d.get("Label"), label))
args = d.get("ProgramArguments") or []
if len(args) < 5:
    print("ProgramArguments is not a backup run: %r" % (args,))
    raise SystemExit(0)
if not args[1] or not os.path.isfile(args[1]):
    # A relocated repo leaves a job pointing at a script that is gone. launchd
    # keeps the job loaded and fails it nightly.
    print("the script it would run is missing: %r" % (args[1],))
elif os.path.realpath(args[1]) != os.path.realpath(self_path):
    print("points at a different script: %r (this one is %r)" % (args[1], self_path))
if args[-1] != vault:
    print("points at a different vault: %r (expected %r)" % (args[-1], vault))
PY
}

# Does launchd ACTUALLY hold this job? The check the old code never made.
# Measured on macOS (Darwin 25.5): `launchctl print gui/<uid>/<label>` exits 0
# when the service is loaded and 113 ("Could not find service ... in domain")
# when it is not. `launchctl list <label>` behaves identically and covers the
# older `launchctl load` path, so try both before concluding it is absent.
launchd_job_loaded() { # <label> -> 0 if launchd holds it
  local label="$1" uid; uid="$(id -u)"
  launchctl print "gui/$uid/$label" >/dev/null 2>&1 && return 0
  launchctl list "$label" >/dev/null 2>&1
}

# Decide the crontab this vault should have, given the one it currently has.
# stdout + exit 0 = install this crontab. Exit 3 = already exactly right, no-op.
# Any line for THIS vault that is not byte-identical to the wanted line is
# REPLACED, not kept: the old code returned success on the mere PRESENCE of the
# vault path, so a relocated repo left a line invoking a script that no longer
# exists — cron ran it nightly, it failed nightly, and setup called that "live".
cron_plan() { # <current-crontab> <wanted-line> <vault> -> new crontab on stdout
  python3 - "$1" "$2" "$3" <<'PY'
import sys
cur, want, vault = sys.argv[1], sys.argv[2], sys.argv[3]
# Identify lines belonging to THIS vault by its exact --vault argument, so a
# second vault's schedule is never disturbed. Deliberately NOT the whole tail of
# the wanted line: a hand-edited entry with a different log redirect would then
# fail to match, and we would APPEND a second nightly job for the same vault
# instead of replacing the one that is already there.
marker = "--vault '%s'" % vault
kept, already = [], False
for ln in cur.splitlines():
    if marker in ln:
        if ln.strip() == want.strip():
            already = True
            kept.append(ln)
        continue          # stale form / dead path: drop, the fresh line replaces it
    kept.append(ln)
if already:
    raise SystemExit(3)
kept = [l for l in kept if l.strip()]
kept.append(want)
sys.stdout.write("\n".join(kept) + "\n")
PY
}

install_schedule() { # <vault> <slug>  -> 0 ONLY when the OS scheduler holds the job
  local vault="$1" slug="$2" self
  self="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
  case "$(uname)" in
    Darwin)
      local label="com.ai-brain-starter.vault-backup.$slug"
      local plist="$HOME/Library/LaunchAgents/$label.plist"
      local uid; uid="$(id -u)"
      local problems

      # SELF-HEAL, parallel to the Windows task fix (#453). An install that ran
      # setup before this fix may carry a plist launchd never loaded, and nothing
      # in the product ever looked at it again. Healthy AND loaded -> leave it
      # alone. Otherwise rewrite and re-bootstrap in place: idempotent, no
      # prompt, because the user already consented to a daily backup.
      problems="$(plist_problems "$plist" "$label" "$self" "$vault")"
      if [ -z "$problems" ] && launchd_job_loaded "$label"; then
        return 0
      fi
      if [ -f "$plist" ]; then
        warn "Existing daily-backup job needs repair:"
        if [ -n "$problems" ]; then
          printf '%s\n' "$problems" | while IFS= read -r p; do warn "  $p"; done
        else
          warn "  the job file is fine but launchd is not running it"
        fi
      fi

      mkdir -p "$HOME/Library/LaunchAgents" 2>/dev/null \
        || { warn "could not create $HOME/Library/LaunchAgents"; return 1; }
      write_backup_plist "$plist" "$label" "$self" "$vault" \
        "$HOME/.claude/.vault-backup.log" \
        || { warn "could not write the daily-backup job file at $plist"; return 1; }

      # Prove what we just wrote is loadable BEFORE asking launchd for it, so the
      # failure names the real cause instead of launchctl's generic refusal.
      problems="$(plist_problems "$plist" "$label" "$self" "$vault")"
      if [ -n "$problems" ]; then
        warn "the daily-backup job file this wrote is not usable:"
        printf '%s\n' "$problems" | while IFS= read -r p; do warn "  $p"; done
        return 1
      fi

      # Unload any prior registration first: bootstrap refuses a label it
      # already holds, and that refusal is how a BROKEN job survived a repair.
      launchctl bootout "gui/$uid/$label" >/dev/null 2>&1 || true
      local errf; errf="$(mktemp)"
      launchctl bootstrap "gui/$uid" "$plist" 2>"$errf" \
        || launchctl load "$plist" 2>>"$errf" || true

      # THE check: launchd's own answer, not the filesystem's.
      if ! launchd_job_loaded "$label"; then
        warn "launchd did not load the daily-backup job ($label):"
        warn "  $(tr '\n' ' ' < "$errf" 2>/dev/null | sed 's/  */ /g; s/^ *//; s/ *$//')"
        warn "  the job file is at $plist"
        rm -f "$errf"
        return 1
      fi
      rm -f "$errf"
      ;;
    Linux)
      command -v crontab >/dev/null 2>&1 \
        || { warn "no crontab command found; cannot install a daily schedule"; return 1; }
      local line="0 3 * * * /bin/bash $self run --vault '$vault' >> \$HOME/.claude/.vault-backup.log 2>&1"
      local cur newtab rc
      cur="$(crontab -l 2>/dev/null)"
      newtab="$(cron_plan "$cur" "$line" "$vault")"; rc=$?
      [ "$rc" = 3 ] && return 0
      [ "$rc" = 0 ] || { warn "could not work out the crontab update for this vault"; return 1; }

      local errf; errf="$(mktemp)"
      if ! printf '%s' "$newtab" | crontab - 2>"$errf"; then
        warn "crontab refused the daily-backup entry:"
        warn "  $(tr '\n' ' ' < "$errf" 2>/dev/null | sed 's/  */ /g; s/^ *//; s/ *$//')"
        rm -f "$errf"
        return 1
      fi
      rm -f "$errf"
      # Read it back. A write that returned 0 without landing is this same class.
      # Matched on the invocation rather than the whole line: some cron
      # implementations prepend a header or normalise whitespace, and an exact
      # whole-line match would then report failure over a schedule that is fine.
      # (Whether the cron DAEMON is running is a separate, inherent-to-cron
      # caveat — true of every cron consumer — and deliberately not asserted.)
      if ! crontab -l 2>/dev/null | grep -Fq -- "$self run --vault '$vault'"; then
        warn "the crontab entry did not land; cron did not keep it"
        return 1
      fi
      ;;
    *) warn "no supported scheduler on $(uname); install a daily job yourself"; return 1;;
  esac
}

# ============================ dispatch ============================
# Only dispatch when RUN, not when SOURCED. Sourcing exposes the schedule
# validators (plist_problems, cron_plan, write_backup_plist) to the self-test on ANY
# platform — which is the only way the Darwin branch's logic gets covered on the
# ubuntu CI runner, and the Linux branch's on a Mac. When executed normally,
# $0 and ${BASH_SOURCE[0]} are the same string, so behaviour is unchanged.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  CMD="${1:-status}"; shift 2>/dev/null || true
  case "$CMD" in
    setup)    cmd_setup "$@";;
    run)      cmd_run "$@";;
    verify)   cmd_verify "$@";;
    status)   cmd_status "$@";;
    schedule) cmd_schedule "$@";;
    use)      cmd_use "$@";;
    -h|--help|help)
      sed -n '2,51p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "unknown command: $CMD (use setup|run|verify|status|schedule|use)";;
  esac
fi
