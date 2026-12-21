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

**Create it on this computer** with `mcp__scheduled-tasks__create_scheduled_task`. Its schema may need loading first (ToolSearch: `select:mcp__scheduled-tasks__create_scheduled_task`). Pass:

- `taskId`: `daily-journal-reminder`
- `title`: "Daily journal", in their language
- `description`: one short line
- `cronExpression`: `[MINUTE] [HOUR] * * *`, in the time on their own clock: 7:30 in the evening is `30 19 * * *`. Convert nothing.
- `prompt`: the task body below, with the vault path filled in

Never use the `schedule` skill for this: its tasks run in the cloud, where the vault is not.

Tell them: "It opens at [time] while the Claude app is open. If the app is closed then, it starts the next time you open it."

**If that tool doesn't exist here** (Claude Code in a terminal, without the app), say so and set nothing up: suggest a daily alarm on their phone at that time that says "/journal".

**Task body (the prompt the scheduler runs at the chosen time):**

```
Daily journal check-in. Run `date` first: "today" below is that date, as YYYY-MM-DD.

STEP 1 — Did they already journal today?

Check if the user already has a journal entry for today before doing anything else:

1. First try the index at `[VAULT_PATH]/⚙️ Meta/journal-index.json`. If it exists, read it and look for any entry where `date == today` (YYYY-MM-DD). If found, EXIT SILENTLY — do not prompt the user, do not send any message, just end the task. They already journaled today. Do NOT create a duplicate.

2. If the index doesn't exist (user skipped Phase 18), look through the Journals folder itself, month folders included. Use Grep on `[VAULT_PATH]/📓 Journals` with the glob `**/*.md` for the frontmatter line `creationDate:` with today's date (match on the YYYY-MM-DD prefix only, ignore time). If ANY file matches, EXIT SILENTLY.

3. Only if BOTH checks find nothing, continue to Step 2.

STEP 2 — Start the journal conversation.

Invoke the Skill tool with `skill: "daily-journal"` and begin the interview as normal. The skill will greet the user, ask the opening question, and save the entry. If no one can answer, save nothing: a journal entry needs the user's own words.

The user is expecting this prompt at [HH:MM their local time], so lead with a warm opening from the daily-journal skill — don't start with meta-talk like "the scheduled task ran."

STEP 3 — If the user doesn't respond within a reasonable window.

If they don't engage within 30 minutes, drop it silently. Do not re-prompt. Tomorrow's trigger will try again.
```

Substitute `[VAULT_PATH]` and the time placeholders with the actual values saved from Phase 1 (vault path) and Phase 10 (`JOURNAL_TRIGGER_TIME` and `JOURNAL_TRIGGER_TZ`).

**After installing the trigger, verify it was registered.** Call `mcp__scheduled-tasks__list_scheduled_tasks` and confirm `daily-journal-reminder` appears with the expected schedule. If it doesn't, TELL THE USER IMMEDIATELY — don't let them walk away thinking the trigger is set when it isn't.

**Tell the user:**
> "Daily journal trigger is installed. Every day at [TIME] I'll check if you've already journaled — if you haven't, I'll start a conversation. If you have, I stay out of your way. You can still run `/journal` manually anytime, or change the time by saying 'change my journal trigger time.'"

**If the user wants to change the time later:** they can say "change my journal trigger time to [new time]" and you'll update the scheduled task in place with `mcp__scheduled-tasks__update_scheduled_task` on `daily-journal-reminder`. Don't make them re-run setup.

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
