#!/usr/bin/env bash
# Round-trip self-test for vault-backup.sh.
# A backup you have never restored is a hope, not a backup — so this proves the
# whole loop on a fixture vault: setup -> ONE archive -> exhaust excluded ->
# detector flips to BACKED_UP -> a real restore extracts the notes back ->
# rotation honors --keep -> (if gpg/openssl) the encrypted path round-trips too.
# Run: bash scripts/test-vault-backup-roundtrip.sh
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKUP="$HERE/vault-backup.sh"
CHECK="$HERE/check-vault-backup.py"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
export VAULT_BACKUP_CONF="$ROOT/conf.json"
export VAULT_BACKUP_MARKER="$ROOT/marker"
fails=0
pass() { echo "PASS  $1"; }
fail() { echo "FAIL  $1"; fails=$((fails+1)); }

# ---- fixture vault: real notes + machine-exhaust that MUST be excluded ----
V="$ROOT/Brain"
mkdir -p "$V/⚙️ Meta" "$V/.claude/worktrees/scratch" "$V/.smart-env" "$V/.codegraph"
printf '# CLAUDE.md\nbrain memory\n' > "$V/CLAUDE.md"
printf 'a private journal entry\n'   > "$V/journal.md"
printf 'EXHAUST-should-not-appear\n' > "$V/.claude/worktrees/scratch/junk.md"
printf 'EXHAUST-cache\n'             > "$V/.smart-env/cache.bin"
# Nested exhaust: these caches sit next to whatever code made them, not at the
# vault root. GNU tar anchors "./__pycache__" to the root, so they leaked there.
mkdir -p "$V/⚙️ Meta/scripts/__pycache__" "$V/projects/app/node_modules/pkg"
printf 'EXHAUST-nested-pyc\n'        > "$V/⚙️ Meta/scripts/__pycache__/tool.cpython-312.pyc"
printf 'EXHAUST-nested-node\n'       > "$V/projects/app/node_modules/pkg/index.js"
printf 'print("kept")\n'             > "$V/⚙️ Meta/scripts/tool.py"
printf 'a note, not a cache\n'       > "$V/projects/node_modules notes.md"
DEST="$ROOT/dest"

# ---- 1. setup (non-interactive: --dest given, no encrypt, no schedule) ----
bash "$BACKUP" setup --vault "$V" --dest "$DEST" --schedule none >/dev/null 2>&1 \
  && pass "setup ran" || fail "setup failed"

# ---- 2. exactly ONE archive, and it is a single .tar.gz file ----
n=$(ls -1 "$DEST"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$n" = "1" ] && pass "exactly one archive written ($n)" || fail "expected 1 archive, got $n"
arc=$(ls -1 "$DEST"/vault-backup-* 2>/dev/null | head -1)
case "$arc" in *.tar.gz) pass "archive is a single .tar.gz" ;; *) fail "archive not .tar.gz: $arc" ;; esac

# ---- 3. notes present, machine-exhaust EXCLUDED ----
listing="$(tar -tzf "$arc" 2>/dev/null)"
printf '%s\n' "$listing" | grep -q './CLAUDE.md'  && pass "CLAUDE.md is in the archive" || fail "CLAUDE.md missing from archive"
printf '%s\n' "$listing" | grep -q './journal.md' && pass "journal.md is in the archive" || fail "journal.md missing"
if printf '%s\n' "$listing" | grep -q 'worktrees\|smart-env\|codegraph'; then
  fail "machine-exhaust leaked into the archive"
else
  pass "machine-exhaust (.claude/worktrees, .smart-env, .codegraph) excluded"
fi
if printf '%s\n' "$listing" | grep -q '/__pycache__/\|/node_modules/'; then
  fail "nested machine-exhaust (__pycache__, node_modules below the root) leaked into the archive"
else
  pass "nested machine-exhaust (__pycache__, node_modules below the root) excluded"
fi
if printf '%s\n' "$listing" | grep -q 'scripts/tool.py' \
   && printf '%s\n' "$listing" | grep -q 'projects/node_modules notes.md'; then
  pass "files beside the excluded folders are kept, 'node_modules notes.md' included"
else
  fail "a file beside an excluded folder went missing from the archive"
fi

# ---- 4. detector now says BACKED_UP (exit 0) ----
verdict="$(python3 "$CHECK" --porcelain "$V" 2>/dev/null)"; rc=$?
case "$verdict" in BACKED_UP:vault-backup*) pass "detector -> $verdict (rc=$rc)";; *) fail "detector wrong: $verdict (rc=$rc)";; esac

# ---- 4b. `status` PROPAGATES the detector's verdict ----
# Negative control for the `|| true` that used to discard it. `status` ran the
# canonical detector and threw its exit code away, so a cron line branching on
# `vault-backup.sh status` saw green over an unreachable destination or a vault
# with no backup at all -- while cmd_schedule in the same file documents the
# opposite policy ("Exits non-zero ... so a caller can branch on it instead of
# parsing prose"). Both directions are asserted: a configured vault must exit
# 0, an unconfigured one must not, or the pair proves nothing.
rc=0; bash "$BACKUP" status --vault "$V" >/dev/null 2>&1 || rc=$?
[ "$rc" -eq 0 ] && pass "status exits 0 for a backed-up vault" \
  || fail "status exited $rc for a vault that IS backed up"

UNBACKED="$ROOT/unbacked"; mkdir -p "$UNBACKED"
printf '# no backup here\n' > "$UNBACKED/CLAUDE.md"
rc=0; bash "$BACKUP" status --vault "$UNBACKED" >/dev/null 2>&1 || rc=$?
if [ "$rc" -ne 0 ]; then
  pass "status propagates the detector's non-zero verdict (rc=$rc)"
else
  fail "status exited 0 for a vault with NO backup -- the detector's verdict is being discarded again"
fi

# ---- 5. a REAL restore extracts the notes back ----
out="$(bash "$BACKUP" verify --vault "$V" 2>&1)"
echo "$out" | grep -q "Restore verified" && pass "verify reports a successful restore" || fail "verify did not confirm: $out"
# last_verify recorded
lv="$(python3 -c "import json;print((json.load(open('$VAULT_BACKUP_CONF')).get('vaults',{}).get('$(python3 -c "import os;print(os.path.realpath('$V'))")',{}) or {}).get('last_verify',''))" 2>/dev/null)"
[ -n "$lv" ] && pass "last_verify recorded ($lv)" || fail "last_verify not recorded"

# ---- 6. rotation honors --keep ----
# Pre-seed 5 older dummy archives, set keep=2, run once -> at most 2 remain.
for i in 1 2 3 4 5; do : > "$DEST/vault-backup-2000010$i-000000.tar.gz"; done
python3 - "$VAULT_BACKUP_CONF" "$(python3 -c "import os;print(os.path.realpath('$V'))")" <<'PY'
import json,sys
c=json.load(open(sys.argv[1])); c['vaults'][sys.argv[2]]['keep']=2; json.dump(c,open(sys.argv[1],'w'))
PY
sleep 1
bash "$BACKUP" run --vault "$V" >/dev/null 2>&1
left=$(ls -1 "$DEST"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$left" -le 2 ] && pass "rotation kept <= keep (=2): $left remain" || fail "rotation kept too many: $left"

# ---- 6b. rotation still honors --keep when the folder cannot be LISTED ----
# A launchd job on macOS cannot list iCloud Drive but can write, stat and delete
# a file by its exact path; rotate() then found nothing and kept every snapshot
# (18 of keep=7, 62 GB, tickets#6500). A write+search-only folder (0300)
# reproduces that: create and delete by path work, listing fails.
V6="$ROOT/Brain6"; D6="$ROOT/dest6"
mkdir -p "$V6"; printf 'note\n' > "$V6/n.md"
bash "$BACKUP" setup --vault "$V6" --dest "$D6" --schedule none >/dev/null 2>&1
python3 - "$VAULT_BACKUP_CONF" "$(python3 -c "import os;print(os.path.realpath('$V6'))")" <<'PY2'
import json,sys
c=json.load(open(sys.argv[1])); c['vaults'][sys.argv[2]]['keep']=2; json.dump(c,open(sys.argv[1],'w'))
PY2
chmod 0300 "$D6"
if ls "$D6"/ >/dev/null 2>&1; then
  echo "SKIP  6b: this user can list a 0300 folder (root?), so the unlistable case cannot be reproduced"
else
  for i in 1 2 3; do sleep 1; bash "$BACKUP" run --vault "$V6" >/dev/null 2>&1; done
  chmod 0700 "$D6"
  left6=$(ls -1 "$D6"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
  [ "$left6" = "2" ] && pass "rotation keeps exactly keep (=2) when the folder cannot be listed" \
    || fail "unlistable folder: expected 2 snapshots, found $left6"
fi
chmod 0700 "$D6" 2>/dev/null

setkeep() { # <vault> <keep>
  python3 - "$VAULT_BACKUP_CONF" "$(python3 -c "import os,sys;print(os.path.realpath(sys.argv[1]))" "$1")" "$2" <<'PY2'
import json,sys
c=json.load(open(sys.argv[1])); c['vaults'][sys.argv[2]]['keep']=sys.argv[3] if not sys.argv[3].isdigit() else int(sys.argv[3]); json.dump(c,open(sys.argv[1],'w'))
PY2
}

# ---- 6c. a folder whose path ENDS with another folder's path keeps its snapshots ----
# The record is shared, so rotate must match a destination exactly, not as a
# substring: /backup must never claim /mnt/usb/backup's snapshots.
# Resolved path: the script stores real paths (macOS /var is /private/var).
RROOT="$(cd "$ROOT" && pwd -P)"
VA="$RROOT/BrainA"; VB="$RROOT/BrainB"; mkdir -p "$VA" "$VB"
printf 'a\n' > "$VA/a.md"; printf 'b\n' > "$VB/b.md"
DA="$RROOT/Users/ade/Backups"; DB="$RROOT/Volumes/Mirror$RROOT/Users/ade/Backups"
bash "$BACKUP" setup --vault "$VB" --dest "$DB" --schedule none >/dev/null 2>&1
sleep 1; bash "$BACKUP" run --vault "$VB" >/dev/null 2>&1
bash "$BACKUP" setup --vault "$VA" --dest "$DA" --keep 1 --schedule none >/dev/null 2>&1
sleep 1; bash "$BACKUP" run --vault "$VA" >/dev/null 2>&1
nb=$(ls -1 "$DB"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
na=$(ls -1 "$DA"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$nb" = "2" ] && [ "$na" = "1" ] \
  && pass "rotation never touches a destination whose path merely contains this one" \
  || fail "prefix collision: $DB has $nb (want 2), $DA has $na (want 1)"

# ---- 6d. a keep that is not a whole number >= 1 deletes nothing ----
if bash "$BACKUP" setup --vault "$VA" --dest "$DA" --keep seven --schedule none >/dev/null 2>&1; then
  fail "setup accepted --keep seven"
else
  pass "setup refuses --keep that is not a whole number"
fi
setkeep "$VA" seven
sleep 1; bash "$BACKUP" run --vault "$VA" >/dev/null 2>&1
na=$(ls -1 "$DA"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$na" -ge 2 ] && pass "a bad keep in the config deletes nothing ($na kept)" \
  || fail "a bad keep deleted snapshots: $na left"
perms=""; nrec=0
for r in "$VAULT_BACKUP_CONF".snapshots.*; do [ -f "$r" ] || continue; nrec=$((nrec+1))
  perms="$perms $(ls -ln "$r" | cut -c1-10)"; done   # same string on GNU and BSD ls
[ "$nrec" -ge 2 ] && [ -z "$(echo "$perms" | tr ' ' '\n' | grep -v -e '^$' -e '^-rw-------$')" ] \
  && pass "each folder's snapshot record stays private (0600)" \
  || fail "snapshot records: $nrec found, modes:$perms (want -rw------- each)"

# ---- 6e. jobs that fire at the same minute do not lose each other's record lines ----
PAR="C D E F G H I J"
for v in $PAR; do mkdir -p "$RROOT/Brain$v"; printf '%s\n' "$v" > "$RROOT/Brain$v/n.md"
  bash "$BACKUP" setup --vault "$RROOT/Brain$v" --dest "$RROOT/dest$v" --keep 1 --schedule none >/dev/null 2>&1
  chmod 0300 "$RROOT/dest$v"; done
if ls "$RROOT/destC"/ >/dev/null 2>&1; then
  echo "SKIP  6e: this user can list a 0300 folder (root?)"
else
  for _ in 1 2 3 4; do
    sleep 1
    for v in $PAR; do bash "$BACKUP" run --vault "$RROOT/Brain$v" >/dev/null 2>&1 & done
    wait
  done
  bad=""
  for v in $PAR; do chmod 0700 "$RROOT/dest$v"
    c=$(ls -1 "$RROOT/dest$v"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
    [ "$c" = "1" ] || bad="$bad dest$v=$c"; done
  [ -z "$bad" ] && pass "eight jobs at once each keep exactly keep (=1)" \
    || fail "concurrent runs left extra snapshots:$bad"
fi
for v in $PAR; do chmod 0700 "$RROOT/dest$v" 2>/dev/null; done

# ---- 6f. a record that cannot be written never blocks the backup ----
mkdir -p "$RROOT/ro"; chmod 0500 "$RROOT/ro"
sleep 1
( VAULT_BACKUP_RECORD="$RROOT/ro/rec" bash "$BACKUP" run --vault "$VA" >/dev/null 2>&1 ) & rpid=$!
w=0; while kill -0 "$rpid" 2>/dev/null && [ "$w" -lt 90 ]; do sleep 1; w=$((w+1)); done
if kill -0 "$rpid" 2>/dev/null; then kill "$rpid" 2>/dev/null; fail "run hung for 90s when its snapshot record could not be written"
else wait "$rpid"; rc6f=$?
  [ "$rc6f" = 0 ] && pass "a run finishes when its snapshot record cannot be written (${w}s)" \
    || fail "run exited $rc6f when its snapshot record could not be written"; fi
chmod 0700 "$RROOT/ro"

# ---- 6g. runs that write the settings at the same time never lose another vault's (tickets#8787) ----
# Every daily backup starts at 03:00 and all vaults share one settings file. Four rounds of eight vaults writing at
# once: before the fix each round lost something about three times in four, and one in six emptied every vault's.
race="$( CONF="$RROOT/race.conf"
  eval "$(awk '/^conf_(set|write)\(\) \{/{on=1} on{print} on&&/^}/{on=0}' "$BACKUP")"
  for v in $PAR; do conf_set "/v/$v" "dest=/d/$v"; done
  for round in 1 2 3 4; do
    for v in $PAR; do ( for i in 1 2 3 4 5; do conf_set "/v/$v" "last=$round$i" 2>/dev/null; done ) & done
    wait
    python3 - "$CONF" "${round}5" <<'PY'
import json, sys
try:
    vaults = json.load(open(sys.argv[1]))["vaults"]
except Exception as exc:
    print("the settings cannot be read (%s)" % type(exc).__name__); raise SystemExit
for key in ("/v/" + v for v in "CDEFGHIJ"):
    e = vaults.get(key) or {}
    if e.get("dest") != key.replace("/v/", "/d/") or str(e.get("last")) != sys.argv[2]:
        print("%s=%s" % (key, e))
PY
  done )"
bom="$( CONF="$RROOT/bom.conf"
  eval "$(awk '/^conf_(get|set|write)\(\) \{/{on=1} on{print} on&&/^}/{on=0}' "$BACKUP")"
  printf '\357\273\277{"vaults": {"/v/A": {"dest": "/d/A"}}}' > "$CONF"
  printf '%s ' "$(conf_get /v/A dest)"; conf_set /v/B dest=/d/B; conf_get /v/A dest )"
[ "$bom" = "/d/A /d/A" ] && pass "settings written by the Windows version are read and kept" \
  || fail "settings written by the Windows version: got '$bom' (want '/d/A /d/A')"
[ -z "$race" ] && pass "eight vaults writing their settings at once each keep their own" \
  || fail "settings lost when vaults write at once: $(printf '%s' "$race" | tr '\n' ' ' | cut -c1-300)"
# A lock file this account cannot open (one a run by another account left behind) must not stop the settings being saved.
# A folder where the file should be fails the same way for every account, root included.
nolock="$( CONF="$RROOT/nolock.conf"
  eval "$(awk '/^conf_(get|set|write)\(\) \{/{on=1} on{print} on&&/^}/{on=0}' "$BACKUP")"
  mkdir -p "$CONF.lock"
  conf_set /v/A dest=/d/A 2>&1; conf_get /v/A dest )"
[ "$nolock" = "/d/A" ] && pass "a lock file that cannot be opened does not stop the settings being saved" \
  || fail "a lock file that cannot be opened stopped the settings: '$(printf '%s' "$nolock" | tr '\n' ' ' | cut -c1-200)'"

# ---- 7. encrypted round-trip (only if gpg or openssl is available) ----
if command -v gpg >/dev/null 2>&1 || command -v openssl >/dev/null 2>&1; then
  V2="$ROOT/Brain2"; DEST2="$ROOT/dest2"
  mkdir -p "$V2"; printf '# CLAUDE.md\n' > "$V2/CLAUDE.md"; printf 'secret journal\n' > "$V2/secret.md"
  # Hermetic passphrase store: bypass the real OS keychain and keep the 0600 fallback
  # file inside $ROOT, so the encrypted leg does not depend on a keychain service or
  # on ~/.claude existing — the env-correlated flake fixed in MYC-1804.
  export VAULT_BACKUP_PASS_DIR="$ROOT/passdir"; mkdir -p "$VAULT_BACKUP_PASS_DIR"
  # Capture setup output: on failure, surface the REAL encryption error instead of an
  # empty archive path (it used to be swallowed by >/dev/null 2>&1, undiagnosable in CI).
  setup_log="$ROOT/encrypt-setup.log"
  # Feed the passphrase twice on stdin (setup reads it with read -rs).
  printf 'pw-correct-horse\npw-correct-horse\n' | bash "$BACKUP" setup --vault "$V2" --dest "$DEST2" --encrypt --schedule none >"$setup_log" 2>&1
  enc="$(ls -1 "$DEST2"/vault-backup-* 2>/dev/null | head -1)"
  case "$enc" in
    *.tar.gz.gpg|*.tar.gz.enc) pass "encrypted archive written ($(basename "$enc"))" ;;
    *) fail "encrypted archive not produced: $enc"
       echo "      --- setup --encrypt output (the real error) ---"
       sed 's/^/      /' "$setup_log" ;;
  esac
  # The encrypted blob must NOT contain the plaintext.
  if grep -qa "secret journal" "$enc" 2>/dev/null; then fail "plaintext leaked into encrypted archive"; else pass "ciphertext does not contain plaintext"; fi
  vout="$(bash "$BACKUP" verify --vault "$V2" 2>&1)"
  echo "$vout" | grep -q "Restore verified" && pass "encrypted backup restores" || fail "encrypted restore failed: $vout"

  # ---- 7b. NEGATIVE CONTROL: setup --encrypt must FAIL LOUD when the passphrase
  #          store cannot be written (the silent-success bug fixed in MYC-1804).
  #          Point VAULT_BACKUP_PASS_DIR at a path whose parent is a regular file so
  #          mkdir -p fails; setup must abort non-zero, produce NO archive, and name
  #          the real cause — never echo a false "Passphrase stored".
  V3="$ROOT/Brain3"; DEST3="$ROOT/dest3"
  mkdir -p "$V3"; printf '# CLAUDE.md\n' > "$V3/CLAUDE.md"
  : > "$ROOT/not-a-dir"
  neg_out="$(printf 'pw\npw\n' | VAULT_BACKUP_PASS_DIR="$ROOT/not-a-dir/sub" \
    bash "$BACKUP" setup --vault "$V3" --dest "$DEST3" --encrypt --schedule none 2>&1)"; neg_rc=$?
  if [ "$neg_rc" -ne 0 ] && [ -z "$(ls -1 "$DEST3"/vault-backup-* 2>/dev/null)" ]; then
    pass "setup --encrypt fails loud on an unwritable passphrase store (rc=$neg_rc, no archive)"
  else
    fail "setup --encrypt did NOT fail loud on an unwritable store (rc=$neg_rc): $neg_out"
  fi
  printf '%s\n' "$neg_out" | grep -q "could not store backup passphrase\|could not create passphrase store dir\|could not write passphrase file" \
    && pass "the failure names the real cause (passphrase store)" \
    || fail "fail-loud message did not name the passphrase store: $neg_out"
else
  echo "SKIP  encrypted round-trip (no gpg/openssl)"
fi

# ---- 8. per-vault excludes: a path left out of EVERY snapshot ----
# `setup --exclude` saves the list in the config and the scheduled `run` (which
# takes no flags) must keep honouring it. A folder with the same name deeper in
# the vault is a different path and stays.
V4="$ROOT/Brain4"; DEST4="$ROOT/dest4"
mkdir -p "$V4/Big Media/clips" "$V4/Notes/Big Media" "$V4/Archive/old"
printf '# CLAUDE.md\n'            > "$V4/CLAUDE.md"
printf 'EXCLUDED-media\n'         > "$V4/Big Media/clips/a.mp4"
printf 'EXCLUDED-old\n'           > "$V4/Archive/old/b.md"
printf 'kept, same name deeper\n' > "$V4/Notes/Big Media/keep.md"
printf 'kept note\n'              > "$V4/Notes/n.md"
bash "$BACKUP" setup --vault "$V4" --dest "$DEST4" --schedule none \
  --exclude "Big Media" --exclude "./Archive/old/" >/dev/null 2>&1 \
  && pass "setup --exclude ran" || fail "setup --exclude failed"
sleep 1   # a second snapshot needs its own timestamped name
bash "$BACKUP" run --vault "$V4" >/dev/null 2>&1   # what the schedule runs: no flags
n4=$(ls -1 "$DEST4"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$n4" = "2" ] && pass "setup took one snapshot and the flag-less run a second" \
  || fail "expected 2 snapshots, got $n4"
for arc4 in "$DEST4"/vault-backup-*; do
  l4="$(tar -tzf "$arc4" 2>/dev/null)"
  if printf '%s\n' "$l4" | grep -q 'Big Media/clips\|Archive/old'; then
    fail "an excluded path is in $(basename "$arc4")"
  elif printf '%s\n' "$l4" | grep -q 'Notes/Big Media/keep.md' \
       && printf '%s\n' "$l4" | grep -q 'Notes/n.md' \
       && printf '%s\n' "$l4" | grep -q 'CLAUDE.md'; then
    pass "$(basename "$arc4"): excluded paths out, same-named folder deeper and the notes kept"
  else
    fail "a path that should be kept is missing from $(basename "$arc4")"
  fi
done
bash "$BACKUP" status --vault "$V4" 2>&1 | grep -q 'Big Media' \
  && pass "status lists what is left out" || fail "status does not say what is left out"

# Negative controls: setup must refuse an exclude that is a typo, a wildcard (one
# stray "*" would empty the backup) or outside the vault, and write nothing.
V5="$ROOT/Brain5"; DEST5="$ROOT/dest5"
mkdir -p "$V5"; printf '# CLAUDE.md\n' > "$V5/CLAUDE.md"
for bad in "Nope" "*" "../x"; do
  rc=0; bash "$BACKUP" setup --vault "$V5" --dest "$DEST5" --schedule none --exclude "$bad" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -ne 0 ] && [ -z "$(ls -1 "$DEST5"/vault-backup-* 2>/dev/null)" ]; then
    pass "setup refuses --exclude '$bad' (rc=$rc, no snapshot)"
  else
    fail "setup accepted --exclude '$bad' (rc=$rc)"
  fi
done

# ---- 9. file types left out: --exclude-ext, any depth, any letter case ----
# Raw video is the usual reason a vault backup outgrows its destination, and it
# sits in many folders, so a path list cannot keep up with it. The type is matched
# on the file NAME: a folder or a note whose name only contains "mp4" stays.
V_EXT="$ROOT/Brain_ext"; DEST_EXT="$ROOT/destExt"
mkdir -p "$V_EXT/Reels/2026-01 take/Crudos" "$V_EXT/clips.mp4.d"
printf '# CLAUDE.md\n'          > "$V_EXT/CLAUDE.md"
printf 'EXCLUDED-video\n'       > "$V_EXT/Reels/2026-01 take/Crudos/a.mp4"
printf 'EXCLUDED-video-upper\n' > "$V_EXT/Reels/2026-01 take/B.MP4"
printf 'EXCLUDED-mov\n'         > "$V_EXT/c.Mov"
printf 'kept review note\n'     > "$V_EXT/Reels/2026-01 take/review.md"
printf 'kept, name has mp4\n'   > "$V_EXT/mp4 notes.md"
printf 'kept, in a .mp4.d dir\n' > "$V_EXT/clips.mp4.d/keep.md"
bash "$BACKUP" setup --vault "$V_EXT" --dest "$DEST_EXT" --schedule none \
  --exclude-ext mp4 --exclude-ext ".MOV" >/dev/null 2>&1 \
  && pass "setup --exclude-ext ran" || fail "setup --exclude-ext failed"
sleep 1
bash "$BACKUP" run --vault "$V_EXT" >/dev/null 2>&1   # the scheduled run: no flags
n_ext=$(ls -1 "$DEST_EXT"/vault-backup-* 2>/dev/null | wc -l | tr -d ' ')
[ "$n_ext" = "2" ] && pass "setup snapshot plus a flag-less run ($n_ext)" || fail "expected 2 snapshots, got $n_ext"
for arc_ext in "$DEST_EXT"/vault-backup-*; do
  l_ext="$(tar -tzf "$arc_ext" 2>/dev/null)"
  if printf '%s\n' "$l_ext" | grep -qi '\.mp4$\|\.mov$'; then
    fail "a video is in $(basename "$arc_ext")"
  elif printf '%s\n' "$l_ext" | grep -q 'Reels/2026-01 take/review.md' \
       && printf '%s\n' "$l_ext" | grep -q 'mp4 notes.md' \
       && printf '%s\n' "$l_ext" | grep -q 'clips.mp4.d/keep.md'; then
    pass "$(basename "$arc_ext"): .mp4/.MP4/.Mov out at every depth, notes beside them kept"
  else
    fail "a note that should be kept is missing from $(basename "$arc_ext")"
  fi
done
bash "$BACKUP" status --vault "$V_EXT" 2>&1 | grep -q '\*\.mp4, \*\.mov' \
  && pass "status lists the file types left out" || fail "status does not list the file types left out"

# Negative controls: anything but letters and digits is refused before a snapshot,
# so no entry can turn into a pattern that empties the archive.
V_EXTBAD="$ROOT/BrainExtBad"; DEST_EXTBAD="$ROOT/destExtBad"
mkdir -p "$V_EXTBAD"; printf '# CLAUDE.md\n' > "$V_EXTBAD/CLAUDE.md"
for bad in "*" "m*" "" "mp4/../x" "a.b" "abcdefghijk"; do
  rc=0; bash "$BACKUP" setup --vault "$V_EXTBAD" --dest "$DEST_EXTBAD" --schedule none --exclude-ext "$bad" >/dev/null 2>&1 || rc=$?
  if [ "$rc" -ne 0 ] && [ -z "$(ls -1 "$DEST_EXTBAD"/vault-backup-* 2>/dev/null)" ]; then
    pass "setup refuses --exclude-ext '$bad' (rc=$rc, no snapshot)"
  else
    fail "setup accepted --exclude-ext '$bad' (rc=$rc)"
  fi
done

# ---- 10. a failed snapshot leaves no archive behind ----
# One unreadable file makes tar exit non-zero after writing most of the archive.
# That file used to stay in the destination under a snapshot's name and, since
# rotate() runs only after a success, one more piled up on every failing night.
V_FAIL="$ROOT/BrainFail"; DEST_FAIL="$ROOT/destFail"
mkdir -p "$V_FAIL"; printf '# CLAUDE.md\n' > "$V_FAIL/CLAUDE.md"
printf 'unreadable\n' > "$V_FAIL/locked.md"; chmod 000 "$V_FAIL/locked.md"
if [ -r "$V_FAIL/locked.md" ]; then
  echo "SKIP  failed-snapshot cleanup (running as a user who can read mode-000 files)"
else
  rc=0; bash "$BACKUP" setup --vault "$V_FAIL" --dest "$DEST_FAIL" --schedule none >/dev/null 2>&1 || rc=$?
  left_fail="$(ls -1 "$DEST_FAIL"/vault-backup-* 2>/dev/null)"
  if [ "$rc" -ne 0 ] && [ -z "$left_fail" ]; then
    pass "a failed snapshot exits non-zero and leaves no archive (rc=$rc)"
  else
    fail "failed snapshot: rc=$rc, left behind: ${left_fail:-nothing}"
  fi
fi
chmod 600 "$V_FAIL/locked.md" 2>/dev/null

echo
if [ "$fails" -gt 0 ]; then echo "FAILED: $fails"; exit 1; fi
echo "ALL TESTS PASSED"
