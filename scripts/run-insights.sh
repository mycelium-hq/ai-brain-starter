#!/bin/bash
# exit-contract: NOT-A-CHECKER -- a cron wrapper that invokes the insights
#   skill

# run-insights.sh -- the weekly and monthly journal reports, without anybody there.
#
#   run-insights.sh install 9   every Monday, and on the 2nd of each month, at 9 in
#                               the morning on this computer's clock (0 to 23).
#                               Running it again changes the time.
#   run-insights.sh weekly      one report now (cron runs this)
#   run-insights.sh monthly
#
# It lives in <vault>/<Meta>/scripts/ and finds the vault from there.
# Windows: run-insights.ps1.

PERIOD="${1:-weekly}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_FILE="$SCRIPT_DIR/.insights-cron.log"

if [ "$PERIOD" = "install" ]; then
  HOUR="${2:-9}"
  case "$HOUR" in
    [0-9]|1[0-9]|2[0-3]) ;;
    *) echo "The hour goes from 0 to 23, for example: run-insights.sh install 9" >&2; exit 2 ;;
  esac
  # cron reads the computer's own clock, and turns a bare % into a new line.
  ME="$SCRIPT_DIR/run-insights.sh"
  JOB="/bin/bash '$(printf '%s' "$ME" | sed "s/'/'\\\\''/g; s/%/\\\\%/g")'"
  # Another vault's reports, and every other job, stay.
  { crontab -l 2>/dev/null | grep -vF -e "$JOB" -e "$ME" -e "${ME// /\\ }"
    echo "0 $HOUR * * 1 $JOB weekly"
    echo "0 $HOUR 2 * * $JOB monthly"; } | crontab - || {
    echo "Could not save the schedule (crontab)." >&2; exit 1; }
  echo "Weekly report: Mondays at $HOUR:00. Monthly report: the 2nd at $HOUR:00."
  exit 0
fi

say() { echo "$(date): $*" >> "$LOG_FILE"; }

# The app's own copy (its folder changes with each version), then the terminal one.
CLAUDE_BIN=$(find "$HOME/Library/Application Support/Claude/claude-code" \
  -name "claude" -path "*/MacOS/claude" 2>/dev/null | sort -V | tail -1)
# cron starts with a short PATH, and some installs of Claude need node from it.
export PATH="$PATH:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin"
[ -n "$CLAUDE_BIN" ] || CLAUDE_BIN=$(command -v claude)
if [ -z "$CLAUDE_BIN" ]; then
  say "FAILED: Claude was not found on this computer"
  exit 1
fi

say "Starting $PERIOD report..."
cd "$SCRIPT_DIR/../.." || exit 1

"$CLAUDE_BIN" --print \
  --model sonnet \
  --allowedTools "Read,Write,Edit,Glob,Grep,Bash" \
  --permission-mode acceptEdits \
  "Nobody is here to say yes, so in this whole run write only two notes: the report, and 'Suggested rules.md' in the Meta folder. Never edit CLAUDE.md, a rules file, a journal entry or any other note, and move nothing, even where a skill says to. Read ~/.claude/skills/insights/SKILL.md and follow it in its headless mode for a $PERIOD report: read all journal entries for the $PERIOD calendar period, generate the full report and save it to the correct folder. Then follow the headless mode of ~/.claude/skills/patterns/SKILL.md. If you left suggestions, end the report with one line that says so." \
  >> "$LOG_FILE" 2>&1
EXIT_CODE=$?

if [ "$EXIT_CODE" -eq 0 ]; then say "Finished $PERIOD report"
else say "FAILED: $PERIOD report (exit code $EXIT_CODE)"; fi
exit "$EXIT_CODE"
