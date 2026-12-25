#!/usr/bin/env bash
# A Mac without Homebrew still gets Obsidian, with no password and no trip to
# Terminal (tickets#9284). Runs the real Obsidian block taken from bootstrap.sh
# with curl, hdiutil, codesign and ditto stubbed. No network, writes only its tmpdir.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=tests/integration/lib/sandbox_home.sh
. "$HERE/lib/sandbox_home.sh"
SRC="${BOOTSTRAP_UNDER_TEST:-$HERE/../../bootstrap.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin"
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }

# The function and the Mac half of the block, as shipped; only /Applications moves into TMP.
{
  awk '/^install_obsidian_direct\(\) \{/,/^\}/' "$SRC"
  awk '/^if is_mac; then$/{f=1; buf=""} f{buf=buf $0 "\n"} f&&/^else$/{if (buf ~ /OBSIDIAN_APP=/) {printf "%s", buf; print ":"; print "fi"; exit} f=0}' "$SRC"
} | sed -e "s|\"/Applications|\"$TMP/Applications|g" > "$TMP/block.sh"
grep -q 'hdiutil attach' "$TMP/block.sh" && grep -q 'OBSIDIAN_APP=' "$TMP/block.sh" \
  || { echo "FAIL: could not take the Obsidian block out of $SRC"; exit 1; }

cat > "$TMP/bin/curl" <<'STUB'
#!/usr/bin/env bash
echo "$*" >> "$CALLS"
out=""; while [ $# -gt 0 ]; do [ "$1" = "-o" ] && out="$2"; shift; done
if [ -n "$out" ]; then echo dmg > "$out"
else printf '{\n    "minimumVersion": "1.1.9",\n    "latestVersion": "9.8.7",\n    "beta": {\n        "latestVersion": "9.9.0"\n    }\n}'; fi
STUB
cat > "$TMP/bin/hdiutil" <<'STUB'
#!/usr/bin/env bash
[ "$1" = attach ] || exit 0
while [ $# -gt 1 ]; do [ "$1" = "-mountpoint" ] && mkdir -p "$2/Obsidian.app/Contents"; shift; done
STUB
cat > "$TMP/bin/codesign" <<'STUB'
#!/bin/sh
case "$*" in *'-R=anchor apple generic and identifier "md.obsidian" and certificate leaf[subject.OU] = "6JSW4SJWN9"'*) [ -z "${BAD_SIGNATURE:-}" ];; *) exit 0;; esac
STUB
printf '#!/bin/sh\nexit 1\n' > "$TMP/bin/brew"
printf '#!/bin/sh\ncp -R "$1" "$2"\n' > "$TMP/bin/ditto"
chmod +x "$TMP/bin/"*

run() { # run PROFILE [VAR=value]
  : > "$TMP/calls"
  run_sandboxed "$TMP/home" env PATH="$TMP/bin:/usr/bin:/bin" CALLS="$TMP/calls" "CORPORATE_PROFILE=$1" "${2:-X=}" bash -c '
    set -euo pipefail
    is_mac() { true; }; have() { [ -n "${HAS_BREW:-}" ]; }
    t() { printf "%s" "$1"; }
    hdr() { echo "$*"; }; log() { echo "$*"; }; ok() { echo "ok: $*"; }; warn() { echo "warn: $*"; }; dry() { echo "$*"; }
    err() { echo "err: $*"; }; note_gap() { echo "gap: $1"; }
    DRY_RUN="${DRY:-0}"
    source "$1"
    echo THE-INSTALL-CONTINUED' _ "$TMP/block.sh" > "$TMP/out" 2>&1
}
fresh() { rm -rf "${TMP:?}/Applications" "${TMP:?}/home"; mkdir -p "$TMP/home"; }

echo "an admin user:"
fresh; mkdir -p "$TMP/Applications"; run 0
check '[ -d "$TMP/Applications/Obsidian.app/Contents" ]' "Obsidian is in Applications"
check 'grep -q "/v9.8.7/Obsidian-9.8.7.dmg" "$TMP/calls"' "it is the released version, not the beta"
check '! grep -q "err:" "$TMP/out" && grep -q THE-INSTALL-CONTINUED "$TMP/out"' "nothing failed and the install goes on"

echo "a user who can't write to Applications:"
fresh; run 0
check '[ -d "$TMP/home/Applications/Obsidian.app/Contents" ]' "Obsidian is in their own Applications folder"
run 0
check '[ ! -s "$TMP/calls" ] && grep -q "ok: Obsidian installed" "$TMP/out"' "a second run finds it and downloads nothing"

echo "a download not signed by Obsidian:"
fresh; mkdir -p "$TMP/Applications"; run 0 BAD_SIGNATURE=1
check '[ -z "$(ls -A "$TMP/Applications")" ]' "nothing is installed"
check 'grep -q "err: Obsidian install failed" "$TMP/out" && grep -q THE-INSTALL-CONTINUED "$TMP/out"' "it says so and the install goes on"

echo "Homebrew is there but its Obsidian install fails:"
fresh; mkdir -p "$TMP/Applications"; run 0 HAS_BREW=1
check '[ -d "$TMP/Applications/Obsidian.app/Contents" ]' "the direct download takes over"
fresh; mkdir -p "$TMP/Applications"; run 1 HAS_BREW=1
check '[ ! -s "$TMP/calls" ] && grep -q "err: Obsidian install failed" "$TMP/out"' "except in the corporate profile"

echo "a preview, and the corporate profile:"
fresh; run 0 DRY=1
check '[ ! -s "$TMP/calls" ]' "a preview downloads nothing"
run 1 DRY=1
check '! grep -q "gap: " "$TMP/out"' "a corporate preview records nothing"
run 1
check '[ ! -s "$TMP/calls" ] && grep -q "gap: Obsidian" "$TMP/out"' "the corporate profile leaves Obsidian to the person, as documented"

[ "$fails" -eq 0 ] && { echo "PASS: test_bootstrap_obsidian_direct"; exit 0; }
echo "$fails check(s) failed"; exit 1
