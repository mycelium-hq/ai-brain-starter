#!/usr/bin/env bash
# What a new student on a Mac reads in the check before the install (tickets#9284): a personal
# Mac is not called company-managed, the folder the README just downloaded is not a warning, and
# a user without admin rights can go on. Runs the real preflight.sh with a made-up Mac. No network.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${PREFLIGHT_UNDER_TEST:-$HERE/../../scripts/preflight.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/home/Applications/Claude.app"
stub() { printf '#!/bin/bash\n%s\n' "$2" > "$TMP/bin/$1"; chmod +x "$TMP/bin/$1"; }
stub uname '[ "${1:-}" = "-m" ] && echo arm64 || echo Darwin'
stub sw_vers 'echo 15.1'
stub curl 'echo 200'
stub sudo 'exit 1'
stub id '[ "${1:-}" = "-u" ] && { echo 501; exit; }; echo "staff everyone ${STUDENT_GROUP:-admin}"'
stub profiles 'printf "Enrolled via DEP: %s\nMDM enrollment: %s\n" "${DEP:-No}" "${MDM:-No}"'
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }
run() { env HOME="$TMP/home" USER=student LANG=en_US.UTF-8 PATH="$TMP/bin:$PATH" "$@" bash "$SRC" > "$TMP/out" 2>&1; RC=$?; }

run
check 'grep -q "Summary" "$TMP/out"' "the whole check runs"
check '! grep -q "Mobile Device Management" "$TMP/out"' "a personal Mac is not called company-managed"
run DEP=Yes
check 'grep -q "Mobile Device Management" "$TMP/out"' "a Mac enrolled by its company is"
run MDM="Yes (User Approved)"
check 'grep -q "Mobile Device Management" "$TMP/out"' "so is one enrolled by hand"

ABS="$TMP/home/.claude/skills/ai-brain-starter"
mkdir -p "$ABS"; touch "$ABS/bootstrap.sh"
run
check '! grep -q "Move it aside" "$TMP/out"' "the kit the README just downloaded is not a warning"
rm "$ABS/bootstrap.sh"; touch "$ABS/something-else"
run
check 'grep -q "Move it aside" "$TMP/out"' "a folder that is not the kit still is"

run STUDENT_GROUP=nobody
check '[ "$RC" -ne 2 ] && grep -q "not an administrator" "$TMP/out"' "without admin rights the install goes on, and says how to get Obsidian"
[ "$fails" -eq 0 ] && { echo "PASS: test_preflight_new_student_mac"; exit 0; }
echo "$fails check(s) failed"; exit 1
