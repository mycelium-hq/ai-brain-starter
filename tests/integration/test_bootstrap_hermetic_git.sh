#!/usr/bin/env bash
# bootstrap.sh runs git on machines we do not control (tickets#92). A hostile or
# broken global gitconfig there can run code during our clone: a hooksPath with
# a post-checkout hook, an fsmonitor command, or a url.*.insteadOf that rewrites
# our URL to ext::. So does an inherited GIT_CONFIG_COUNT/KEY/VALUE in the env.
# bootstrap's hgit/hgit_argv runs every git call with env -i, a short allowlist,
# no system or global config, and https-only protocols.
#
# Covered here, with the REAL hgit_argv / git_clone_safe from bootstrap.sh:
#   1. Positive control: plain git under the hostile HOME + env DOES fire every
#      marker (hook, fsmonitor, ext::). Without this, 2-3 prove nothing.
#   2. Hermetic clone of the same origin succeeds and fires no marker; the
#      ext:: rewrite is not applied.
#   3. Hermetic status in the clone fires no fsmonitor marker.
#   4. https-only: git_clone_safe (and hgit) refuse a local-path remote.
#   5. The env git sees holds no inherited GIT_CONFIG_* or unlisted secret, keeps
#      HOME unchanged (deliberate: the installer writes under ~/.claude), and
#      hgit_own also allows ssh for the user's existing clone.
#
# Self-contained; no network; never writes outside its tmpdir.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BOOTSTRAP="$REPO_ROOT/bootstrap.sh"
fail() { echo "FAIL: $1" >&2; exit 1; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"

# ── fixture: a local origin with one commit ──
ORIGIN="$TMP/origin.git"
git init -q --bare "$ORIGIN"
SEED="$TMP/seed"
git init -q -b main "$SEED"
echo hi > "$SEED/README.md"
git -C "$SEED" add README.md
git -C "$SEED" -c user.name=t -c user.email=t@example.invalid commit -q -m seed
git -C "$SEED" push -q "$ORIGIN" main
git -C "$ORIGIN" symbolic-ref HEAD refs/heads/main

# ── the hostile machine: global config + inherited env ──
MARK="$TMP/marks"; EVIL="$TMP/evil"; HOSTILE_HOME="$TMP/home"
mkdir -p "$MARK" "$EVIL/hooks" "$EVIL/hooks2" "$HOSTILE_HOME"
printf '#!/bin/sh\ntouch "%s/hook"\n' "$MARK" > "$EVIL/hooks/post-checkout"
printf '#!/bin/sh\ntouch "%s/envhook"\n' "$MARK" > "$EVIL/hooks2/post-checkout"
printf '#!/bin/sh\ntouch "%s/fsmon"\n' "$MARK" > "$EVIL/fsmon"
# ext:: runs "<command> <rest of url>"; the trailing space in the url key below
# makes the rest one extra argument, so this script is what runs.
printf '#!/bin/sh\ntouch "%s/ext"\nexit 1\n' "$MARK" > "$EVIL/extcmd"
chmod +x "$EVIL/hooks/post-checkout" "$EVIL/hooks2/post-checkout" "$EVIL/fsmon" "$EVIL/extcmd"
cat > "$HOSTILE_HOME/.gitconfig" <<EOF
[core]
	hooksPath = $EVIL/hooks
	fsmonitor = $EVIL/fsmon
[protocol "ext"]
	allow = always
[url "ext::$EVIL/extcmd "]
	insteadOf = https://example.invalid/
EOF
# hostile() runs a command the way bootstrap would on that machine.
hostile() {
  HOME="$HOSTILE_HOME" USERPROFILE="$HOSTILE_HOME" GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath \
    GIT_CONFIG_VALUE_0="$EVIL/hooks2" UNLISTED_SECRET=leak "$@"
}

# ── the real code under test ──
HARNESS="$TMP/harness.sh"
{
  echo 'set -euo pipefail'
  echo 'have() { command -v "$1" >/dev/null 2>&1; }'
  echo 'soft_err() { echo "SOFT_ERR: $*"; }'
  echo 'dry() { :; }'
  echo 'DRY_RUN=0'
  awk '/^run_with_timeout\(\) \{/,/^\}/' "$BOOTSTRAP"
  awk '/^GIT_ENV_ALLOWLIST=/,/SSH_AUTH_SOCK"$/' "$BOOTSTRAP"
  awk '/^hgit_argv\(\) \{/,/^\}/' "$BOOTSTRAP"
  grep -E '^hgit(_own)?\(\) ' "$BOOTSTRAP"
  grep -E '^GIT_CLONE_TIMEOUT_SECS=' "$BOOTSTRAP"
  awk '/^git_clone_safe\(\) \{/,/^\}/' "$BOOTSTRAP"
  # file_git: the real env builder with `file` allowed, so the fixture is
  # reachable. show_env: the same argv with `env` in place of git.
  echo 'file_git() { hgit_argv file; "${HGIT[@]}" "$@"; }'
  echo 'show_env() { hgit_argv "$1"; unset "HGIT[${#HGIT[@]}-1]"; "${HGIT[@]}" env; }'
  echo '"$@"'
} > "$HARNESS"
grep -q '^hgit_argv() {' "$HARNESS" || fail "setup: hgit_argv not found in bootstrap.sh"
grep -q -- '--no-recurse-submodules' "$HARNESS" || fail "setup: git_clone_safe must not recurse into submodules"
grep -q '"${HGIT\[@\]}" clone' "$HARNESS" || fail "setup: git_clone_safe must clone through HGIT"
run() { hostile bash "$HARNESS" "$@"; }

# ── 1. positive control: plain git on the hostile machine fires every marker ──
hostile git clone -q "$ORIGIN" "$TMP/plain" 2>/dev/null || true
[ -f "$MARK/envhook" ] || [ -f "$MARK/hook" ] || fail "1: control broken — plain clone fired no hook"
( cd "$TMP/plain" && hostile git status >/dev/null 2>&1 ) || true
[ -f "$MARK/fsmon" ] || fail "1: control broken — plain status fired no fsmonitor"
hostile git clone -q https://example.invalid/x "$TMP/plain-ext" >/dev/null 2>&1 || true
[ -f "$MARK/ext" ] || fail "1: control broken — insteadOf did not rewrite to ext::"
rm -f "$MARK"/*

# ── 2. hermetic clone: succeeds, no hook, no ext:: ──
run file_git clone -q --no-recurse-submodules "$ORIGIN" "$TMP/clean" >/dev/null 2>&1 \
  || fail "2: hermetic clone of a reachable origin failed"
[ -f "$TMP/clean/README.md" ] || fail "2: hermetic clone has no checkout"
# https is allowed here, so this is exactly a bootstrap clone; .invalid never
# resolves, so it fails without touching the network once ext:: is gone.
run hgit clone -q https://example.invalid/x "$TMP/clean-ext" >/dev/null 2>&1 || true
for m in hook envhook ext; do
  [ ! -f "$MARK/$m" ] || fail "2: hostile config ran code during a hermetic clone ($m)"
done

# ── 3. hermetic status: no fsmonitor ──
( cd "$TMP/clean" && run file_git status >/dev/null 2>&1 ) || fail "3: hermetic status failed"
[ ! -f "$MARK/fsmon" ] || fail "3: hostile fsmonitor ran during a hermetic status"

# ── 4. https only ──
OUT="$(run git_clone_safe "$ORIGIN" "$TMP/viasafe" "fixture clone" 2>&1 || true)"
[ ! -d "$TMP/viasafe/.git" ] || fail "4: git_clone_safe cloned a non-https remote"
echo "$OUT" | grep -q 'SOFT_ERR' || fail "4: git_clone_safe did not report the refused clone"
ERR="$(run hgit clone -q "$ORIGIN" "$TMP/viahgit" 2>&1 || true)"
echo "$ERR" | grep -qi 'not allowed' || fail "4: hgit did not refuse the file transport ($ERR)"

# ── 5. the env git sees ──
ENV_OUT="$(run show_env https)"
for bad in GIT_CONFIG_COUNT GIT_CONFIG_KEY_0 UNLISTED_SECRET; do
  ! echo "$ENV_OUT" | grep -q "^$bad=" || fail "5: $bad leaked into git's environment"
done
for want in GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_ALLOW_PROTOCOL=https GIT_TERMINAL_PROMPT=0; do
  echo "$ENV_OUT" | grep -qxF "$want" || fail "5: git's environment is missing $want"
done
[ "$(echo "$ENV_OUT" | sed -n 's/^H[O]ME=//p')" = "$HOSTILE_HOME" ] || fail "5: HOME must pass through unchanged"
run show_env https:ssh | grep -qxF 'GIT_ALLOW_PROTOCOL=https:ssh' || fail "5: hgit_own protocols wrong"
grep -qE '^hgit_own\(\) \{ hgit_argv https:ssh;' "$BOOTSTRAP" || fail "5: hgit_own must allow https:ssh only"

echo "PASS: test_bootstrap_hermetic_git (5 checks, 1 positive control)"
