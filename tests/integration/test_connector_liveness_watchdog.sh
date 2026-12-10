#!/usr/bin/env bash
# Test: check-connector-liveness.py — the connector liveness watchdog (MYC-367).
#
# Bug class: SILENT-EMPTY-CONNECTOR (the "0-vs-0" gap). A connector (Granola,
# WhatsApp, iMessage, Slack, Gmail) silently returns 0 items after a vendor
# changes a surface. The launchd exit-status watchdog catches NON-zero exits but
# not "returns 0 when it should return >0." Origin: granola_export returned 0
# transcripts for ~3 weeks after Granola changed its local storage; exit code
# stayed 0 and nobody noticed.
#
# This is the NEGATIVE-CONTROL test the ticket's Done criterion requires: point
# connectors at stale/empty sources and confirm the alert fires within one
# expected-cadence window — AND confirm a connector that is merely IDLE (silent,
# but within its own demonstrated rhythm) does NOT raise a false alarm. That
# second half is the whole point: distinguish "0 because nothing happened" from
# "0 because the source broke."
#
# Signal source: connectors already persist their runs. WhatsApp/iMessage/Slack/
# Gmail write External Inputs/<Source>/<scope>/<YYYY-MM-DD>.md with a *count*
# frontmatter key; Granola writes Meeting Notes/<YYYY-MM-DD> - <title> -
# Transcript.md. The watchdog reads that history — no live credential-gated
# probe (which would soft-pass forever).
#
# Determinism: the script takes --now <YYYY-MM-DD> (the time seam) and --config
# (per-source cadence floors) so this test is hermetic and not coupled to the
# wall clock or the production default cadences.
#
# Assertions:
#   1. Empty vault (no connectors) -> SKIP_NO_CONNECTORS, exit 0.
#   2. Only-healthy vault -> OK_ALL_FRESH, exit 0.
#   3. A regular connector gone silent past one window -> CONNECTOR_GAP, exit 1.
#   4. A within-window connector is NOT flagged (no false positive).
#   5. A sparse-but-on-rhythm connector is NOT flagged (idle != broke).
#   6. Granola gone silent past its window IS flagged (the origin incident).
#   7. A connector still RUNNING but returning count:0 after a regular history
#      IS flagged (the literal 0-vs-0 gap).
#
# Self-contained: tmpdir fake vault, no network, no MCP. Exit 0 = pass.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCRIPT="$REPO_ROOT/scripts/check-connector-liveness.py"
if [ ! -f "$SCRIPT" ]; then
  echo "FAIL: watchdog script not found at $SCRIPT" >&2
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

NOW="2026-06-13"
CONFIG="$TMP/cadence.json"
cat > "$CONFIG" <<'JSON'
{ "cadence_days": {
    "slack": 2, "whatsapp": 3, "imessage": 3, "gmail": 2, "granola": 3
} }
JSON

# write an External Inputs day-file with a given item count
ext() { # <vault> <Source> <scope> <date> <count>
  local d="$1/External Inputs/$2/$3"
  mkdir -p "$d"
  cat > "$d/$4.md" <<EOF
---
type: external-input
scope: $3
date: $4
count: $5
ingested_at: ${4}T09:00:00-05:00
---
body
EOF
}

# write a Granola transcript file for a date
granola() { # <vault> <date> <title>
  local d="$1/📝 Meeting Notes"
  mkdir -p "$d"
  echo "transcript" > "$d/$2 - $3 - Transcript.md"
}

run() { # <vault> -> porcelain stdout; also captures exit code in RC
  set +e
  OUT="$(python3 "$SCRIPT" --porcelain --now "$NOW" --config "$CONFIG" "$1" 2>/dev/null)"
  RC=$?
  set -e
}

# --- Assertion 1: empty vault -> SKIP --------------------------------------
V1="$TMP/v1"; mkdir -p "$V1"
run "$V1"
if [ "$RC" != 0 ] || [ "${OUT%%$'\n'*}" != "SKIP_NO_CONNECTORS" ]; then
  echo "FAIL(1): empty vault should SKIP_NO_CONNECTORS exit 0; got rc=$RC out=[$OUT]" >&2
  exit 1
fi
echo "PASS(1): empty vault -> SKIP_NO_CONNECTORS"

# --- Assertion 2: only-healthy vault -> OK ---------------------------------
V2="$TMP/v2"; mkdir -p "$V2"
# WhatsApp founders: data every day up to the day before NOW -> silence 1 day
for day in 07 08 09 10 11 12; do ext "$V2" WhatsApp founders "2026-06-$day" 5; done
run "$V2"
if [ "$RC" != 0 ] || [ "${OUT%%$'\n'*}" != "OK_ALL_FRESH" ]; then
  echo "FAIL(2): healthy vault should be OK_ALL_FRESH exit 0; got rc=$RC out=[$OUT]" >&2
  exit 1
fi
echo "PASS(2): only-healthy vault -> OK_ALL_FRESH"

# --- Build the full mixed fixture for assertions 3-7 -----------------------
V="$TMP/v"; mkdir -p "$V"

# (3) Slack #eng: regular daily, last data 06-09, now 06-13 -> silent 4 > 2 (BROKE)
for day in 01 02 03 04 05 06 07 08 09; do ext "$V" Slack eng "2026-06-$day" 7; done

# (4) iMessage family: regular daily through 06-12 -> silent 1 (HEALTHY, within window)
for day in 06 07 08 09 10 11 12; do ext "$V" iMessage family "2026-06-$day" 3; done

# (5) Gmail newsletters: sparse but on a ~15-day rhythm; last data 05-31 ->
#     silent 13 days, but its own max gap is 15 -> NOT overdue (IDLE, not broke)
ext "$V" Gmail newsletters "2026-05-01" 2
ext "$V" Gmail newsletters "2026-05-16" 2
ext "$V" Gmail newsletters "2026-05-31" 2

# (6) Granola: regular every ~2 days, last 06-08, now 06-13 -> silent 5 > 3 (BROKE)
granola "$V" "2026-06-02" "Standup"
granola "$V" "2026-06-04" "Design sync"
granola "$V" "2026-06-06" "Roadmap"
granola "$V" "2026-06-08" "1-on-1"

# (7) Slack #marketing: regular data 06-01..06-05, then STILL RUNNING but
#     returning count:0 every day 06-06..06-12 -> last *data* 06-05, silent 8
#     > 2 (the literal 0-vs-0: connector alive, source went empty) (BROKE)
for day in 01 02 03 04 05; do ext "$V" Slack marketing "2026-06-$day" 4; done
for day in 06 07 08 09 10 11 12; do ext "$V" Slack marketing "2026-06-$day" 0; done

run "$V"

# Assertion 3: the broken connectors must flag with non-zero exit
if [ "$RC" = 0 ]; then
  echo "FAIL(3): expected non-zero exit when connectors are broken; out=[$OUT]" >&2
  exit 1
fi
case "$OUT" in
  *CONNECTOR_GAP:slack:eng:*) echo "PASS(3): broken Slack #eng flagged" ;;
  *) echo "FAIL(3): Slack #eng (silent 4d, daily rhythm) not flagged; out=[$OUT]" >&2; exit 1 ;;
esac

# Assertion 4: the within-window connector must NOT be flagged
case "$OUT" in
  *imessage:family*) echo "FAIL(4): healthy within-window iMessage falsely flagged; out=[$OUT]" >&2; exit 1 ;;
  *) echo "PASS(4): healthy iMessage not flagged" ;;
esac

# Assertion 5: the sparse-but-on-rhythm connector must NOT be flagged
case "$OUT" in
  *gmail:newsletters*) echo "FAIL(5): idle sparse Gmail falsely flagged (idle != broke); out=[$OUT]" >&2; exit 1 ;;
  *) echo "PASS(5): sparse-on-rhythm Gmail not flagged (idle distinguished from broke)" ;;
esac

# Assertion 6: Granola (the origin incident) must be flagged
case "$OUT" in
  *CONNECTOR_GAP:granola:*) echo "PASS(6): silent Granola flagged (origin incident covered)" ;;
  *) echo "FAIL(6): Granola (silent 5d, ~2d rhythm) not flagged; out=[$OUT]" >&2; exit 1 ;;
esac

# Assertion 7: the 0-vs-0 case (running but returning 0) must be flagged
case "$OUT" in
  *CONNECTOR_GAP:slack:marketing:*) echo "PASS(7): 0-vs-0 Slack #marketing flagged (returns 0 when it should return >0)" ;;
  *) echo "FAIL(7): Slack #marketing (running but count:0 after regular data) not flagged; out=[$OUT]" >&2; exit 1 ;;
esac

# An explicit lifecycle/owner applies to one stream, never every stream with
# the same source name. The active count:0 stream must still alarm.
cat > "$CONFIG" <<'JSON'
{"connectors": [
  {"source": "slack", "scope": "eng", "lifecycle": "retired"},
  {"source": "granola", "scope": "meetings", "owner": "external"}
]}
JSON
run "$V"
if [ "$RC" != 1 ]; then
  echo "FAIL(8): active local stream must still alarm; rc=$RC out=[$OUT]" >&2
  exit 1
fi
for skipped in 'SKIP_CONNECTOR:slack:eng:retired' 'SKIP_CONNECTOR:granola:meetings:external'; do
  case "$OUT" in
    *"$skipped"*) ;;
    *) echo "FAIL(8): missing explicit skip [$skipped]; out=[$OUT]" >&2; exit 1 ;;
  esac
done
case "$OUT" in
  *CONNECTOR_GAP:slack:eng:*|*CONNECTOR_GAP:granola:*)
    echo "FAIL(8): retired/external stream still alarms; out=[$OUT]" >&2; exit 1 ;;
esac
case "$OUT" in
  *CONNECTOR_GAP:slack:marketing:*) ;;
  *) echo "FAIL(8): policy hid the active sibling stream; out=[$OUT]" >&2; exit 1 ;;
esac
echo "PASS(8): explicit skipped streams leave active sibling checked"

# A vault with only retired exports is not evidence that any source is fresh.
V3="$TMP/retired"
for day in 01 02 03; do ext "$V3" Slack eng "2026-06-$day" 4; done
run "$V3"
if [ "$RC" != 0 ] || [ "${OUT%%$'\n'*}" != "SKIP_NO_LOCAL_CONNECTORS" ]; then
  echo "FAIL(9): only-retired vault must skip, never pass fresh; rc=$RC out=[$OUT]" >&2
  exit 1
fi
echo "PASS(9): all skipped is distinct from fresh"

# Mixed healthy local + retired streams qualify the local-only verdict.
for day in 01 02 03; do ext "$V2" Slack eng "2026-06-$day" 4; done
run "$V2"
if [ "$RC" != 0 ] || [ "${OUT%%$'\n'*}" != "OK_LOCAL_FRESH" ]; then
  echo "FAIL(10): mixed verdict must cover only local streams; rc=$RC out=[$OUT]" >&2
  exit 1
fi
echo "PASS(10): mixed freshness is qualified as local only"

# A typo must not turn a local failure into an external-owner skip.
for invalid in \
  '{"connectors":[{"source":"slack","scope":"eng","owner":"externl"}]}' \
  '{"connectors":[{"source":"slack","lifecycle":"retired"}]}' \
  '{"connectors":[{"source":"slack","scope":"eng","lifecycle":"retierd"}]}' \
  '{"connectors":[{"source":"slack","scope":"eng","owner":"external"},{"source":"slack","scope":"eng","lifecycle":"active"}]}' \
  '{"cadence_days":{"slack":1e309}}' \
  '{broken'; do
  printf '%s\n' "$invalid" > "$CONFIG"
  run "$V"
  if [ "$RC" != 2 ] || [[ "$OUT" != CONFIG_ERROR:* ]]; then
    echo "FAIL(11): invalid config needs a visible error; rc=$RC out=[$OUT]" >&2
    exit 1
  fi
done
echo "PASS(11): invalid monitoring policy never reports fresh or skipped"

# Run diagnose's actual connector section against the real checker without
# running the unrelated host-inspection sections of that command.
python3 - "$REPO_ROOT/scripts/diagnose.sh" "$TMP/diagnose-connectors.sh" <<'PY'
import sys
from pathlib import Path
text = Path(sys.argv[1]).read_text()
section = text.split('# ----- 14b. Connector liveness', 1)[1].split('# ----- 15.', 1)[0]
section = section.split('\n', 1)[1]
Path(sys.argv[2]).write_text('''#!/usr/bin/env bash
VAULT="$1"
section() { :; }
ok() { printf 'OK %s\\n' "$1"; }
warn() { printf 'WARN %s\\n' "$1"; }
''' + section)
PY
ln -s "$SCRIPT" "$TMP/check-connector-liveness.py"
mkdir -p "$V3/Meta"
printf '%s\n' '{"connectors":[{"source":"slack","scope":"eng","lifecycle":"retired"}]}' \
  > "$V3/Meta/connector-cadence.json"
DIAG_OUT="$(bash "$TMP/diagnose-connectors.sh" "$V3")"
case "$DIAG_OUT" in
  *OK*|*WARN*) echo "FAIL(12): diagnose treated skip as fresh/failure: $DIAG_OUT" >&2; exit 1 ;;
esac
case "$DIAG_OUT" in
  *SKIP*) ;;
  *) echo "FAIL(12): diagnose omitted skipped state: $DIAG_OUT" >&2; exit 1 ;;
esac
echo "PASS(12): diagnose renders unassessed streams as skipped"

echo
echo "All assertions passed. connector-liveness watchdog invariant holds."
