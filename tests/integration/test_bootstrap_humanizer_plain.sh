#!/usr/bin/env bash
# Test that bootstrap.sh leaves a fresh humanizer install as ONE plain skill.
#
# Bug class: a switch that hides the copy you want also hides the only copy.
# The humanizer repo ships a .claude-plugin manifest, so Claude Code loaded the
# clone as a "skills-dir" plugin and listed its skill twice (humanizer and
# humanizer:humanizer). Switching that plugin off to hide the second copy hid
# the first with it, and /humanizer reached only its command stub, which asked
# for the skill and got the stub back, round and round (tickets#8789). A fresh
# install now drops the manifest right after the clone: one plain skill, and no
# plugin switch to get wrong. scripts/sync-skills.py does the same for installs
# that already have the folder (scripts/test_sync_skills_hide_prefixed.py).
#
# Runs the REAL block, extracted from bootstrap.sh by its markers, against a
# local fixture repo standing in for mycelium-hq/humanizer (no network).
# Self-contained. Exit 0 = pass, 1 = fail.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BOOTSTRAP="$REPO_ROOT/bootstrap.sh"
# HOME alone does not sandbox ~ on Windows -- see lib/sandbox_home.sh.
# shellcheck source=tests/integration/lib/sandbox_home.sh
. "$REPO_ROOT/tests/integration/lib/sandbox_home.sh"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

FAILS=0
check() { # check <description> <command...>
  local msg="$1"; shift
  if "$@"; then echo "  ok    $msg"; else echo "  FAIL  $msg"; FAILS=$((FAILS + 1)); fi
}

echo "A. the block ships in bootstrap.sh and is extractable"
BLOCK="$TMP/block.sh"
awk '/^# ai-brain:humanizer:start$/{on=1} on{print} /^# ai-brain:humanizer:end$/{exit}' "$BOOTSTRAP" > "$BLOCK"
check "start and end markers present" grep -q '^# ai-brain:humanizer:end$' "$BLOCK"
check "block installs into ~/.claude/skills/humanizer" grep -q 'HOME/.claude/skills/humanizer' "$BLOCK"
if ! grep -q '^# ai-brain:humanizer:end$' "$BLOCK"; then
  echo "ERROR: cannot extract the block; the rest of this test would be vacuous." >&2
  exit 1
fi

# new_remote <dir> <yes|no>: a repo shaped like mycelium-hq/humanizer: a plugin
# manifest, hooks, a helper script, and (when "yes") the root SKILL.md.
new_remote() {
  local d="$1"
  mkdir -p "$d/.claude-plugin" "$d/hooks"
  printf '{}\n' > "$d/.claude-plugin/plugin.json"
  printf '{}\n' > "$d/.claude-plugin/marketplace.json"
  printf '{}\n' > "$d/hooks/hooks.json"
  printf 'print("x")\n' > "$d/voice-indexer.py"
  if [[ "$2" == yes ]]; then printf -- '---\nname: humanizer\n---\n' > "$d/SKILL.md"; fi
  git -C "$d" init --quiet
  git -C "$d" config user.email t@example.com
  git -C "$d" config user.name T
  git -C "$d" add -A && git -C "$d" commit --quiet -m init
}

# run_block <remote repo> <home dir>: the block, with the clone pointed at the fixture.
run_block() {
  (
    set -euo pipefail
    REMOTE="$1"
    sandbox_home "$2"   # HOME + USERPROFILE, so the block writes only under the fixture
    # Read by the sourced block, not by this file (shellcheck cannot see that).
    # shellcheck disable=SC2034
    DRY_RUN=0
    # shellcheck disable=SC2329
    hdr() { :; }
    # shellcheck disable=SC2329
    ok() { echo "OK: $*"; }
    # The real git_clone_safe clones the URL it is given; the fixture stands in.
    # shellcheck disable=SC2329
    git_clone_safe() { git clone --quiet --no-recurse-submodules "$REMOTE" "$2"; }
    # shellcheck source=/dev/null
    source "$BLOCK"
  )
}

echo "B. a fresh install is one plain skill"
R="$TMP/b/remote"; H="$TMP/b/home"; mkdir -p "$H"; new_remote "$R" yes
out="$(run_block "$R" "$H")"
D="$H/.claude/skills/humanizer"
check "the skill file is installed" [ -f "$D/SKILL.md" ]
check "its other files are installed" [ -f "$D/voice-indexer.py" ]
check "the plugin manifest is gone" [ ! -e "$D/.claude-plugin" ]
check "reported as installed" grep -q "OK: humanizer skill installed" <<<"$out"

echo "C. nothing plain to load: the manifest stays"
R="$TMP/c/remote"; H="$TMP/c/home"; mkdir -p "$H"; new_remote "$R" no
run_block "$R" "$H" >/dev/null
check "no root SKILL.md: manifest kept" [ -f "$H/.claude/skills/humanizer/.claude-plugin/plugin.json" ]

if [[ $FAILS -gt 0 ]]; then
  echo "FAILED: $FAILS check(s)"
  exit 1
fi
echo "PASS: bootstrap leaves a fresh humanizer install as one plain skill"
