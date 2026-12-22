#!/usr/bin/env bash
# The installer's last check looks at the person's notes folder, never at the
# folder the terminal happens to be in (tickets#8975). A new Mac has no notes
# folder yet, and was told "Something is broken" right before "Install complete".
# Runs the real block taken from bootstrap.sh, with the real finder and
# diagnose.sh, in a temporary home. No network, writes only its tmpdir.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="$(cd "$HERE/../.." && pwd)"
SRC="${BOOTSTRAP_UNDER_TEST:-$REPO/bootstrap.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }

awk '/^DIAGNOSE_SCRIPT="\$SKILL_DIR/{f=1} /^# State breadcrumb/{exit} f{print}' "$SRC" > "$TMP/block.sh"
grep -q 'bash "\$DIAGNOSE_SCRIPT"' "$TMP/block.sh" || { echo "FAIL: could not take the check out of $SRC"; exit 1; }

run() {  # run <home> <en|es> [VAR=value ...], from the home folder, as a person does
  local home="$1" lang="$2"; shift 2
  ( cd "$home" && env -u VAULT_ROOT -u VAULT_PATH -u CLAUDE_PROJECT_DIR HOME="$home" LANG2="$lang" SKILL_DIR="$REPO" "$@" bash -c '
    set -euo pipefail
    t() { if [ "$LANG2" = es ]; then printf "%s" "$2"; else printf "%s" "$1"; fi; }
    hdr() { echo "$*"; }; log() { echo "$*"; }; ok() { echo "ok: $*"; }; warn() { echo "warn: $*"; }
    PY=python3; DRY_RUN=0
    source "$1"
    echo THE-INSTALL-CONTINUED' _ "$TMP/block.sh" ) > "$TMP/out" 2>&1
}

new="$TMP/new"; mkdir -p "$new/.claude/skills"
for lang in en es; do
  echo "a new computer, before the setup interview ($lang):"
  run "$new" "$lang"
  check '! grep -qE "broken|FAIL|reported issues|reportó problemas" "$TMP/out"' "nothing is called broken"
  check 'grep -qE "(setup interview|entrevista).*/diagnose" "$TMP/out"' "it says when the check can run"
  check 'grep -q THE-INSTALL-CONTINUED "$TMP/out"' "the install goes on"
done

echo "installing again, with a notes folder set up:"
old="$TMP/old"; brain="$old/Documents/José's Brain"; mkdir -p "$old/.claude/skills" "$brain/⚙️ Meta/scripts" "$brain/⚙️ Meta/rules" "$brain/.obsidian"
printf '# Notes\n\n## Vault Map\n' > "$brain/CLAUDE.md"; printf '%s\n' "$brain" > "$old/.claude/.ai-brain-starter-vault"
run "$old" en
check 'grep -q "^Vault: .*Brain$" "$TMP/out"' "it checks the notes folder, not the home folder"
check 'grep -q "Meta folder present" "$TMP/out" && grep -q "CLAUDE.md" "$TMP/out"' "and shows the whole check, from its first line"

echo "a notes folder that lost its Meta folder:"
rm -rf "$brain/⚙️ Meta"
run "$old" en VAULT_PATH="$brain"
check 'grep -q "Meta folder missing" "$TMP/out" && grep -q "Something is broken" "$TMP/out"' "a real problem is still reported"
check 'grep -q THE-INSTALL-CONTINUED "$TMP/out"' "and the install goes on"

[ "$fails" -eq 0 ] && { echo "PASS: test_bootstrap_final_check_notes_folder"; exit 0; }
echo "$fails check(s) failed"; exit 1
