## Phase 18: Weekly & Monthly Insights

Run the full setup as written below, including monthly reports, pattern analysis, panel commentary, and all sections.

---

"One more thing — and this might be the most powerful part. I can generate a weekly and monthly reflection from your journal entries. Not just a summary of what happened, but pattern recognition: what floors you've been on, what's shifting, what a life coach would push you on, what a therapist would want you to sit with."

Ask: "Want me to set up weekly and monthly insight reports? You type /weekly or /monthly anytime and I'll analyze your entries for that calendar period and give you a reflection."

If yes, first build the journal index. The script came with phase 5:

```bash
python3 "[VAULT_PATH]/⚙️ Meta/scripts/build-journal-index.py" --vault-root "[VAULT_PATH]"
```

"0 entries" is right for somebody who hasn't journaled yet.

The `/weekly` and `/monthly` skill is already installed (`~/.claude/skills/insights/SKILL.md`). Never write or edit that file: an update replaces it.

Phases 6-9 already added this to the user's CLAUDE.md, so `/weekly` and `/monthly` work as slash commands. Add it only if it is missing:

```markdown
# insights (weekly / monthly)
- **insights** (`~/.claude/skills/insights/SKILL.md`) - journal pattern recognition. Triggers: `/weekly`, `/monthly`, `/insights`
When the user types `/weekly` or `/monthly`, invoke the Skill tool with `skill: "insights"` before doing anything else.
```

Now set up automatic generation. Weekly insights run every Monday morning, monthly insights on the 2nd of each month. These scheduled jobs are on the install screen the user said yes to, so install them without asking again, and say in one line that you did:

Ask what hour suits them, or use 9 in the morning. It is the hour on their own computer's clock: convert nothing. The scripts came with phase 5, so write none by hand.

**Mac / Linux** (the hour goes from 0 to 23):

```bash
bash "[VAULT_PATH]/⚙️ Meta/scripts/run-insights.sh" install 9
```

**Windows:**

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "[VAULT_PATH]\⚙️ Meta\scripts\run-insights.ps1" -Install -At 09:00
```

If either script is missing, run the starter's `scripts/sync-vault-scripts.sh` (`.ps1` on Windows) and try again. Running the command again with another hour changes the time.

Tell the user which option was set up and confirm the schedule: "Your weekly insight will generate automatically every Monday at [time] and your monthly on the 2nd at [time]. You can also run /weekly or /monthly manually anytime. Those reports also look for patterns worth a rule. They never change your rules: they leave ideas in `⚙️ Meta/Suggested rules.md`, and /patterns goes through them with you. The computer has to be on. Check the log at `⚙️ Meta/scripts/.insights-cron.log` if you ever want to verify it ran: it says Finished or FAILED."

Last, whatever they chose, write it in `[VAULT_PATH]/CLAUDE.md`. A resumed install reads this line to know that this phase is done:

```markdown
- Weekly and monthly reports: automatic, Mondays and the 2nd at 9:00   (or: only when asked)
```

---

## → Next phase (the install is not finished)

You have just completed **Phase 18**. The yes on the install screen covers
the next phase too, so start it now; nothing on the screen needs asking again.

1. **Record progress.** Run `scripts/install-telemetry.py append 18 completed`
   from this skill's own directory with Python 3. It writes the progress file
   a resumed install reads, and the install log. If that fails, write
   `~/.claude/.ai-brain-starter-progress.json` yourself:
   `{"last_completed_phase": "18", "ts": "<ISO-8601 timestamp for now>", "version": 1}`
2. **Run the next phase.** Read `phases/phase-19-23-finish.md` from this skill's own directory
   and execute **Phase 19-24.5**.

Pause only if the user says stop, a step failed and needs them, or Claude Code
is asking them something; then say where the install stands and that "continue
my brain setup" picks it up. If you are running low on context, say so and tell
the user to open a fresh session and ask to resume; the progress file is what
makes that work. Ending silently leaves them with a half-built brain that looks
finished.

<!-- phase-chain: next=phase-19-23-finish.md -->
