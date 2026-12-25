#!/usr/bin/env bash
# What a new student on a Mac reads in the check before the install (tickets#9284): a personal
# Mac is not called company-managed, and the folder the README just downloaded is not a warning.
# Then setup's lookup of the notes folder. Runs the real scripts with a made-up Mac. No network.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=tests/integration/lib/sandbox_home.sh
. "$HERE/lib/sandbox_home.sh"
SRC="${PREFLIGHT_UNDER_TEST:-$HERE/../../scripts/preflight.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/home/Applications/Claude.app"
stub() { printf '#!/bin/bash\n%s\n' "$2" > "$TMP/bin/$1"; chmod +x "$TMP/bin/$1"; }
stub uname '[ "${1:-}" = "-m" ] && echo arm64 || echo Darwin'
stub sw_vers 'echo 15.1'
stub curl 'echo 200'
stub sudo 'exit 1'
stub id '[ "${1:-}" = "-u" ] && { echo 501; exit; }; echo "staff everyone admin"'
stub profiles 'printf "Enrolled via DEP: %s\nMDM enrollment: %s\n" "${DEP:-No}" "${MDM:-No}"'
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }
# shellcheck disable=SC2034  # RC is read inside check, through eval
run() { run_sandboxed "$TMP/home" env USER=student LANG=en_US.UTF-8 PATH="$TMP/bin:$PATH" "$@" bash "$SRC" > "$TMP/out" 2>&1; RC=$?; }

run
check 'grep -q "Summary" "$TMP/out"' "the whole check runs"
check '! grep -q "Mobile Device Management" "$TMP/out"' "a personal Mac is not called company-managed"
run DEP=Yes
check 'grep -q "Mobile Device Management" "$TMP/out"' "a Mac enrolled by its company is"
run MDM="Yes (User Approved)"
check 'grep -q "Mobile Device Management" "$TMP/out"' "so is one enrolled by hand"

# A person whose account is not an administrator can install (tickets#9284).
stub id '[ "${1:-}" = "-u" ] && { echo 501; exit; }; echo "staff everyone"'
stub brew 'exit 1'
run
check 'grep -q "Homebrew on this Mac belongs to another account" "$TMP/out"' "someone else's Homebrew stops them, and says why"
rm "$TMP/bin/brew"; ONLY="$TMP/bin:/usr/bin:/bin:/usr/sbin:/sbin"
run PATH="$ONLY"
check 'grep -q "not an administrator. That.s fine" "$TMP/out" && ! grep -q "personal Mac" "$TMP/out"' "without administrator rights the check lets them go on"
stub id '[ "${1:-}" = "-u" ] && { echo 501; exit; }; echo "staff everyone admin"'

ABS="$TMP/home/.claude/skills/ai-brain-starter"
mkdir -p "$ABS"; touch "$ABS/bootstrap.sh"
run
check '! grep -q "Move it aside" "$TMP/out"' "the kit the README just downloaded is not a warning"
rm "$ABS/bootstrap.sh"; touch "$ABS/something-else"
run
check 'grep -q "Move it aside" "$TMP/out"' "a folder that is not the kit still is"

# Setup finds the notes folder in Obsidian's own list, wherever this Obsidian keeps it.
VAULTS="$HERE/../../scripts/obsidian-vaults.py"
for where in "Library/Application Support/obsidian" ".config/obsidian" "snap/obsidian/current/.config/obsidian" ".var/app/md.obsidian.Obsidian/config/obsidian"; do
  H="$TMP/h-${where//\//_}"; mkdir -p "$H/$where" "$H/Mi cerebro 🧠"
  printf '{"vaults":{"a":{"path":"%s","ts":1,"open":true}}}' "$H/Mi cerebro 🧠" > "$H/$where/obsidian.json"
  run_sandboxed "$H" env -u OBSIDIAN_CONFIG -u APPDATA LC_ALL=C python3 "$VAULTS" > "$TMP/out" 2>&1
  check '[ "$(cat "$TMP/out")" = "$H/Mi cerebro 🧠" ]' "the notes folder is found from $where"
done
mkdir -p "$TMP/none"; run_sandboxed "$TMP/none" env -u OBSIDIAN_CONFIG -u APPDATA python3 "$VAULTS" > "$TMP/out" 2>&1 || echo "it failed" >> "$TMP/out"
check '[ ! -s "$TMP/out" ]' "with no list it prints nothing"
[ "$fails" -eq 0 ] && { echo "PASS: test_preflight_new_student_mac"; exit 0; }
echo "$fails check(s) failed"; exit 1
