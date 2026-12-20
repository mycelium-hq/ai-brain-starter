#!/usr/bin/env bash
# tickets#8786: the installer must add Granola the way Claude Code reads it
# (`claude mcp add`), keep a connector the person already had, and never touch
# one they already have for Granola. Runs the real register_granola_mcp from
# bootstrap.sh against a throwaway HOME and a stand-in `claude` that records
# what it was asked (`mcp get` answers by exit code) (never the real claude, never the real home).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PASS=0 FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
. "$ROOT/tests/integration/lib/sandbox_home.sh"
sandbox_home "$WORK/home"; mkdir -p "$WORK/bin"
STORE="$HOME/fake-claude-store"; CALLS="$HOME/fake-claude-calls"
cat > "$WORK/bin/claude" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
if [[ "$1 $2" == "mcp list" ]]; then
  [[ -s "$STORE" ]] && cat "$STORE" || echo "No MCP servers configured"
elif [[ "$1 $2" == "mcp get" ]]; then
  grep -q "^$3[: ]" "$STORE" 2>/dev/null   # exit 1 when there is none, like the real one
elif [[ "$1 $2" == "mcp add" ]]; then
  name=""; url=""
  for a in "$@"; do name="$url"; url="$a"; done   # last two args: name, url
  echo "$name: $url (HTTP) - needs sign-in" >> "$STORE"
fi
STUB
chmod +x "$WORK/bin/claude"; export STORE CALLS

# Load only the real function (and its URL/command variables) from bootstrap.sh.
FN="$(awk '/^GRANOLA_MCP_CMD=/{print} /^register_granola_mcp\(\)/,/^}/{print}' "$ROOT/bootstrap.sh")"
run() {  # run [dry]; PATH decides whether claude exists
  bash -c '
    DRY_RUN="${1:-0}"; t() { echo "$1"; }
    ok() { echo "OK $*"; }; warn() { echo "WARN $*"; }; dry() { echo "DRY $*"; }
    eval "$FN"; register_granola_mcp' _ "${1:-0}"
}
export FN

echo "== case 1: a connector the person had stays; Granola is added =="
echo "notion: https://example.test/mcp (HTTP) - connected" > "$STORE"
PATH="$WORK/bin:$PATH" run >/dev/null
LIST="$(PATH="$WORK/bin:$PATH" claude mcp list)"
grep -q '^granola: https://mcp.granola.ai/mcp' <<<"$LIST" && pass "claude mcp list has granola" || fail "granola missing from claude mcp list"
grep -q '^notion: ' <<<"$LIST" && pass "the connector the person had is still there" || fail "existing connector lost"
grep -q -- '--scope user --transport http' "$CALLS" && pass "added for the user, over http" || fail "wrong add arguments"

echo "== case 2: run again, nothing added twice =="
PATH="$WORK/bin:$PATH" run >/dev/null
[ "$(grep -c '^granola:' "$STORE")" = 1 ] && pass "still exactly one granola" || fail "granola added twice"

echo "== case 3: the person's own granola entry is never changed =="
echo "granola: https://their.own/mcp (HTTP) - connected" > "$STORE"; : > "$CALLS"
PATH="$WORK/bin:$PATH" run >/dev/null
! grep -q 'mcp add' "$CALLS" && [ "$(grep -c . "$STORE")" = 1 ] && pass "no add call, entry untouched" || fail "touched an existing granola"

echo "== case 4: dry run only says what it would do =="
: > "$STORE"; : > "$CALLS"
OUT="$(PATH="$WORK/bin:$PATH" run 1)"
grep -q '^DRY would run: claude mcp add' <<<"$OUT" && ! grep -q 'mcp add' "$CALLS" && pass "dry run adds nothing" || fail "dry run acted or stayed silent"

echo "== case 5: no claude command: says the command, does not count as done =="
OUT="$(PATH="/usr/bin:/bin" run)"
grep -q '^WARN.*NOT added yet.*claude mcp add --scope user --transport http granola' <<<"$OUT" && ! grep -q '^OK' <<<"$OUT" && pass "warns with the one command" || fail "no-claude case unclear"

echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
