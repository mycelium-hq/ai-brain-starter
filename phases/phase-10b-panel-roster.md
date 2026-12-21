# Phase 10b: Turn the Journal On

This file continues Phase 10a. The journal skill and its advisory panel are already installed; this phase connects `/journal` and sets the daily reminder.

---

### Add /journal routing to CLAUDE.md

Add this block to the user's CLAUDE.md so `/journal` works as a slash command:

```markdown
# daily journal
- **daily-journal** (`~/.claude/skills/daily-journal/SKILL.md`) — daily journal interview. Trigger: `/journal`
When the user types `/journal`, invoke the Skill tool with `skill: "daily-journal"` before doing anything else.
```

Tell them: "I added /journal to your memory file. From now on, just type /journal and we'll start."

### Install the daily journal trigger

Now install the scheduled trigger that fires a journal conversation at `JOURNAL_TRIGGER_TIME` every day — but only if the user hasn't already journaled that day.

**Scheduling mechanism:**

Use whichever scheduling system is available in this Claude Code install. Try them in this order:

1. **`schedule` skill** (preferred — built-in Anthropic skill). Invoke the Skill tool with `skill: "schedule"` and ask it to create a new scheduled task with:
   - **Name:** `daily-journal-reminder`
   - **Schedule:** daily at `[JOURNAL_TRIGGER_TIME]` in timezone `[JOURNAL_TRIGGER_TZ]`
   - **Prompt:** the task body below

2. **`mcp__scheduled-tasks__create_scheduled_task`** (fallback — scheduled-tasks MCP). Call with equivalent parameters (`name`, `cron` or `schedule`, `prompt`).

3. **Cron fallback** (if neither is available): write a bash wrapper at `[VAULT_PATH]/⚙️ Meta/scripts/run-daily-journal.sh` that checks for today's entry and invokes `claude --print` headlessly with the task body as the prompt. Use the same pattern as `run-insights.sh` in Phase 18. Install it with a `crontab -e` line: `30 19 * * * /bin/bash "/path/to/vault/⚙️ Meta/scripts/run-daily-journal.sh"` (adjusting the `30 19` to match the user's chosen time in their local timezone, and converting to UTC if the system uses UTC cron). Note: cron can only run headless, and a headless run has no one to answer, so it saves no entry (an entry needs the user's own words, and no one is there to read a panel); it can only remind the user to open the journal. Tell the user this tradeoff explicitly if you have to fall back to cron.

**Task body (the prompt the scheduler runs at the chosen time):**

```
Daily journal check-in for [TODAY'S DATE in YYYY-MM-DD].

STEP 1 — Did they already journal today?

Check if the user already has a journal entry for today before doing anything else:

1. First try the index at `[VAULT_PATH]/⚙️ Meta/journal-index.json`. If it exists, read it and look for any entry where `date == today` (YYYY-MM-DD). If found, EXIT SILENTLY — do not prompt the user, do not send any message, just end the task. They already journaled today. Do NOT create a duplicate.

2. If the index doesn't exist (user skipped Phase 18), fall back to scanning the Journals folder directly. Use Grep on `[VAULT_PATH]/📓 Journals/*.md` for the frontmatter line `creationDate: [TODAY]` (match on the YYYY-MM-DD prefix only, ignore time). If ANY file matches, EXIT SILENTLY.

3. Only if BOTH checks find nothing, continue to Step 2.

STEP 2 — Start the journal conversation.

Invoke the Skill tool with `skill: "daily-journal"` and begin the interview as normal. The skill will greet the user, ask the opening question, and save the entry. If no one can answer (a headless cron run), save nothing: a journal entry needs the user's own words.

The user is expecting this prompt at [HH:MM their local time], so lead with a warm opening from the daily-journal skill — don't start with meta-talk like "the scheduled task ran."

STEP 3 — If the user doesn't respond within a reasonable window.

If they don't engage within 30 minutes, drop it silently. Do not re-prompt. Tomorrow's trigger will try again.
```

Substitute `[VAULT_PATH]` and the time placeholders with the actual values saved from Phase 1 (vault path) and Phase 10 (`JOURNAL_TRIGGER_TIME` and `JOURNAL_TRIGGER_TZ`).

**After installing the trigger, verify it was registered.** Call `mcp__scheduled-tasks__list_scheduled_tasks` (or the `schedule` skill's list action) and confirm `daily-journal-reminder` appears with the expected schedule. If it doesn't, TELL THE USER IMMEDIATELY — don't let them walk away thinking the trigger is set when it isn't.

**Tell the user:**
> "Daily journal trigger is installed. Every day at [TIME] I'll check if you've already journaled — if you haven't, I'll start a conversation. If you have, I stay out of your way. You can still run `/journal` manually anytime, or change the time by saying 'change my journal trigger time.'"

**If the user wants to change the time later:** they can say "change my journal trigger time to [new time]" and you'll update the scheduled task in place using the same mechanism (schedule skill → `update_scheduled_task` on the `daily-journal-reminder` task, or edit the cron line). Don't make them re-run setup.

---

## → Next phase (the install is not finished)

You have just completed **Phase 10b**. The yes on the install screen covers
the next phase too, so start it now; nothing on the screen needs asking again.

1. **Record progress.** Run `scripts/install-telemetry.py append 10b completed`
   from this skill's own directory with Python 3. It writes the progress file
   a resumed install reads, and the install log. If that fails, write
   `~/.claude/.ai-brain-starter-progress.json` yourself:
   `{"last_completed_phase": "10b", "ts": "<ISO-8601 timestamp for now>", "version": 1}`
2. **Run the next phase.** Read `phases/phase-11-external-tools.md` from this skill's own directory
   and execute **Phase 11**.

Pause only if the user says stop, a step failed and needs them, or Claude Code
is asking them something; then say where the install stands and that "continue
my brain setup" picks it up. If you are running low on context, say so and tell
the user to open a fresh session and ask to resume; the progress file is what
makes that work. Ending silently leaves them with a half-built brain that looks
finished.

<!-- phase-chain: next=phase-11-external-tools.md -->
