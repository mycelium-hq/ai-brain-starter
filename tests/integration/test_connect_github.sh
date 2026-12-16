#!/usr/bin/env bash
# Runs scripts/connect-github.sh against a fake `gh`, `pbcopy` and `open`, so the
# guided GitHub sign-in is checked end to end without touching anyone's real
# GitHub login, clipboard or browser. Refs mycelium-hq/tickets#8444.
# check() evaluates its condition string, so shellcheck cannot see out/rc being read.
# shellcheck disable=SC2034
set -u

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
SCRIPT="$REPO/scripts/connect-github.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/connect-github-test.XXXXXX")"
trap 'pkill -f "$WORK/bin/gh" 2>/dev/null; rm -rf "$WORK"' EXIT

FAIL=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; FAIL=1; }
check() { if eval "$2"; then pass "$1"; else fail "$1"; fi; }

mkdir -p "$WORK/bin"
FAKE="$WORK/fake"   # the fake gh keeps its own sign-in state here

cat >"$WORK/bin/gh" <<'GH'
#!/usr/bin/env bash
F="$FAKE_GH_DIR"; mkdir -p "$F"
case "$1 $2" in
  "auth status")
    if [[ -s "$F/login" ]]; then
      echo "github.com"
      echo "  ✓ Logged in to github.com account $(cat "$F/login") (keyring)"
      exit 0
    fi
    echo "You are not logged into any GitHub hosts." >&2; exit 1 ;;
  "auth login")
    [[ -n "${GH_TOKEN:-}${GITHUB_TOKEN:-}" ]] && echo "token-in-env" >"$F/saw_token"
    echo "$*" >"$F/login_args"
    [[ -t 0 ]] && echo "tty" >"$F/stdin_was_tty"
    echo "" >&2
    echo "! First copy your one-time code: AB12-CD34" >&2
    echo "Open this URL to continue in your web browser: https://github.com/login/device" >&2
    for _ in $(seq 1 100); do
      if [[ -e "$F/approve" ]]; then cat "$F/approve" >"$F/login"; echo "✓ Logged in as $(cat "$F/login")" >&2; exit 0; fi
      if [[ -e "$F/expire" ]]; then echo "error: the device code has expired" >&2; exit 1; fi
      sleep 0.1
    done
    exit 1 ;;
  "auth setup-git") echo "$*" >"$F/setup_git"; exit 0 ;;
esac
exit 0
GH
cat >"$WORK/bin/pbcopy" <<'EOF'
#!/usr/bin/env bash
cat >"$FAKE_GH_DIR/clipboard"
EOF
cat >"$WORK/bin/open" <<'EOF'
#!/usr/bin/env bash
echo "$1" >"$FAKE_GH_DIR/opened"
EOF
chmod +x "$WORK/bin/"*

run() { # run <state-name> <args...>: run the script with the fakes first on PATH
  local name="$1"; shift
  FAKE_GH_DIR="$FAKE/$name" PATH="$WORK/bin:$PATH" GH_TOKEN="should-be-ignored" \
    CONNECT_GITHUB_STATE_DIR="$WORK/state-$name" CONNECT_GITHUB_WAIT_SECONDS="${WAITS:-20}" \
    bash "$SCRIPT" "$@"
}

# 1. Not connected: start copies the code, opens the page and returns at once;
#    approving in the "browser" lets wait report the account.
mkdir -p "$FAKE/new"
out="$(run new start --lang en 2>&1)"; rc=$?
check "start exits 0" '[[ $rc -eq 0 ]]'
check "start shows the code" '[[ "$out" == *"AB12-CD34"* ]]'
check "code copied to the clipboard" '[[ "$(cat "$FAKE/new/clipboard" 2>/dev/null)" == "AB12-CD34" ]]'
check "device page opened" '[[ "$(cat "$FAKE/new/opened" 2>/dev/null)" == "https://github.com/login/device" ]]'
check "explains a wrong account" '[[ "$out" == *"not yours"* ]]'
check "gh got no question to answer (web flow, no tty)" 'grep -q -- "--web" "$FAKE/new/login_args" && [[ ! -e "$FAKE/new/stdin_was_tty" ]]'
check "a token in the environment is not used" '[[ ! -e "$FAKE/new/saw_token" ]]'
check "sign-in keeps waiting after start returns" 'kill -0 "$(cat "$WORK/state-new/pid")" 2>/dev/null'
echo "student-one" >"$FAKE/new/approve"
out="$(run new wait --lang en 2>&1)"; rc=$?
check "wait exits 0 after approval" '[[ $rc -eq 0 ]]'
check "wait names the connected account" '[[ "$out" == *"\"student-one\""* ]]'
check "git push is set to use the sign-in" '[[ -e "$FAKE/new/setup_git" ]]'

# 2. Already connected: says so and starts no new sign-in.
mkdir -p "$FAKE/connected"; echo "already-here" >"$FAKE/connected/login"
out="$(run connected --lang en 2>&1)"; rc=$?
check "already connected exits 0" '[[ $rc -eq 0 ]]'
check "already connected names the account" '[[ "$out" == *"\"already-here\""* ]]'
check "already connected starts no sign-in" '[[ ! -e "$FAKE/connected/login_args" ]]'

# 3. switch starts a new sign-in even when connected.
mkdir -p "$FAKE/sw"; echo "wrong-one" >"$FAKE/sw/login"
out="$(run sw switch --lang en 2>&1)"; rc=$?
check "switch asks for a new code" '[[ $rc -eq 0 && "$out" == *"AB12-CD34"* ]]'
echo "right-one" >"$FAKE/sw/approve"
out="$(run sw wait --lang en 2>&1)"
check "switch ends on the new account" '[[ "$out" == *"\"right-one\""* ]]'

# 4. The code expires: wait says so plainly and fails.
mkdir -p "$FAKE/exp"
run exp start >/dev/null 2>&1
touch "$FAKE/exp/expire"
out="$(run exp wait --lang en 2>&1)"; rc=$?
check "expired code fails" '[[ $rc -eq 1 ]]'
check "expired code says to run again" '[[ "$out" == *"expired"* ]]'

# 5. Nobody approves in time: wait says it is still waiting (exit 4), not failed.
mkdir -p "$FAKE/slow"
run slow start >/dev/null 2>&1
out="$(WAITS=2 run slow wait --lang en 2>&1)"; rc=$?
check "slow approval reports still waiting" '[[ $rc -eq 4 && "$out" == *"Still waiting"* ]]'
touch "$FAKE/slow/expire"

# 6. Spanish.
mkdir -p "$FAKE/es"
out="$(run es start --lang es 2>&1)"
check "Spanish messages" '[[ "$out" == *"Tu código de un solo uso es: AB12-CD34"* ]]'
touch "$FAKE/es/expire"

# 7. status changes nothing.
out="$(run connected status --lang en 2>&1)"; rc=$?
check "status reads the account" '[[ $rc -eq 0 && "$out" == *"already-here"* ]]'

exit $FAIL
