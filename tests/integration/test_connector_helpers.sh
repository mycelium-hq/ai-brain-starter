#!/usr/bin/env bash
# tickets#938: a connector that runs a program on the computer moves into a helper file, so it starts only when a
# task needs it. Runs scripts/connector-helpers.py against a throwaway HOME and a stand-in `claude` that edits that
# HOME's list the way `claude mcp remove` / `claude mcp add-json` do (never the real claude, never the real home).
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PASS=0 FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS + 1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL + 1)); }

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
# shellcheck source=lib/sandbox_home.sh
. "$ROOT/tests/integration/lib/sandbox_home.sh"
sandbox_home "$WORK/home"; mkdir -p "$WORK/bin"
SCRIPT="$ROOT/scripts/connector-helpers.py"
CALLS="$WORK/claude-calls"; export CALLS
LIST="$HOME/.claude.json"
AGENTS="$HOME/.claude/agents"
STATE="$HOME/.claude/connector-helpers.json"

cat > "$WORK/bin/claude" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
[ "${FAIL_REMOVE:-0}" = 1 ] && [ "$2" = remove ] && exit 1
[ "${FAIL_ADD:-0}" = 1 ] && [ "$2" = add-json ] && exit 1
python3 - "$@" <<'PY'
import json, os, sys
args = sys.argv[1:]
path = os.path.join(os.path.expanduser("~"), ".claude.json")
data = json.load(open(path))
servers = data.setdefault("mcpServers", {})
if args[:2] == ["mcp", "remove"]:
    if args[-1] not in servers:
        sys.exit(1)
    del servers[args[-1]]
elif args[:2] == ["mcp", "add-json"]:
    if args[-2] in servers:
        sys.exit(1)
    servers[args[-2]] = json.loads(args[-1])
else:
    sys.exit(2)
json.dump(data, open(path, "w"))
PY
STUB
chmod +x "$WORK/bin/claude"

# The values below are made up for this test. "mine" is a connector the script has not been checked with; "notes" holds a
# key by its name; "argkey" holds one by its look; "tele" uses a reference the helper would not expand; slack's only
# reference is the pass-through kind (NAME: "${NAME}"), which the helper does not need.
cat > "$LIST" <<'JSON'
{"numStartups": 7, "projects": {"/some/project": {"mcpServers": {"only-here": {"command": "x"}}}},
 "mcpServers": {
  "whatsapp": {"type": "stdio", "command": "uv", "args": ["--directory", "/opt/wa", "run", "server.py"], "env": {"BRIDGE_HOST": "127.0.0.1", "BRIDGE_PORT": "8080"}},
  "imessage": {"command": "uv", "args": ["run", "imsg.py"], "env": {"OUT_DIR": "/tmp/out with spaces", "LANGUAGE": "es"}},
  "slack": {"type": "stdio", "command": "npx", "args": ["-y", "slack-mcp-server-for-teams-integration-v2"], "env": {"SLACK_TOKEN": "${SLACK_TOKEN}"}},
  "notes": {"command": "notes-mcp", "env": {"NOTES_API_KEY": "made-up-value-for-the-test"}},
  "argkey": {"command": "x", "args": ["--t", "xoxb-FAKE-not-a-real-token-1234567890"]},
  "tele": {"command": "tele", "args": ["--token", "${TELE}"]},
  "granola": {"type": "http", "url": "https://example.test/mcp"},
  "mine": {"command": "./my-own.sh", "args": ["--flag"]},
  "zed": {"command": "zed-mcp"}
 }}
JSON
mkdir -p "$AGENTS"; printf -- '---\nname: zed\ndescription: written by hand\n---\nmine\n' > "$AGENTS/zed.md"
cp "$AGENTS/zed.md" "$WORK/zed.before"
cp "$LIST" "$WORK/list.before"

keys() { python3 -c 'import json,sys; print(" ".join(sorted(json.load(open(sys.argv[1]))["mcpServers"])))' "$LIST"; }
run() { PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang en "$@"; }
ALL="argkey granola imessage mine notes slack tele whatsapp zed"

echo "== case 1: the plan says what moves and why the rest stays, and changes nothing =="
PLAN="$(run plan --json)"
if python3 - "$PLAN" <<'PY'
import json, sys
rows = {r["name"]: r["action"] for r in json.loads(sys.argv[1])}
want = {"whatsapp": "move", "imessage": "move", "slack": "move", "mine": "stay", "notes": "stay", "argkey": "stay",
        "tele": "stay", "granola": "stay", "zed": "stay"}
assert rows == want, rows
PY
then pass "whatsapp, imessage and slack move; the others stay"; else fail "wrong plan: $PLAN"; fi
TEXT="$(run plan)"
if grep -q "looks like a key (NOTES_API_KEY)" <<<"$TEXT" && grep -q "looks like a key (an argument)" <<<"$TEXT"; then
  pass "a key is named by where it sits, never by its value"; else fail "plan does not say where the keys are"; fi
grep -q "apply --only mine" <<<"$TEXT" && pass "an unchecked connector says how to move it anyway" || fail "no --only hint for mine"
grep -q "runs nothing on this computer" <<<"$TEXT" && pass "the cloud connector says why it stays" || fail "no cloud line"
if ! grep -q "xoxb-FAKE\|made-up-value" <<<"$TEXT$PLAN"; then pass "no key value is printed"; else fail "a key value was printed"; fi
if [ ! -e "$CALLS" ] && cmp -s "$LIST" "$WORK/list.before"; then pass "plan changed nothing"; else fail "plan changed something"; fi

echo "== case 2: a dry run says what it would do and does it nowhere =="
run apply --dry-run >/dev/null
if [ ! -e "$CALLS" ] && [ ! -e "$AGENTS/whatsapp.md" ] && cmp -s "$LIST" "$WORK/list.before" && [ ! -e "$STATE" ]; then
  pass "dry run wrote nothing and asked Claude Code nothing"; else fail "dry run acted"; fi

echo "== case 3: apply moves only what qualifies, through Claude Code's own command =="
run apply >/dev/null; rc=$?
[ "$rc" = 0 ] && pass "apply exits 0" || fail "apply exited $rc"
[ "$(keys)" = "argkey granola mine notes tele zed" ] && pass "the list keeps everything that stayed" || fail "list is now: $(keys)"
if [ "$(sort "$CALLS" | tr '\n' ';')" = "mcp remove --scope user imessage;mcp remove --scope user slack;mcp remove --scope user whatsapp;" ]; then
  pass "three removes, each for the user's list"; else fail "unexpected claude calls: $(tr '\n' ';' < "$CALLS")"; fi
if python3 - "$LIST" "$WORK/list.before" <<'PY'
import json, sys
now, before = (json.load(open(p)) for p in sys.argv[1:3])
assert now["numStartups"] == before["numStartups"] and now["projects"] == before["projects"]
for name in ("notes", "argkey", "tele", "granola", "mine", "zed"):
    assert now["mcpServers"][name] == before["mcpServers"][name], name
PY
then pass "numStartups, projects and every entry that stayed are unchanged"; else fail "something else in the list changed"; fi
if [ -f "$AGENTS/whatsapp.md" ] && [ -f "$AGENTS/imessage.md" ] && [ -f "$AGENTS/slack.md" ]; then pass "one helper file for each moved connector"; else fail "helper files missing"; fi
if [ ! -e "$AGENTS/notes.md" ] && [ ! -e "$AGENTS/tele.md" ] && [ ! -e "$AGENTS/granola.md" ] && [ ! -e "$AGENTS/mine.md" ]; then pass "none for the ones that stay"; else fail "a helper file for one that stays"; fi
H="$AGENTS/whatsapp.md"
if grep -q '^name: "whatsapp"$' "$H" && grep -q '^tools: "mcp__whatsapp"$' "$H"; then pass "the helper is named and limited to its own connector's tools"; else fail "frontmatter wrong"; fi
grep -q '^description: "Use proactively for anything that needs the person.s WhatsApp' "$H" && pass "the description tells the model when to hand it a task" || fail "description wrong"
if grep -q '^      command: "uv"$' "$H" && grep -q '^      args: \["--directory", "/opt/wa", "run", "server.py"\]$' "$H" && grep -q '^        BRIDGE_HOST: "127.0.0.1"$' "$H"; then
  pass "command, arguments and settings carry over exactly"; else fail "settings did not carry over"; fi
grep -q 'OUT_DIR: "/tmp/out with spaces"' "$AGENTS/imessage.md" && pass "a value with spaces is quoted" || fail "spaces not quoted"
if ! grep -q 'env:\|SLACK_TOKEN' "$AGENTS/slack.md"; then pass "a NAME: \${NAME} setting is left out: the program inherits it"; else fail "pass-through setting was written"; fi
grep -q 'slack-mcp-server-for-teams-integration-v2' "$AGENTS/slack.md" && pass "a long package name is not mistaken for a key" || fail "package name dropped or flagged"
if ! grep -rq '\${' "$AGENTS"; then pass "no \${VARIABLE} reference is ever written to a helper file"; else fail "a variable reference was written"; fi
if ! grep -rq 'xoxb-FAKE\|made-up-value' "$AGENTS" "$HOME/.claude/connector-helpers.json" "$HOME/.claude/connector-helpers-backup"; then pass "no key is in any helper file, backup or state"; else fail "a key leaked"; fi
cmp -s "$AGENTS/zed.md" "$WORK/zed.before" && pass "a helper file the person wrote is untouched" || fail "zed.md changed"
B="$(find "$HOME/.claude/connector-helpers-backup" -name 'whatsapp-*.json' | head -1)"
if [ -n "$B" ] && [ "$(stat -c %a "$B" 2>/dev/null || stat -f %Lp "$B")" = 600 ]; then pass "the backup is readable only by its owner"; else fail "backup missing or readable by others"; fi
grep -q '\${SLACK_TOKEN}' "$(find "$HOME/.claude/connector-helpers-backup" -name 'slack-*.json' | head -1)" && pass "the backup keeps the entry exactly as it was" || fail "backup changed the entry"

echo "== case 4: a second apply finds nothing to move; --only moves a connector that was not checked =="
: > "$CALLS"
OUT="$(run apply)"
if grep -q "Nothing to move" <<<"$OUT" && [ ! -s "$CALLS" ]; then pass "nothing moved twice"; else fail "second apply acted: $OUT"; fi
run apply --only mine >/dev/null
if [ -f "$AGENTS/mine.md" ] && grep -q 'anything that needs the mine connector' "$AGENTS/mine.md" && [ "$(keys)" = "argkey granola notes tele zed" ]; then
  pass "--only moves it, with a plain description"; else fail "--only mine did not move it: $(keys)"; fi
run apply --only notes >/dev/null
[ "$(keys)" = "argkey granola notes tele zed" ] && [ ! -e "$AGENTS/notes.md" ] && pass "--only never moves a connector that holds a key" || fail "--only moved a connector with a key"

echo "== case 5: restore puts a connector back exactly and removes only its own helper file =="
run restore whatsapp >/dev/null
if python3 - "$LIST" "$WORK/list.before" <<'PY'
import json, sys
now, before = (json.load(open(p)) for p in sys.argv[1:3])
assert now["mcpServers"]["whatsapp"] == before["mcpServers"]["whatsapp"]
PY
then pass "whatsapp is back, identical to what it was"; else fail "restored entry differs"; fi
[ ! -e "$AGENTS/whatsapp.md" ] && [ -f "$AGENTS/imessage.md" ] && pass "its helper file is gone, the others stay" || fail "helper files wrong after restore"
run restore --all >/dev/null
if [ "$(keys)" = "$ALL" ] && [ ! -e "$AGENTS/imessage.md" ] && [ ! -e "$AGENTS/slack.md" ] && [ ! -e "$AGENTS/mine.md" ] && cmp -s "$AGENTS/zed.md" "$WORK/zed.before"; then
  pass "restore --all brings every moved connector back and leaves zed.md alone"; else fail "restore --all: list is $(keys)"; fi
if python3 - "$LIST" "$WORK/list.before" <<'PY'
import json, sys
now, before = (json.load(open(p)) for p in sys.argv[1:3])
assert now["mcpServers"] == before["mcpServers"], "entries differ"
PY
then pass "every entry is identical to the one that was there at the start"; else fail "entries differ after restore --all"; fi
: > "$CALLS"
OUT="$(run restore whatsapp)"; rc=$?
if [ "$rc" = 1 ] && grep -q "was not moved by this script" <<<"$OUT" && [ ! -s "$CALLS" ]; then pass "restoring one this script did not move asks Claude Code for nothing"; else fail "restore of an unmoved entry acted: $OUT"; fi

echo "== case 5b: restore when the entry came back by hand, or Claude Code refuses, or the file is not ours =="
run apply --only whatsapp >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]["whatsapp"]={"command":"their-own"}; json.dump(d,open(p,"w"))' "$LIST"
OUT="$(run restore whatsapp)"
if grep -q "already in Claude Code's list" <<<"$OUT" && [ -f "$AGENTS/whatsapp.md" ] && grep -q '"their-own"' "$LIST"; then
  pass "an entry the person put back is never overwritten, and the helper file stays"; else fail "restore over a present entry: $OUT"; fi
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); del d["mcpServers"]["whatsapp"]; json.dump(d,open(p,"w"))' "$LIST"
OUT="$(FAIL_ADD=1 run restore whatsapp)"; rc=$?
if [ "$rc" = 1 ] && grep -q "Could not put whatsapp back" <<<"$OUT" && grep -q "connector-helpers-backup" <<<"$OUT" && [ -f "$AGENTS/whatsapp.md" ]; then
  pass "a refused restore says where the backup is and keeps the helper file"; else fail "refused restore unclear: $OUT"; fi
printf -- '---\nname: whatsapp\n---\nwritten by hand later\n' > "$AGENTS/whatsapp.md"
OUT="$(run restore whatsapp)"
if grep -q "was not made by this script" <<<"$OUT" && grep -q 'written by hand later' "$AGENTS/whatsapp.md"; then pass "a helper file the person replaced is left alone"; else fail "restore touched a file that is not ours: $OUT"; fi
rm -f "$AGENTS/whatsapp.md"

echo "== case 6: Claude Code refuses the change: the connector stays exactly where it was =="
: > "$CALLS"
FAIL_REMOVE=1 run apply >/dev/null; rc=$?
if [ "$rc" = 1 ] && [ "$(keys)" = "$ALL" ] && [ ! -e "$AGENTS/whatsapp.md" ] && [ ! -e "$AGENTS/imessage.md" ] && [ ! -e "$AGENTS/slack.md" ]; then
  pass "exit 1, list unchanged, no helper file left behind"; else fail "refused remove left a mess (rc=$rc, list $(keys))"; fi

echo "== case 7: no claude command: says so and changes nothing =="
OUT="$(PATH="/usr/bin:/bin" python3 "$SCRIPT" --lang en apply)"; rc=$?
if [ "$rc" = 2 ] && grep -q "is not installed here" <<<"$OUT" && [ ! -e "$AGENTS/whatsapp.md" ]; then pass "exit 2 and nothing written"; else fail "no-claude case unclear (rc=$rc)"; fi

echo "== case 8: the offer comes once, and only when there is something to move =="
rm -f "$STATE"
OUT="$(run offer)"
NAMES="$(sed -n 's/.*used or not: \([^.]*\)\..*/\1/p' <<<"$OUT")"
if [ "$NAMES" = "imessage, slack, whatsapp" ] && grep -q "restore --all" <<<"$OUT"; then pass "the offer names the connectors and the way back"; else fail "offer text wrong: $OUT"; fi
[ -z "$(run offer)" ] && pass "a second offer prints nothing" || fail "offered twice"
rm -f "$STATE"; python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]={"granola":d["mcpServers"]["granola"]}; json.dump(d,open(p,"w"))' "$LIST"
[ -z "$(run offer)" ] && [ ! -e "$STATE" ] && pass "nothing to move: nothing offered, nothing recorded" || fail "offered with nothing to move"

echo "== case 9: Spanish =="
grep -q "No hay nada que mover" <<<"$(PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang es apply)" && pass "the messages come in Spanish" || fail "no Spanish"

echo "== case 10: Windows: nothing is touched =="
if python3 - "$SCRIPT" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("connector_helpers", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
sys.platform = "win32"
assert mod.main(["--lang", "en", "apply"]) == 2
assert mod.main(["--lang", "en", "restore", "--all"]) == 2
assert mod.main(["--lang", "en", "offer"]) == 0
PY
then pass "apply and restore refuse, offer stays silent"; else fail "Windows is not guarded"; fi

echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
