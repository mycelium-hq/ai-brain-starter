#!/usr/bin/env bash
# tickets#8101: third-party clones install exactly their pinned commit, or nothing.
# Runs the REAL git_clone_safe from bootstrap.sh against a local fixture repo.
# (https-only is the product rule; here the harness lets `file` through, as in
# test_bootstrap_hermetic_git.sh, so the fixture is reachable.)
set -euo pipefail
BOOTSTRAP="$(cd "$(dirname "$0")/../.." && pwd)/bootstrap.sh"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
fail() { echo "FAIL: $*"; exit 1; }

O="$TMP/origin"
git init -q -b main "$O"
git -C "$O" -c user.name=t -c user.email=t@t.invalid commit -q --allow-empty -m one
PIN="$(git -C "$O" rev-parse HEAD)"

H="$TMP/harness.sh"
{
  echo 'set -euo pipefail'
  echo 'have() { command -v "$1" >/dev/null 2>&1; }'
  echo 'soft_err() { echo "SOFT_ERR: $*"; }'
  echo 'dry() { :; }'; echo 'DRY_RUN=0'
  awk '/^run_with_timeout\(\) \{/,/^\}/' "$BOOTSTRAP"
  awk '/^GIT_ENV_ALLOWLIST=/,/SSH_AUTH_SOCK"$/' "$BOOTSTRAP"
  awk '/^hgit_argv\(\) \{/,/^\}/' "$BOOTSTRAP"
  grep -E '^GIT_CLONE_TIMEOUT_SECS=' "$BOOTSTRAP"
  awk '/^git_clone_safe\(\) \{/,/^\}/' "$BOOTSTRAP"
  # let the local fixture through (the real helper only allows https)
  echo 'eval "$(declare -f hgit_argv | sed "1s/hgit_argv/real_hgit_argv/")"'
  echo 'hgit_argv() { real_hgit_argv file; }'
  echo '"$@"'
} > "$H"
run() { bash "$H" "$@"; }

# 1. pin matches -> installed at exactly the pin
OUT="$(run git_clone_safe "$O" "$TMP/a" "fixture" "$PIN" 2>&1)"
[ "$(git -C "$TMP/a" rev-parse HEAD)" = "$PIN" ] || fail "1: not at the pin ($OUT)"
echo "$OUT" | grep -q SOFT_ERR && fail "1: unexpected error ($OUT)"

# 2. upstream branch moves on: the pin still installs the OLD content
git -C "$O" -c user.name=t -c user.email=t@t.invalid commit -q --allow-empty -m two
NEW="$(git -C "$O" rev-parse HEAD)"
run git_clone_safe "$O" "$TMP/b" "fixture" "$PIN" >/dev/null 2>&1
[ "$(git -C "$TMP/b" rev-parse HEAD)" = "$PIN" ] || fail "2: drifted to the moving branch"
[ "$PIN" != "$NEW" ] || fail "2: control broken"

# 3. NEGATIVE CONTROL: pinned commit gone from upstream -> fails loudly, nothing installed
git -C "$O" reset -q --hard HEAD
git -C "$O" checkout -q --orphan other
git -C "$O" -c user.name=t -c user.email=t@t.invalid commit -q --allow-empty -m evil
git -C "$O" branch -q -D main
git -C "$O" branch -q -m main
git -C "$O" reflog expire --expire=now --all; git -C "$O" gc -q --prune=now
OUT="$(run git_clone_safe "$O" "$TMP/c" "fixture" "$PIN" 2>&1)"
echo "$OUT" | grep -q 'SOFT_ERR.*NOT installed' || fail "3: no loud failure ($OUT)"
[ ! -e "$TMP/c" ] || fail "3: unmatched content was left on disk"

# 4. malformed pin refused
OUT="$(run git_clone_safe "$O" "$TMP/d" "fixture" "main" 2>&1)"
echo "$OUT" | grep -q 'SOFT_ERR' || fail "4: branch name accepted as a pin"
[ ! -e "$TMP/d" ] || fail "4: cloned with a bad pin"

# 4b. no git yet: the installer already said so once, so a clone waits quietly (tickets#9284)
OUT="$(GIT_WAITS=1 bash "$H" git_clone_safe "$O" "$TMP/e" "fixture" 2>&1)"
[ -z "$OUT" ] || fail "4b: a piece that waits for git was reported as failed ($OUT)"
[ ! -e "$TMP/e" ] || fail "4b: cloned while waiting for git"

# 5. every git_clone_safe call outside mycelium-hq/* carries a 40-hex pin
BAD="$(awk '/git_clone_safe "https/{c=$0; getline a; getline b; getline d; if (c !~ /mycelium-hq\// && (c a b d) !~ /"[0-9a-f]{40}"/) print c}' "$BOOTSTRAP")"
[ -z "$BAD" ] || fail "5: unpinned third-party clone: $BAD"
echo "PASS: pinned clones"
