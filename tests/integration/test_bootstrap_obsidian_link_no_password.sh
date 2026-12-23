#!/usr/bin/env bash
# The install never stops to ask for a Mac password over the optional Obsidian
# command-line link (tickets#8939). A person running bootstrap.sh by hand was
# asked here, before the hooks were installed. Runs the real block taken from
# bootstrap.sh, with sudo and uname stubbed. No network, writes only its tmpdir.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="${BOOTSTRAP_UNDER_TEST:-$HERE/../../bootstrap.sh}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin" "$TMP/app"; : > "$TMP/app/obsidian-cli"
fails=0
check() { if eval "$1"; then echo "  ok   $2"; else echo "  FAIL $2"; sed 's/^/       /' "$TMP/out"; fails=$((fails+1)); fi; }

# have_sudo and the whole link block, as shipped; only the two real paths are moved into TMP.
{
  grep '^have_sudo()' "$SRC"
  awk '/^if is_mac && \[\[ "\$CORPORATE_PROFILE" == "1" \]\]; then$/{f=1} f{print} f&&/^fi$/{exit}' "$SRC"
} | sed -e "s|/Applications/Obsidian.app/Contents/MacOS/obsidian-cli|$TMP/app/obsidian-cli|" \
        -e "s|/usr/local/bin/obsidian|$TMP/link/obsidian|" > "$TMP/block.sh"
grep -q 'ln -sf' "$TMP/block.sh" || { echo "FAIL: could not take the link block out of $SRC"; exit 1; }

# A Mac where sudo needs a password: `sudo -n` refuses, a plain `sudo` would ask.
cat > "$TMP/bin/sudo" <<'STUB'
#!/bin/sh
if [ -n "${SUDO_FREE:-}" ]; then
  [ "$1" = "-n" ] && shift
  exec "$@"
fi
[ "$1" = "-n" ] && exit 1
echo asked >> "$ASKED"
exit 1
STUB
chmod +x "$TMP/bin/sudo"

run() {
  rm -rf "$TMP/link" "$TMP/asked"; mkdir -p "$TMP/link"
  PATH="$TMP/bin:$PATH" ASKED="$TMP/asked" SUDO_FREE="${1:-}" bash -c '
    set -euo pipefail
    is_mac() { true; }
    t() { printf "%s" "$1"; }
    hdr() { echo "$*"; }; log() { echo "$*"; }; ok() { echo "ok: $*"; }; warn() { echo "warn: $*"; }; dry() { echo "$*"; }
    CORPORATE_PROFILE=0; DRY_RUN=0
    source "$1"
    echo THE-INSTALL-CONTINUED' _ "$TMP/block.sh" > "$TMP/out" 2>&1
}

echo "a Mac that needs a password for sudo:"
run ""
check '[ ! -e "$TMP/asked" ]' "it does not ask for the password"
check 'grep -q THE-INSTALL-CONTINUED "$TMP/out"' "the install goes on"
check 'grep -q "sudo ln -sf" "$TMP/out"' "it says how to add the link later"

echo "a Mac where sudo needs none:"
run yes
check '[ -L "$TMP/link/obsidian" ]' "the link is made"
check 'grep -q THE-INSTALL-CONTINUED "$TMP/out"' "the install goes on"

[ "$fails" -eq 0 ] && { echo "PASS: test_bootstrap_obsidian_link_no_password"; exit 0; }
echo "$fails check(s) failed"; exit 1
