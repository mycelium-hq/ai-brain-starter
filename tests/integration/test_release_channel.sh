#!/usr/bin/env bash
# tickets#6581: a copy installed on the `stable` release branch is told about
# new RELEASES only, never about commits that merged to main since; a copy that
# tracks main keeps following main (the negative control, and every install
# made before v1.6.0). Covers scripts/update-check.sh and the auto-updater's
# channel choice (_channel in scripts/ai-brain-auto-update.py).
#
# Run: bash tests/integration/test_release_channel.sh  (0 = pass, 1 = fail)
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CHECK="$REPO_ROOT/scripts/update-check.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
fail() { echo "FAIL: $*" >&2; exit 1; }

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL="$TMP/gitconfig"
git config --global user.email ci@example.invalid
git config --global user.name CI
git config --global init.defaultBranch main

ORIGIN="$TMP/origin.git"; SEED="$TMP/seed"
git init -q --bare -b main "$ORIGIN"
git init -q -b main "$SEED"
mkdir -p "$SEED/docs"; printf '# What is new\n' > "$SEED/docs/CHANGELOG.md"
git -C "$SEED" add -A && git -C "$SEED" commit -qm release
git -C "$SEED" remote add origin "$ORIGIN"
git -C "$SEED" push -q origin main main:stable

status_of() { # status_of HOME_DIR -> the STATUS line of update-check.sh
  HOME="$1" USERPROFILE="$1" bash "$CHECK" --force 2>/dev/null | sed -n 's/^STATUS: //p' | head -1
}
channel_of() { # channel_of CLONE -> what the auto-updater would follow
  python3 - "$REPO_ROOT/scripts" "$1" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("au", Path(sys.argv[1]) / "ai-brain-auto-update.py")
au = importlib.util.module_from_spec(spec); spec.loader.exec_module(au)
print(au._channel(Path(sys.argv[2])))
PY
}

S_HOME="$TMP/stable-home"; M_HOME="$TMP/main-home"
git clone -q --branch stable "$ORIGIN" "$S_HOME/.claude/skills/ai-brain-starter"
git clone -q "$ORIGIN" "$M_HOME/.claude/skills/ai-brain-starter"

[ "$(channel_of "$S_HOME/.claude/skills/ai-brain-starter")" = stable ] || fail "1: the updater does not follow stable on a stable clone"
[ "$(channel_of "$M_HOME/.claude/skills/ai-brain-starter")" = main ] || fail "1: the updater left main on a main clone"

# An unreleased change lands on main only.
printf 'unreleased\n' >> "$SEED/docs/CHANGELOG.md"
git -C "$SEED" commit -qam unreleased && git -C "$SEED" push -q origin main

[ "$(status_of "$S_HOME")" = UP_TO_DATE ] || fail "2: a stable copy was offered an unreleased main commit ($(status_of "$S_HOME"))"
[ "$(status_of "$M_HOME")" = BEHIND ] || fail "2 (negative control): a main copy did not see main move"

# A release moves stable.
git -C "$SEED" push -q origin main:stable
[ "$(status_of "$S_HOME")" = BEHIND ] || fail "3: a stable copy did not see the new release"

echo "PASS: test_release_channel (3 checks, 1 negative control)"
