#!/usr/bin/env bash
# preflight.sh accepts a Mac whose only Claude is the desktop app, in either Applications
# folder, and refuses one with none (tickets#8940). Runs the real Claude section taken from
# preflight.sh, with the system folder moved into a tmpdir. No network.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${PREFLIGHT_UNDER_TEST:-$HERE/../../scripts/preflight.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
awk '/^CC_OK=0$/{f=1} /^# .*5\. Admin/{exit} f{print}' "$SRC" \
  | sed -e "s|\"/Applications/Claude.app\"|\"$TMP/system/Claude.app\"|g" -e "s|-d /Applications/Claude.app|-d $TMP/system/Claude.app|g" > "$TMP/block.sh"
grep -q 'CC_OK' "$TMP/block.sh" || { echo "FAIL: could not take the Claude section out of $SRC"; exit 1; }
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }
run() {
  HOME="$TMP/home" USERPROFILE="$TMP/home" bash -c '
    set -uo pipefail
    OS_KIND=Darwin
    have() { return 1; }; t() { printf "%s" "$1"; }
    green() { echo "ok: $*"; }; yellow() { echo "warn: $*"; }; red() { echo "REFUSED: $*"; }
    source "$1"' _ "$TMP/block.sh" > "$TMP/out" 2>&1
}
mkdir -p "$TMP/home"
run; check 'grep -q "^REFUSED: .*claude.ai/download" "$TMP/out"' "with no Claude at all it refuses and says where to get it"
mkdir -p "$TMP/home/Applications/Claude.app"
run; check '! grep -q "^REFUSED" "$TMP/out"' "the app in ~/Applications is enough"
rm -rf "$TMP/home/Applications"; mkdir -p "$TMP/system/Claude.app"
run; check '! grep -q "^REFUSED" "$TMP/out"' "the app in /Applications is enough"
[ "$fails" -eq 0 ] && { echo "PASS: test_preflight_claude_app"; exit 0; }
echo "$fails check(s) failed"; exit 1
