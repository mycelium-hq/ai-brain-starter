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
# A developer's own CLAUDE_CONFIG_DIR must never be where this test writes: the sandbox has to drop it.
export CLAUDE_CONFIG_DIR="$WORK/their-real-config"
# shellcheck source=lib/sandbox_home.sh
. "$ROOT/tests/integration/lib/sandbox_home.sh"
sandbox_home "$WORK/home"; mkdir -p "$WORK/bin"
SCRIPT="$ROOT/scripts/connector-helpers.py"
CALLS="$WORK/claude-calls"; export CALLS
LIST="$HOME/.claude.json"
AGENTS="$HOME/.claude/agents"
STATE="$HOME/.claude/connector-helpers.json"
BACKUPS="$HOME/.claude/connector-helpers-backup"

if [ -z "${CLAUDE_CONFIG_DIR:-}" ] && [ ! -e "$WORK/their-real-config" ]; then pass "the sandbox drops CLAUDE_CONFIG_DIR, so nothing reaches a real config folder"
else fail "CLAUDE_CONFIG_DIR survived the sandbox"; fi

# The stand-in edits $HOME/.claude.json like Claude Code's own command. FAIL_* make it refuse before touching anything;
# REMOVE_THEN_FAIL takes the entry out and then exits 1 (what a timeout can look like); REMOVE_NOOP exits 0 and does
# nothing; REMOVE_CORRUPT takes the entry out and leaves the list unreadable.
cat > "$WORK/bin/claude" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
[ "${FAIL_REMOVE:-0}" = 1 ] && [ "$2" = remove ] && exit 1
[ "${FAIL_ADD:-0}" = 1 ] && [ "$2" = add-json ] && exit 1
[ "${REMOVE_NOOP:-0}" = 1 ] && [ "$2" = remove ] && exit 0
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
rc=$?
[ "$rc" = 0 ] && [ "${REMOVE_THEN_FAIL:-0}" = 1 ] && [ "$2" = remove ] && exit 1
[ "$rc" = 0 ] && [ "${REMOVE_CORRUPT:-0}" = 1 ] && [ "$2" = remove ] && printf '{broken' > "$HOME/.claude.json"
exit "$rc"
STUB
chmod +x "$WORK/bin/claude"

# A stand-in program that answers like a connector: apply starts each one once before it moves it. SILENT names a program
# that starts and never answers, NO_TOOLS one that answers with an empty list. Each start and each call is written down.
STARTS="$WORK/starts"; export STARTS
cat > "$WORK/bin/uv" <<'STUB'
#!/usr/bin/env python3
import json, os, sys, time
me = os.path.basename(sys.argv[0])
def note(what): open(os.environ["STARTS"], "a").write(me + " " + what + "\n")
note("start " + os.environ.get("BRIDGE_PORT", "-"))
if os.environ.get("CHILD") == me:  # a program that starts another one, which ignores being asked to stop
    import subprocess
    kid = subprocess.Popen([sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(120)"])
    open(os.environ["STARTS"] + ".child", "w").write(str(kid.pid))
if os.environ.get("CRASH") == me: sys.exit(1)
if os.environ.get("FLOOD") == me:
    while True: sys.stdout.write("x" * 65536)
if os.environ.get("SILENT") == me:
    open(os.environ["STARTS"] + ".pid", "w").write(str(os.getpid()))
    time.sleep(120)
print("a line that is not a message", flush=True)
for line in sys.stdin:
    m = json.loads(line)
    if m["method"] == "initialize": r = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": me, "version": "1"}}
    elif m["method"] == "tools/list": r = {"tools": [] if os.environ.get("NO_TOOLS") == me else [{"name": "healthcheck", "inputSchema": {"type": "object"}}]}
    else:
        if "id" in m: note("call " + m["method"])
        continue
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
STUB
chmod +x "$WORK/bin/uv"
for name in npx slack-mcp wa-one wa-two imsg; do cp "$WORK/bin/uv" "$WORK/bin/$name"; done
cp "$WORK/bin/uv" "$WORK/my-own.sh"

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
  "argkey": {"command": "x", "args": ["--t", "@XOXB@"]},
  "tele": {"command": "tele", "args": ["--token", "${TELE}"]},
  "granola": {"type": "http", "url": "https://example.test/mcp"},
  "mine": {"command": "./my-own.sh", "args": ["--flag"]},
  "zed": {"command": "zed-mcp"}
 }}
JSON
# The shape of a Slack bot token, joined here so no scanner takes this file for a leak.
python3 -c 'import sys; p = sys.argv[1]; t = open(p).read().replace("@XOXB@", "xox" + "b-FAKE-not-a-real-token-1234567890"); open(p, "w").write(t)' "$LIST"
mkdir -p "$AGENTS"; printf -- '---\nname: zed\ndescription: written by hand\n---\nmine\n' > "$AGENTS/zed.md"
cp "$AGENTS/zed.md" "$WORK/zed.before"
cp "$LIST" "$WORK/list.before"

keys() { python3 -c 'import json,sys; print(" ".join(sorted(json.load(open(sys.argv[1]))["mcpServers"])))' "$LIST"; }
run() { (cd "$WORK" && PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang en "$@"); }
# A new throwaway home whose list is read from stdin.
fresh() {
  rm -rf "${WORK:?}/home"; sandbox_home "$WORK/home"
  mkdir -p "$AGENTS"; rm -f "$CALLS"
  cat > "$LIST"
}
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
if ! grep -q "b-FAKE-not-a-real\|made-up-value" <<<"$TEXT$PLAN"; then pass "no key value is printed"; else fail "a key value was printed"; fi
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
if ! grep -rq 'b-FAKE-not-a-real\|made-up-value' "$AGENTS" "$STATE" "$BACKUPS"; then pass "no key is in any helper file, backup or state"; else fail "a key leaked"; fi
cmp -s "$AGENTS/zed.md" "$WORK/zed.before" && pass "a helper file the person wrote is untouched" || fail "zed.md changed"
B="$(find "$BACKUPS" -name 'whatsapp-*.json' | head -1)"
perm=$(ls -ld "$B" 2>/dev/null | cut -c1-10)   # no stat: its permission letters differ between GNU and BSD (PORTABILITY.md #1)
if [ -n "$B" ] && [ "$perm" = "-rw-------" ]; then pass "the backup is readable only by its owner"; else fail "backup missing or readable by others"; fi
if python3 - "$BACKUPS" "$WORK/list.before" <<'PY'
import glob, json, os, sys
before = json.load(open(sys.argv[2]))["mcpServers"]
files = glob.glob(os.path.join(sys.argv[1], "*.json"))
assert len(files) == 3, files
for f in files:
    saved = json.load(open(f))
    assert saved["entry"] == before[saved["name"]], saved["name"]
PY
then pass "each backup keeps its entry exactly as it was, \${VARIABLE} references included"; else fail "a backup changed its entry"; fi
if python3 - "$STATE" "$BACKUPS" <<'PY'
import json, os, sys
moved = json.load(open(sys.argv[1]))["moved"]
assert sorted(moved) == ["imessage", "slack", "whatsapp"], moved
for name, record in moved.items():
    assert os.path.exists(record["backup"]) and os.path.exists(record["helper"]), name
PY
then pass "every move is recorded with its backup and its helper file"; else fail "the record of moves is wrong"; fi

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

echo "== case 5b: the entry came back by hand, Claude Code refuses to put it back, or the file is not ours =="
run apply --only whatsapp >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]["whatsapp"]={"command":"their-own"}; json.dump(d,open(p,"w"))' "$LIST"
OUT="$(run plan --json)"
if grep -q "would run twice" <<<"$OUT"; then pass "an entry back in the list beside its helper file is called out, not counted as done"; else fail "plan hides the double: $OUT"; fi
OUT="$(run restore whatsapp)"
if grep -q "already back in Claude Code's list" <<<"$OUT" && [ ! -e "$AGENTS/whatsapp.md" ] && grep -q '"their-own"' "$LIST"; then
  pass "the entry the person put back is never overwritten, and the helper file goes so it does not run twice"; else fail "restore over a present entry: $OUT"; fi
cp "$WORK/list.before" "$LIST"
run apply --only whatsapp >/dev/null
OUT="$(FAIL_ADD=1 run restore whatsapp)"; rc=$?
if [ "$rc" = 1 ] && grep -q "Could not put whatsapp back" <<<"$OUT" && grep -q "did not put it back in its list" <<<"$OUT" && grep -q "connector-helpers-backup" <<<"$OUT" && [ -f "$AGENTS/whatsapp.md" ]; then
  pass "a refused restore says what failed and where the backup is, and keeps the helper file"; else fail "refused restore unclear: $OUT"; fi
printf -- '---\nname: whatsapp\n---\nwritten by hand later\n' > "$AGENTS/whatsapp.md"
OUT="$(run restore whatsapp)"
if grep -q "was not made by this script" <<<"$OUT" && grep -q 'written by hand later' "$AGENTS/whatsapp.md"; then pass "a helper file the person replaced is left alone"; else fail "restore touched a file that is not ours: $OUT"; fi
if grep -q "Restored whatsapp: back in Claude Code's list" <<<"$OUT" && grep -q "it will run twice" <<<"$OUT" && ! grep -q "helper file removed" <<<"$OUT"; then
  pass "restore does not say it removed a file it kept, and warns that it can run twice"; else fail "restore said the wrong thing about the file it kept: $OUT"; fi
rm -f "$AGENTS/whatsapp.md"
cp "$WORK/list.before" "$LIST"; rm -f "$STATE"; rm -rf "$BACKUPS"
run apply --only whatsapp >/dev/null
printf -- '---\nname: whatsapp\n---\nwritten by hand later\n' > "$AGENTS/whatsapp.md"
OUT="$(PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang es restore whatsapp)"
if grep -q "correrá dos veces" <<<"$OUT" && ! grep -q "archivo de ayudante eliminado" <<<"$OUT" && grep -q 'written by hand later' "$AGENTS/whatsapp.md"; then
  pass "the same in Spanish"; else fail "no Spanish for the file that was kept: $OUT"; fi
rm -f "$AGENTS/whatsapp.md"
cp "$WORK/list.before" "$LIST"; rm -f "$STATE"; rm -rf "$BACKUPS"

echo "== case 6: Claude Code refuses the change: the connector stays exactly where it was =="
: > "$CALLS"
FAIL_REMOVE=1 run apply >/dev/null; rc=$?
if [ "$rc" = 1 ] && [ "$(keys)" = "$ALL" ] && [ ! -e "$AGENTS/whatsapp.md" ] && [ ! -e "$AGENTS/imessage.md" ] && [ ! -e "$AGENTS/slack.md" ]; then
  pass "exit 1, list unchanged, no helper file left behind"; else fail "refused remove left a mess (rc=$rc, list $(keys))"; fi
if [ -z "$(ls "$BACKUPS" 2>/dev/null)" ] && python3 -c 'import json,sys; assert not json.load(open(sys.argv[1])).get("moved"), "a move was recorded"' "$STATE"; then
  pass "no backup and no record of a move that did not happen"; else fail "a failed move left a backup or a record"; fi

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

echo "== case 11: a key hides in more places than its name: each keeps its connector where it is =="
# Made up, joined here so no scanner takes this file for a leak: shapes of Slack browser tokens and of a long hex key.
S1="xox""c-1111111111-2222222222"; S2="xox""d-3333333333-4444444444"; H40="0123456789abcdef0123456789abcdef01234567"
# The shapes a stdio wrapper such as mcp-remote carries a key in, a password in a web address, a bot id joined to its token, a
# token written as three dotted parts that are each short: all made up, all joined here.
H36="0123456789abcdef0123456789abcdef0123"
URLK="https://mcp.example.test/sse?api""key=$H36"
HDRK="X-Api-""Key:$H36"
PGURL="postgres""://app:""pw12""@db.example.test/x"
BOT="123456789"":""AAHx9Zk2LmQ8rT5vW1yB3nC7dF0gJ4pS6uX"
D1="aB3dE5fG7hI9jK1lM3nO"; D2="pQ7rS9tU1v"; D3="wX3yZ5aB7cD9eF1gH3iJ5kL7m"
# A key between slashes or after a '#' in a web address, a key inside a text that is JSON, a key that starts with a slash.
R32="aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ"; TOKN="tok""en"
fresh <<JSON
{"mcpServers": {
  "slack": {"command": "slack-mcp", "args": ["--t", "$S1"]},
  "whatsapp": {"command": "uv", "args": ["--token", "short", "run", "x.py"]},
  "imessage": {"command": "uv", "args": ["--t", "$H40", "run", "x.py"]},
  "k4": {"command": "x", "env": {"SLACK_XOXD": "$S2"}},
  "k5": {"command": "x", "args": ["--password=letmein"]},
  "k6": {"command": "x", "args": ["$PGURL"]},
  "k7": {"command": "x", "args": ["--t", "aB3-xK9_pQ2lM7nR5tY1uV8wZ4cD6eF0gH"]},
  "k8": {"command": "npx", "args": ["-y", "mcp-remote", "$URLK"]},
  "k9": {"command": "npx", "args": ["mcp-remote", "https://mcp.example.test/sse", "--header", "$HDRK"]},
  "k10": {"command": "x", "args": ["$BOT"]},
  "k11": {"command": "x", "args": ["$D1.$D2.$D3"]},
  "k12": {"command": "npx", "args": ["-y", "mcp-remote", "https://mcp.example.test/k/$R32/sse"]},
  "k13": {"command": "npx", "args": ["-y", "mcp-remote", "https://mcp.example.test/mcp#$R32"]},
  "k14": {"command": "x", "args": ["--config", "{\"$TOKN\":\"$R32\"}"]},
  "k15": {"command": "x", "args": ["--config", "{\"$TOKN\":\"abc123\"}"]},
  "k16": {"command": "x", "env": {"API_KEY": "/$R32"}},
  "k17": {"command": "x", "args": ["--t", "/$R32"]}
}}
JSON
cp "$LIST" "$WORK/c11.before"
PLAN="$(run plan --json)"
if python3 - "$PLAN" <<'PY'
import json, sys
rows = json.loads(sys.argv[1])
assert len(rows) == 17, rows
for row in rows:
    assert row["action"] == "stay" and "looks like a key" in row["why"], row
PY
then pass "a Slack browser token, a key flag, a long hex key, a token under an innocent name, a password flag, a password in a web address, a random run, a key in a web address's query, a key in a header, a bot id joined to its token and a dotted token each keep the connector"; else fail "a key shape slipped through: $PLAN"; fi
if python3 - "$PLAN" <<'PY'
import json, sys
rows = {row["name"]: row for row in json.loads(sys.argv[1])}
for name in ("k12", "k13", "k14", "k15", "k16", "k17"):
    assert rows[name]["action"] == "stay" and "looks like a key" in rows[name]["why"], rows[name]
PY
then pass "a key between slashes or after a '#' in a web address, a key inside JSON text (long or short), and a key that starts with a slash each keep the connector"; else fail "a key in a web address path, a fragment, JSON text or after a slash slipped through: $PLAN"; fi
: > "$CALLS"; OUT="$(run apply)"
if [ ! -s "$CALLS" ] && cmp -s "$LIST" "$WORK/c11.before" && [ -z "$(ls "$AGENTS")" ] && ! grep -q "$S1\|$S2\|$H36\|$BOT\|$D1\|$R32" <<<"$OUT$PLAN"; then
  pass "apply moves none of them, copies none of them and prints none of them"; else fail "apply moved a connector that holds a key: $OUT"; fi
fresh <<'JSON'
{"mcpServers": {
  "slack": {"command": "npx", "args": ["-y", "slack-mcp-server-for-teams-integration-v2"]},
  "imessage": {"command": "uv", "args": ["--directory", "/Users/someone42/projects/imessage-mcp-server-checkout", "run", "main.py"]},
  "whatsapp": {"command": "uv", "args": ["--disk-cache-size", "100"], "env": {"SLACK_TEAM_ID": "T0123ABCDE", "LANGUAGE": "es"}}
}}
JSON
OUT="$(run plan --json)"
if python3 - "$OUT" <<'PY'
import json, sys
assert {r["name"]: r["action"] for r in json.loads(sys.argv[1])} == {"slack": "move", "imessage": "move", "whatsapp": "move"}
PY
then pass "a package name made of words, a folder path with digits and short ids are not mistaken for keys"; else fail "a false alarm: $OUT"; fi
fresh <<'JSON'
{"mcpServers": {
  "whatsapp": {"command": "node", "args": ["server.js", "--auth-data-path", "/Users/someone42/.wwebjs_auth", "--no-auth", "--store", "whatsapp_messages_store_20240101_120000"], "env": {"WHATSAPP_SESSION_DIR": "/Users/someone42/wa-session"}},
  "imessage": {"command": "uv", "args": ["run", "main.py", "--session-dir=~/imessage-session"]},
  "slack": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-slack@2.1.0"]}
}}
JSON
OUT="$(run plan --json)"
if python3 - "$OUT" <<'PY'
import json, sys
assert {r["name"]: r["action"] for r in json.loads(sys.argv[1])} == {"whatsapp": "move", "imessage": "move", "slack": "move"}
PY
then pass "a flag or setting named like a key that holds a folder, a switch with no value and a store name with a date are not keys"; else fail "a false alarm on a folder setting: $OUT"; fi
# Judging a text that starts with a slash like any other must not turn folders into keys: absolute paths with digits and a
# date, a drive-letter path, a database path in a setting, and ids inside a JSON setting.
fresh <<'JSON'
{"mcpServers": {
  "slack": {"command": "npx", "args": ["-y", "slack-mcp-server@latest", "--config", "{\"channels\":\"C0123ABCDEF,C0456GHIJKL\"}"]},
  "imessage": {"command": "npx", "args": ["-y", "imessage-mcp"], "env": {"IMESSAGE_DB_PATH": "/Users/someone42/Library/Messages/chat.db"}},
  "whatsapp": {"command": "uv", "args": ["--directory", "C:/Users/someone42/whatsapp-mcp", "run", "main.py", "--store", "/Users/someone42/stores/20240101/messages-4821"]}
}}
JSON
OUT="$(run plan --json)"
if python3 - "$OUT" <<'PY'
import json, sys
assert {r["name"]: r["action"] for r in json.loads(sys.argv[1])} == {"slack": "move", "imessage": "move", "whatsapp": "move"}
PY
then pass "an absolute path with digits and a date, a drive-letter path, a database path and ids in a JSON setting are not keys"; else fail "a false alarm on a path or an id: $OUT"; fi

echo "== case 12: two names that differ only by capitals share one file on a Mac: both stay =="
fresh <<'JSON'
{"mcpServers": {"WhatsApp": {"command": "wa-one"}, "whatsapp": {"command": "wa-two"}, "slack": {"command": "slack-mcp"}}}
JSON
cp "$LIST" "$WORK/c12.before"
OUT="$(run plan)"
if [ "$(grep -c "same name apart from capital letters" <<<"$OUT")" = 2 ]; then pass "plan says why each of the two stays"; else fail "twin lines missing: $OUT"; fi
run apply >/dev/null; rc=$?
if [ "$rc" = 0 ] && [ "$(keys)" = "WhatsApp whatsapp" ] && [ ! -e "$AGENTS/whatsapp.md" ] && [ ! -e "$AGENTS/WhatsApp.md" ] && [ -n "$(ls "$BACKUPS")" ] && python3 -c 'import os,sys; assert not [f for f in os.listdir(sys.argv[1]) if "whatsapp" in f.lower()]' "$BACKUPS"; then
  pass "neither is moved, neither gets a helper file or a backup, slack still moves"; else fail "a twin was moved or lost (list $(keys))"; fi
python3 - "$LIST" "$WORK/c12.before" <<'PY' && pass "both entries are exactly as they were" || fail "a twin entry changed"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now["WhatsApp"] == before["WhatsApp"] and now["whatsapp"] == before["whatsapp"]
PY

echo "== case 13: the remove took effect but Claude Code still exited with an error: nothing is lost =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}, "granola": {"type": "http", "url": "https://example.test/mcp"}}}
JSON
cp "$LIST" "$WORK/c13.before"
OUT="$(REMOVE_THEN_FAIL=1 run apply)"; rc=$?
if [ "$rc" = 0 ] && grep -q "Moved whatsapp" <<<"$OUT" && [ "$(keys)" = "granola" ] && [ -f "$AGENTS/whatsapp.md" ]; then
  pass "the list says it is gone, so it is reported as moved and its helper file stays"; else fail "wrong after a remove with an error exit (rc=$rc): $OUT"; fi
python3 -c 'import json,sys; assert "whatsapp" in json.load(open(sys.argv[1]))["moved"]' "$STATE" && pass "the move is recorded" || fail "no record of the move"
run restore whatsapp >/dev/null
python3 - "$LIST" "$WORK/c13.before" <<'PY' && pass "restore brings it back as it was" || fail "restore after an error exit differs"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before
PY

echo "== case 14: Claude Code says it worked and did nothing: the connector stays, no helper file is left =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}}}
JSON
cp "$LIST" "$WORK/c14.before"
OUT="$(REMOVE_NOOP=1 run apply)"; rc=$?
if [ "$rc" = 1 ] && grep -q "Could not move whatsapp" <<<"$OUT" && cmp -s "$LIST" "$WORK/c14.before" && [ ! -e "$AGENTS/whatsapp.md" ]; then
  pass "exit 1, list unchanged, helper file removed"; else fail "a remove that did nothing was trusted (rc=$rc): $OUT"; fi
if [ -z "$(ls "$BACKUPS" 2>/dev/null)" ] && python3 -c 'import json,sys; assert not json.load(open(sys.argv[1])).get("moved")' "$STATE"; then
  pass "no backup and no record left for a move that did not happen"; else fail "leftovers after a remove that did nothing"; fi

echo "== case 15: the list cannot be read after the remove: nothing is deleted, the way back is named =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}, "granola": {"type": "http", "url": "https://example.test/mcp"}}}
JSON
cp "$LIST" "$WORK/c15.before"
OUT="$(REMOVE_CORRUPT=1 run apply)"; rc=$?
if [ "$rc" = 1 ] && grep -q "Could not tell whether whatsapp was taken out" <<<"$OUT" && [ -f "$AGENTS/whatsapp.md" ] && [ -n "$(ls "$BACKUPS")" ] \
   && python3 -c 'import json,sys; assert "whatsapp" in json.load(open(sys.argv[1]))["moved"]' "$STATE"; then
  pass "helper file, backup and record are all kept"; else fail "an unreadable list was taken as an answer (rc=$rc): $OUT"; fi
OUT="$(run restore whatsapp)"; rc=$?
if [ "$rc" = 1 ] && grep -q "cannot be read right now" <<<"$OUT" && [ -f "$AGENTS/whatsapp.md" ]; then pass "restore waits for a readable list instead of guessing"; else fail "restore guessed: $OUT"; fi
printf '{"mcpServers": {"granola": {"type": "http", "url": "https://example.test/mcp"}}}' > "$LIST"
run restore whatsapp >/dev/null
python3 - "$LIST" "$WORK/c15.before" <<'PY' && pass "once the list is readable, restore puts the connector back as it was" || fail "restore after an unreadable list differs"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before
PY

echo "== case 16: a damaged record of moves is never written over =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}, "slack": {"command": "slack-mcp"}}}
JSON
cp "$LIST" "$WORK/c16.before"
run apply >/dev/null
python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]["imessage"]={"command":"imsg"}; json.dump(d,open(p,"w"))' "$LIST"
printf '{"moved": {"whatsapp": ' > "$STATE"; cp "$STATE" "$WORK/state.damaged"
: > "$CALLS"
OUT="$(run apply)"; rc=$?
if [ "$rc" = 1 ] && grep -q "cannot be read" <<<"$OUT" && cmp -s "$STATE" "$WORK/state.damaged" && [ ! -s "$CALLS" ] && [ "$(keys)" = "imessage" ]; then
  pass "apply refuses, asks Claude Code for nothing and leaves the damaged file as it is"; else fail "apply went on over a damaged record (rc=$rc): $OUT"; fi
[ -z "$(run offer)" ] && cmp -s "$STATE" "$WORK/state.damaged" && pass "the offer stays silent and writes nothing" || fail "the offer touched a damaged record"
grep -q "cannot be read" <<<"$(run plan)" && pass "plan says so" || fail "plan does not mention the damaged record"
run restore --all >/dev/null; rc=$?
if [ "$rc" = 0 ] && [ "$(keys)" = "imessage slack whatsapp" ] && [ ! -e "$AGENTS/whatsapp.md" ] && [ ! -e "$AGENTS/slack.md" ] && cmp -s "$STATE.damaged" "$WORK/state.damaged"; then
  pass "restore --all rebuilds the list of moves from the helper files and backups, and keeps the damaged file beside the new record"; else fail "restore from a damaged record: list $(keys) rc=$rc"; fi
python3 - "$LIST" "$WORK/c16.before" <<'PY' && pass "the two connectors are back exactly as they were" || fail "a rebuilt restore changed an entry"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now["whatsapp"] == before["whatsapp"] and now["slack"] == before["slack"]
PY
python3 -c 'import json,sys; assert json.load(open(sys.argv[1])).get("moved") == {}' "$STATE" && pass "the new record is readable and empty" || fail "the new record is wrong"

echo "== case 17: the record is gone but the helper file and backup are not: restore still finds the way back =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}, "notes": {"command": "notes-mcp"}}}
JSON
cp "$LIST" "$WORK/c17.before"
run apply >/dev/null
rm -f "$STATE"
: > "$CALLS"
OUT="$(run restore notes)"; rc=$?
if [ "$rc" = 1 ] && grep -q "was not moved by this script" <<<"$OUT" && [ ! -s "$CALLS" ]; then pass "a name this script never moved still asks Claude Code for nothing"; else fail "restore of a stranger acted: $OUT"; fi
run restore whatsapp >/dev/null
python3 - "$LIST" "$WORK/c17.before" <<'PY' && [ ! -e "$AGENTS/whatsapp.md" ] && pass "the newest backup brings it back and the helper file goes" || fail "restore without a record failed"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before
PY
printf '{"moved": {"whatsapp": "oops"}}' > "$STATE"
run apply >/dev/null; printf '{"moved": {"whatsapp": "oops"}}' > "$STATE"
OUT="$(run restore whatsapp 2>&1)"; rc=$?
if [ "$rc" = 0 ] && ! grep -q "Traceback" <<<"$OUT" && grep -q "Restored whatsapp" <<<"$OUT"; then pass "a record that is not a record does not crash restore"; else fail "restore crashed on a bad record: $OUT"; fi

echo "== case 18: a helper file named like a connector but not ours, even a folder, never crashes or gets replaced =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}, "slack": {"command": "slack-mcp"}}}
JSON
mkdir -p "$AGENTS/slack.md"
OUT="$(run plan 2>&1)"
if ! grep -q "Traceback" <<<"$OUT" && grep -q "slack: a helper file named slack already exists" <<<"$OUT"; then pass "a folder in the way is a clash, not a crash"; else fail "folder in the way: $OUT"; fi
run apply >/dev/null; rc=$?
if [ "$rc" = 0 ] && [ -f "$AGENTS/whatsapp.md" ] && [ -d "$AGENTS/slack.md" ] && [ "$(keys)" = "slack" ]; then pass "the others still move and the folder is left alone"; else fail "apply with a folder in the way (rc=$rc, list $(keys))"; fi

echo "== case 19: a backup is never overwritten, even in the same second =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}}}
JSON
run apply >/dev/null; run restore whatsapp >/dev/null; run apply >/dev/null
if python3 - "$BACKUPS" <<'PY'
import glob, json, os, sys
files = glob.glob(os.path.join(sys.argv[1], "whatsapp-*.json"))
assert len(files) == 2, files
assert all(json.load(open(f))["name"] == "whatsapp" for f in files)
PY
then pass "two moves of the same connector leave two backups"; else fail "a backup was overwritten"; fi
if python3 - "$SCRIPT" "$WORK/bk" <<'PY'
import importlib.util, pathlib, sys
spec = importlib.util.spec_from_file_location("connector_helpers", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
folder = pathlib.Path(sys.argv[2])
first = mod.write_new(folder, "whatsapp-20260101000000", "first")
second = mod.write_new(folder, "whatsapp-20260101000000", "second")
assert first != second and first.read_text() == "first" and second.read_text() == "second"
PY
then pass "a name already taken gets a number: the first backup is never replaced, whatever the clock says"; else fail "write_new replaced a backup"; fi

echo "== case 20: characters that end a line in YAML or JavaScript are escaped in the helper file =="
echo '{}' | fresh
python3 - "$LIST" <<'PY'
import json, sys
json.dump({"mcpServers": {"imessage": {"command": "uv", "args": ["run", "a" + chr(0x2028) + "b" + chr(0x85) + "c"]}}}, open(sys.argv[1], "w"))
PY
run apply >/dev/null
if python3 - "$AGENTS/imessage.md" <<'PY'
import sys
text = open(sys.argv[1], encoding="utf-8").read()
assert not any(ch in text for ch in (chr(0x2028), chr(0x2029), chr(0x85))), "a raw line end is in the file"
assert "\\" + "u2028" in text and "\\" + "u0085" in text, "the escapes are missing"
PY
then pass "no raw line separator reaches the front matter, and the value still reads the same"; else fail "a line separator was written raw"; fi

echo "== case 21: a helper file of ours whose record is gone is never overwritten by another connector of that name =="
newlist() { python3 -c 'import json,sys; p=sys.argv[1]; d=json.load(open(p)); d["mcpServers"]=json.loads(sys.argv[2]); json.dump(d,open(p,"w"))' "$LIST" "$1"; }
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one", "args": ["run", "one.py"]}}}
JSON
cp "$LIST" "$WORK/c21.before"
run apply >/dev/null
cp "$AGENTS/whatsapp.md" "$WORK/c21.helper"
rm -f "$STATE"
# The same name again, added by hand.
newlist '{"whatsapp": {"command": "wa-two"}}'
cp "$LIST" "$WORK/c21.two"
: > "$CALLS"
OUT="$(run plan)"
if grep -q "whatsapp: a helper file this script made for whatsapp is already there" <<<"$OUT" && grep -q "restore whatsapp" <<<"$OUT"; then
  pass "plan says the connector stays and how to bring the first one back"; else fail "no line about the helper file that is already there: $OUT"; fi
run apply >/dev/null
if cmp -s "$AGENTS/whatsapp.md" "$WORK/c21.helper" && cmp -s "$LIST" "$WORK/c21.two" && [ ! -s "$CALLS" ]; then
  pass "apply leaves the first helper file, the new entry and Claude Code alone"; else fail "apply took over a helper file"; fi
# Restoring the first one while the new entry holds its name must not delete the only file that still holds the first
# connector: nothing is changed, and the message says what to do.
: > "$CALLS"
OUT="$(run restore whatsapp)"; rc=$?
if [ "$rc" = 1 ] && cmp -s "$AGENTS/whatsapp.md" "$WORK/c21.helper" && cmp -s "$LIST" "$WORK/c21.two" && [ ! -s "$CALLS" ] \
   && grep -q "nothing was changed" <<<"$OUT" && grep -q "rename or remove the one in Claude Code's list first" <<<"$OUT"; then
  pass "restore with the name taken changes nothing, keeps the helper file and says to rename or remove the one in the list first"; else fail "restore over a name that is taken (rc=$rc): $OUT"; fi
# The same, in Spanish.
grep -q "no se cambió nada" <<<"$(PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang es restore whatsapp)" && pass "the same message in Spanish" || fail "no Spanish for the name that is taken"
# Taking the new entry out of the list (here: by hand) lets restore bring the first connector back, and nothing else changes.
newlist '{}'
run restore whatsapp >/dev/null; rc=$?
if [ "$rc" = 0 ] && [ ! -e "$AGENTS/whatsapp.md" ] && python3 - "$LIST" "$WORK/c21.before" "$BACKUPS" <<'PY'
import glob, json, os, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before, now
files = glob.glob(os.path.join(sys.argv[3], "whatsapp-*.json"))
assert len(files) == 1 and json.load(open(files[0]))["entry"]["command"] == "wa-one"
PY
then pass "with the name free, restore brings the first connector back exactly as it was, and its backup is still there"; else fail "restore of the first connector after the name was freed (rc=$rc)"; fi
# The same name in other capitals: the case that overwrote the first helper file on a Mac.
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one", "args": ["run", "one.py"]}}}
JSON
run apply >/dev/null
cp "$AGENTS/whatsapp.md" "$WORK/c21.helper"
rm -f "$STATE"
newlist '{"WhatsApp": {"command": "wa-two"}}'
cp "$LIST" "$WORK/c21.two"
: > "$CALLS"
run apply >/dev/null
if cmp -s "$AGENTS/whatsapp.md" "$WORK/c21.helper" && cmp -s "$LIST" "$WORK/c21.two" && [ ! -s "$CALLS" ]; then
  pass "a connector named like the helper file in other capitals stays, and the helper file is not overwritten"; else fail "a capitals twin took over a helper file"; fi
run restore whatsapp >/dev/null; rc=$?
python3 - "$LIST" "$WORK/c21.before" <<'PY' && [ "$rc" = 0 ] && [ ! -e "$AGENTS/whatsapp.md" ] && pass "the first connector comes back as it was, beside the new one" || fail "the first connector could not be brought back (rc=$rc)"
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now["whatsapp"] == before["whatsapp"] and now["WhatsApp"] == {"command": "wa-two"}
PY

echo "== case 22: the backup the record names is gone but another one is there: restore uses it =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "uv", "args": ["run", "wa.py"]}}}
JSON
cp "$LIST" "$WORK/c22.before"
run apply >/dev/null; run restore whatsapp >/dev/null; run apply >/dev/null
NEWEST="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["moved"]["whatsapp"]["backup"])' "$STATE")"
rm -f "$NEWEST"
OUT="$(run restore whatsapp)"; rc=$?
python3 - "$LIST" "$WORK/c22.before" <<'PY'
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before
PY
if [ "$?" = 0 ] && [ "$rc" = 0 ] && grep -q "Restored whatsapp" <<<"$OUT" && [ ! -e "$AGENTS/whatsapp.md" ]; then
  pass "an older backup of the same connector brings it back"; else fail "restore gave up with a backup left (rc=$rc): $OUT"; fi

echo "== case 23: the record of a move is kept and a connector with that name in other capitals is added =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one", "args": ["run", "one.py"]}}}
JSON
cp "$LIST" "$WORK/c23.before"
run apply >/dev/null
cp "$AGENTS/whatsapp.md" "$WORK/c23.helper"
newlist '{"WhatsApp": {"command": "wa-two"}}'
cp "$LIST" "$WORK/c23.two"
OUT="$(run plan)"
if grep -q "WhatsApp: another connector has the same name apart from capital letters" <<<"$OUT" && ! grep -q "record of that move is gone" <<<"$OUT" \
   && grep -q "whatsapp: already a helper" <<<"$OUT"; then
  pass "plan calls the new one a twin, not an orphan, and still lists the first as a helper"; else fail "plan mislabels the twin or loses the first connector: $OUT"; fi
: > "$CALLS"
OUT="$(run restore WhatsApp)"; rc=$?
if [ "$rc" = 1 ] && grep -q "was not moved by this script" <<<"$OUT" && cmp -s "$AGENTS/whatsapp.md" "$WORK/c23.helper" && cmp -s "$LIST" "$WORK/c23.two" && [ ! -s "$CALLS" ]; then
  pass "restoring the new one by its own name never deletes the first one's helper file, and asks Claude Code for nothing"; else fail "restore of the twin touched something (rc=$rc): $OUT"; fi
run restore whatsapp >/dev/null; rc=$?
if [ "$rc" = 0 ] && [ ! -e "$AGENTS/whatsapp.md" ] && python3 - "$LIST" "$WORK/c23.before" <<'PY'
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now["whatsapp"] == before["whatsapp"] and now["WhatsApp"] == {"command": "wa-two"}, now
PY
then pass "restoring the first by its own name brings it back beside the new one"; else fail "the first connector could not be brought back beside its twin (rc=$rc)"; fi

echo "== case 24: the helper file of a moved connector is gone or was changed by hand: plan says nothing this script made starts it =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one", "args": ["run", "one.py"]}, "granola": {"type": "http", "url": "https://example.test/mcp"}}}
JSON
cp "$LIST" "$WORK/c24.before"
run apply >/dev/null
rm -f "$AGENTS/whatsapp.md"
OUT="$(run plan)"
if grep -q "whatsapp: moved earlier, but its helper file is gone" <<<"$OUT" && grep -q "Claude Code's list, so nothing this script made starts it\. To bring it back" <<<"$OUT" && grep -q "restore whatsapp" <<<"$OUT" && ! grep -q "already a helper" <<<"$OUT" && ! grep -q "runs nowhere" <<<"$OUT"; then
  pass "plan does not call it a helper any more, does not claim it runs nowhere, and says how to bring it back"; else fail "plan hides a connector whose helper file is gone: $OUT"; fi
grep -q "así que nada de lo que hizo este script lo inicia. Para devolverlo" <<<"$(PATH="$WORK/bin:$PATH" python3 "$SCRIPT" --lang es plan)" && pass "the same in Spanish" || fail "no Spanish for a connector whose helper file is gone"
if python3 - "$(run plan --json)" <<'PY'
import json, sys
rows = {r["name"]: r["action"] for r in json.loads(sys.argv[1])}
assert rows == {"whatsapp": "lost", "granola": "stay"}, rows
PY
then pass "the plan's data says lost, so a program can tell"; else fail "the lost connector is not in the plan's data"; fi
: > "$CALLS"; run apply >/dev/null
[ ! -s "$CALLS" ] && [ ! -e "$AGENTS/whatsapp.md" ] && pass "apply moves nothing and writes nothing for it" || fail "apply acted on a connector that runs nowhere"
printf -- '---\nname: whatsapp\n---\nwritten by hand later\n' > "$AGENTS/whatsapp.md"
grep -q "whatsapp: moved earlier, but its helper file is gone (or was changed by hand)" <<<"$(run plan)" && pass "a file changed by hand is not counted as the helper either" || fail "plan trusts a file that is not ours"
rm -f "$AGENTS/whatsapp.md"
run restore whatsapp >/dev/null; rc=$?
if [ "$rc" = 0 ] && python3 - "$LIST" "$WORK/c24.before" <<'PY'
import json, sys
now, before = (json.load(open(p))["mcpServers"] for p in sys.argv[1:3])
assert now == before, now
PY
then pass "restore brings it back from its backup as it was"; else fail "restore of a connector whose helper file is gone (rc=$rc)"; fi

echo "== case 25: a connector that does not answer in time, or has no tools, never leaves the list; the others still move =="
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one"}, "imessage": {"command": "imsg"}, "slack": {"command": "slack-mcp"}}}
JSON
rm -f "$STARTS" "$STARTS.pid"
OUT="$(SILENT=wa-one NO_TOOLS=imsg CONNECTOR_HELPERS_ANSWER_SECONDS=2 run apply)"; rc=$?
if [ "$rc" = 1 ] && [ "$(keys)" = "imessage whatsapp" ] && [ "$(cat "$CALLS")" = "mcp remove --scope user slack" ]; then
  pass "only the one that answered was taken out of the list"; else fail "apply moved one that does not answer (rc=$rc, list $(keys)): $OUT"; fi
if [ ! -e "$AGENTS/whatsapp.md" ] && [ ! -e "$AGENTS/imessage.md" ] && [ -f "$AGENTS/slack.md" ] && [ "$(find "$BACKUPS" -name '*.json' | wc -l | tr -d ' ')" = 1 ]; then
  pass "no helper file and no backup is left for the ones that stayed"; else fail "something was left behind"; fi
if [ "$(grep -c "did not list its tools within 2 seconds" <<<"$OUT")" = 2 ]; then pass "it says why each one stayed"; else fail "no reason given: $OUT"; fi
if ! kill -0 "$(cat "$STARTS.pid")" 2>/dev/null; then pass "the program that never answered was stopped"; else fail "the silent program is still running"; fi
if ! grep -q " call " "$STARTS"; then pass "the check opens and lists: it never uses a tool"; else fail "the check called: $(cat "$STARTS")"; fi
OUT="$(run apply)"
if [ "$(keys)" = "" ] && [ -f "$AGENTS/whatsapp.md" ] && grep -q "in a new conversation ask for a health check" <<<"$OUT"; then
  pass "once they answer, a later apply moves them and says how to try it"; else fail "a later apply did not move them: $OUT"; fi
fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "no-such-program-here"}}}
JSON
run apply >/dev/null; rc=$?
if [ "$rc" = 1 ] && [ "$(keys)" = "whatsapp" ] && [ ! -e "$CALLS" ]; then pass "a program that is not installed stays in the list"; else fail "a missing program was moved (rc=$rc)"; fi

echo "== case 26: whatever the check started ends with it, however the program ends =="
gone() { for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$1" 2>/dev/null || return 0; sleep 0.3; done; return 1; }
one() { fresh <<'JSON'
{"mcpServers": {"whatsapp": {"command": "wa-one"}}}
JSON
  rm -f "$STARTS" "$STARTS.pid" "$STARTS.child"; }
one; CHILD=wa-one run apply >/dev/null
if [ "$(keys)" = "" ] && gone "$(cat "$STARTS.child")"; then pass "a program that answers and ends by itself leaves no child running"; else fail "its child is still running"; fi
one; CHILD=wa-one CRASH=wa-one run apply >/dev/null
if [ "$(keys)" = "whatsapp" ] && gone "$(cat "$STARTS.child")"; then pass "a program that crashes leaves no child running and stays in the list"; else fail "crash: child left or connector moved"; fi
one; FLOOD=wa-one run apply >/dev/null
if [ "$(keys)" = "whatsapp" ]; then pass "a program that floods its output stays in the list"; else fail "flood: connector moved"; fi
one
(cd "$WORK" && CHILD=wa-one SILENT=wa-one PATH="$WORK/bin:$PATH" exec python3 -c 'import signal, sys, runpy
signal.signal(signal.SIGINT, signal.default_int_handler)  # a background job starts with Ctrl-C ignored
sys.argv = [sys.argv[1], "--lang", "en", "apply"]; runpy.run_path(sys.argv[0], run_name="__main__")' "$SCRIPT" >/dev/null 2>&1) & APPLY=$!
for _ in $(seq 1 100); do [ -s "$STARTS.pid" ] && break; sleep 0.1; done
kill -INT "$APPLY"; wait "$APPLY" 2>/dev/null
if [ -s "$STARTS.pid" ] && gone "$(cat "$STARTS.pid")" && gone "$(cat "$STARTS.child")" && [ "$(keys)" = "whatsapp" ]; then
  pass "stopping apply halfway stops the program and its child, and nothing moved"; else fail "Ctrl-C left something running or moved it"; fi

echo "== case 27: Mycelium Studio reads the same list: nothing moves by itself where it is installed =="
one; mkdir -p "$HOME/Library/Application Support/Mycelium Studio"
OUT="$(run plan)"; OFFER="$(run offer)"; run apply >/dev/null
if [ "$(keys)" = "whatsapp" ] && [ ! -e "$CALLS" ] && [ ! -e "$AGENTS/whatsapp.md" ] && [ -z "$OFFER" ] && grep -q "Mycelium Studio" <<<"$OUT"; then
  pass "plan says why, there is no offer and apply moves nothing"; else fail "it would leave Studio without the connector: $OUT$OFFER"; fi
run apply --only whatsapp >/dev/null
[ "$(keys)" = "" ] && [ -f "$AGENTS/whatsapp.md" ] && pass "naming it moves it anyway" || fail "--only did not move it"

echo; echo "passed=$PASS failed=$FAIL"; [ "$FAIL" = 0 ]
