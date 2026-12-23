#!/usr/bin/env bash
# The health check looks at the person's notes folder, never just at the folder
# the terminal happens to be in (tickets#8975). A new Mac has no notes folder yet,
# and the installer said "Something is broken" right before "Install complete".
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

run() {  # run <home> <en|es> [folder the terminal is in], the home folder by default, as a person does
  local home="$1" lang="$2" from="${3:-$1}"
  ( cd "$from" && env -u VAULT_ROOT -u VAULT_PATH -u CLAUDE_PROJECT_DIR HOME="$home" USERPROFILE="$home" LANG_CODE="$lang" SKILL_DIR="$REPO" bash -c '
    set -euo pipefail
    t() { if [ "$LANG_CODE" = es ]; then printf "%s" "$2"; else printf "%s" "$1"; fi; }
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

echo "the terminal is in the starter's own folder:"
run "$new" en "$REPO"
check '! grep -qE "broken|FAIL" "$TMP/out"' "that folder is not taken for their notes"

echo "the terminal is in their own Obsidian notes, or in a code project:"
mkdir -p "$new/Documents/My Notes/.obsidian" "$new/code/site/meta"
for from in "$new/Documents/My Notes" "$new/code/site"; do
  run "$new" en "$from"
  check 'grep -q "Nothing to check yet" "$TMP/out" && ! grep -qE "broken|FAIL" "$TMP/out"' "${from##*/}: nothing is set up there, and nothing is called broken"
  run "$old" en "$from"
  check 'grep -q "^Vault: .*Brain$" "$TMP/out"' "${from##*/}: with notes set up, those are checked"
done

echo "/diagnose, with the terminal in the home folder:"
( cd "$old" && env -u VAULT_ROOT -u VAULT_PATH HOME="$old" USERPROFILE="$old" bash "$REPO/scripts/diagnose.sh" ) > "$TMP/out" 2>&1
check 'grep -q "^Vault: .*Brain$" "$TMP/out"' "it checks the notes folder too"

echo "two notes folders, and nothing says which one:"
two="$TMP/two"; mkdir -p "$two/.claude/skills" "$two/Documents/A/Meta/scripts" "$two/Documents/B/Meta/scripts"
run "$two" en
check 'grep -q "which one" "$TMP/out" && ! grep -qE "broken|FAIL" "$TMP/out"' "it says so, and calls nothing broken"

echo "notes that were set up and are not there any more:"
mv "$brain/⚙️ Meta" "$TMP/gone"
run "$old" en
check 'grep -q "Meta folder missing" "$TMP/out" && grep -q "Something is broken" "$TMP/out"' "a notes folder without its Meta folder is reported"
other="$old/Documents/Other"; mkdir -p "$other/⚙️ Meta/scripts"
run "$old" en
check 'grep -q "^Vault: .*Brain$" "$TMP/out" && grep -q "Meta folder missing" "$TMP/out"' "also when there is another notes folder"
rm -rf "$brain"
run "$old" en
check 'grep -q "The notes folder you set up is not there: .*Brain" "$TMP/out" && grep -q "^Vault: .*Other$" "$TMP/out"' "one that is gone is named before the other one is checked"
rm -rf "$other"
run "$old" en
check 'grep -q "Your notes folder is not there: .*Brain" "$TMP/out" && grep -q "reported issues" "$TMP/out"' "so is one that is gone, by its name"
check 'grep -q THE-INSTALL-CONTINUED "$TMP/out"' "and the install goes on"

echo "notes from before the starter kept a record, without their Meta folder:"
mkdir -p "$new/Notes"; printf '# Notas\n\n## Mapa del vault\n' > "$new/Notes/CLAUDE.md"
run "$new" en "$new/Notes"
check 'grep -q "Meta folder missing" "$TMP/out"' "the folder the terminal is in is checked"

[ "$fails" -eq 0 ] && { echo "PASS: test_bootstrap_final_check_notes_folder"; exit 0; }
echo "$fails check(s) failed"; exit 1
