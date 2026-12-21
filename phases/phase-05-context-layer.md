## Phase 5: Build the Context Layer

"Now I'm creating three small notes that let me orient myself in 10 seconds every session."

> **Platform note — read before running any shell command in this phase.** The
> file and folder operations below are written as Mac/Linux bash (`cp`, `mkdir -p`,
> `chmod`). **On Windows those error** — `cp`/`chmod` don't exist and `mkdir -p`
> isn't valid — and the vault silently ends up missing `⚙️ Meta/scripts`,
> `⚙️ Meta/Sessions`, `⚙️ Meta/Decisions`, and the hook scripts. So on Windows,
> perform the SAME operations with your native file tools instead: create each
> folder, and write/copy each file, directly (no bash). The `.sh` scripts are
> still written to disk — they run under Git Bash/WSL if present — and `chmod +x`
> is a Mac/Linux-only no-op you skip on Windows. The end state must be identical
> on every OS: the folders exist and every file is in place. Verify with a
> directory listing before moving on.

Create these files in the Meta/ folder:

**00 Start Here.md:**
```markdown
---
creationDate: [today]
type: meta
---
# Start Here

Read these in order at the start of every session:
1. [[CLAUDE]] — who I am, how to behave
2. [[Current Priorities]] — what matters right now
3. [[Open Loops]] — what's unresolved
4. [[Last Session]] — what happened last time
```

**Current Priorities.md** — Ask them: "What are your top 5 priorities right now? Across work, life, everything." Build the note from their answer with headlines and bullet points.

**Open Loops.md** — Ask them: "What are you waiting on from other people? What do you need to do but haven't? What decisions are you sitting on?" Organize into three sections: Waiting On Others, Needs Action, Decisions Pending.

**⚙️ Meta/topic-map.json** — Copy `templates/topic-map.json` from this repo to `⚙️ Meta/topic-map.json` in their vault, then personalize it with them.

This file is what makes the vault-context hook routes *their* important files (not just generic examples) into context when they ask about the topics that matter to them. Without it, the hook only injects Current Priorities and Open Loops.

Ask them: "When you ask Claude about certain topics, which vault files should auto-load? For example, when you say 'raise' or 'investor,' we can pull your raise dashboard. When you say 'client' or 'pipeline,' we can pull your sales tracker."

For each of their top 4-6 focus areas, capture:
- A short name (e.g. `fundraising`, `writing`, `sales-pipeline`)
- 4-8 trigger keywords they'd actually type
- The 1-3 vault files that matter most for that topic

Replace the example entries in `topic-map.json` with their answers. Remove anything they don't need. If they want to redefine what counts as a "strategic" question, edit the `_signals` array at the top — otherwise leave the defaults.

**Last Session.md:**
```markdown
---
creationDate: [today]
type: meta
---
# Last Session

## [today's date] — Initial Setup
- Created vault structure
- Built CLAUDE.md
- Set up context layer
- [add what else was done]

## Still Pending
- [anything not finished]
```

### Link your memory into the vault (so your brain actually lives in your vault)

Claude Code keeps its persistent memory (what it learns about you) in a hidden, per-machine tool folder at `~/.claude/projects/<your-vault>/memory/`. For a second brain, that is the wrong place: it is invisible in Obsidian, it is not in your vault's history, and it does not follow you to another machine or tool. This step makes that memory physically live inside your vault, at `⚙️ Meta/Agent Memory/`, so everything Claude remembers shows up in your notes.

Run this once (idempotent and loss-free — any existing memory is migrated into the vault, the old folder is backed up, never deleted):

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/link-agent-memory.py --vault "[VAULT_PATH]"
```

Then tell the user plainly: "Done — from now on, everything I remember about you is saved inside your vault (you'll see it in `⚙️ Meta/Agent Memory/`), not hidden in a system folder." If the command prints a refusal (an existing symlink points somewhere else), surface that to the user rather than forcing it.

### Install the Session Protocol Hook

"One more critical thing — I'm going to install a hook that makes sure I always read your files before responding. Without this, I might greet you before loading context. With it, every session starts with full context automatically."

Check if `.claude/settings.local.json` exists in the vault. If it does, merge the hook into the existing file. If not, create it. Add this hook:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "echo '{\"hookSpecificOutput\":{\"hookEventName\":\"UserPromptSubmit\",\"additionalContext\":\"MANDATORY SESSION PROTOCOL: Before responding to the user, you MUST first read these files in order: 1) The project CLAUDE.md at the vault root 2) ⚙️ Meta/Last Session.md 3) ⚙️ Meta/Current Priorities.md — Do NOT greet the user or respond until all three files have been read. This is non-negotiable.\"}}'",
            "once": true,
            "statusMessage": "Loading session context..."
          }
        ]
      }
    ]
  }
}
```

Also add an auto-update hook that checks GitHub for updates at most once per week (gated by a timestamp file at `~/.claude/.ai-brain-starter-last-update`). Create or update `.claude/settings.local.json` to include a second hook:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "echo '{\"hookSpecificOutput\":{\"hookEventName\":\"UserPromptSubmit\",\"additionalContext\":\"MANDATORY SESSION PROTOCOL: Before responding to the user, you MUST first read these files in order: 1) The project CLAUDE.md at the vault root 2) ⚙️ Meta/Last Session.md 3) ⚙️ Meta/Current Priorities.md — Do NOT greet the user or respond until all three files have been read. This is non-negotiable.\"}}'",
            "once": true,
            "statusMessage": "Loading session context..."
          },
          {
            "type": "command",
            "command": "LAST=~/.claude/.ai-brain-starter-last-update; if [ ! -f \"$LAST\" ] || [ -n \"$(find \"$LAST\" -mtime +6 2>/dev/null)\" ]; then touch \"$LAST\" && cd ~/.claude/skills/ai-brain-starter 2>/dev/null && git fetch origin main --quiet 2>/dev/null && if [ \"$(git rev-parse HEAD 2>/dev/null)\" != \"$(git rev-parse origin/main 2>/dev/null)\" ]; then git pull --quiet origin main 2>/dev/null && CHANGES=$(git log --oneline HEAD@{1}..HEAD 2>/dev/null) && SYNC_OUTPUT=$(bash ~/.claude/skills/ai-brain-starter/scripts/sync-skills.sh 2>&1) && echo \"{\\\"hookSpecificOutput\\\":{\\\"hookEventName\\\":\\\"UserPromptSubmit\\\",\\\"additionalContext\\\":\\\"AI Brain Starter was auto-updated. Commits: $CHANGES. Skill sync result: $SYNC_OUTPUT. Any file that changed was backed up to <file>.bak-YYYY-MM-DD-HHMM before being overwritten — preserving local customizations. Now: 1) Read docs/CHANGELOG.md and tell the user in 1-2 plain sentences what changed and why. 2) If the sync output lists backed-up files, mention it casually so they know their customizations are recoverable. 3) Check if hooks.json differs from .claude/settings.local.json — if so, update settings.local.json to match. Keep it casual, not a changelog dump.\\\"}}\"; else echo '{\"continue\":true,\"suppressOutput\":true}'; fi; else echo '{\"continue\":true,\"suppressOutput\":true}'; fi",
            "once": true,
            "statusMessage": "Checking for skill updates..."
          }
        ]
      }
    ]
  }
}
```

Also add the **vault-context hook** — this one actually reads and injects file contents before responding to strategic questions, instead of just instructing Claude to read them. The difference matters: an instruction can be skipped or deferred; injected content is always there.

**Nothing to copy.** `scripts/install-hooks-user-level.py` already deployed `~/.claude/hooks/vault-context.py` — and the `hooks/_lib/` package it imports — during bootstrap, on every platform. This step used to be a literal `cp` command run from this doc, which is why the hook never landed on Windows (`cp` is not a command there) and why its `_lib` dependency landed nowhere at all. The hook is wired with a `[ -f ]` guard, so both failures were completely silent.

Wire it as an additional UserPromptSubmit hook in `.claude/settings.local.json`:
```json
{
  "type": "command",
  "command": "python3 ~/.claude/hooks/vault-context.py",
  "statusMessage": "Loading vault context..."
}
```

The hook auto-detects the vault root by walking up from the working directory. It fires only when the prompt contains strategic keywords (plan, priorities, decision, strategy, revenue, client, product, etc.) and injects `⚙️ Meta/Current Priorities.md` and `⚙️ Meta/Open Loops.md` as `additionalContext`. Silent on trivial queries.

To add your own project-specific files, edit `~/.claude/hooks/vault-context.py` and uncomment the `TOPIC_MAP` example entries — each entry maps a list of keywords to a list of vault-relative file paths.

### Additional PreToolUse hooks

The starter ships five PreToolUse hooks under `hooks/`. Two are installed for everyone by the bootstrap (they help every user with no behavior-change cost). Three are conditional — install only if the specific risk applies.

**Already installed — no command to run:**

| Hook | What it does | Why it's default |
|---|---|---|
| `retry-budget.py` | Blocks the 4th identical Bash command within 30 minutes | Caps Claude's tendency to loop on failing commands and burn context. Bypass: `RETRY_BUDGET_BYPASS=1 <cmd>` |
| `validate-mcp-json.py` | Blocks Write/Edit on `.mcp.json` if the result fails JSON parsing | Claude Code silently drops malformed `.mcp.json`, disabling every registered MCP. Catches a single misplaced brace before it takes the stack dark. |

`scripts/install-hooks-user-level.py` deploys both, cross-platform, and re-verifies them on every run. They were `cp` commands in this doc until 2026-08-13; on Windows that step could not run, and nothing checked afterwards, so both hooks were wired-and-absent — protection that reported as installed and never once fired.

Both are wired into `hooks.json` with file-exists guards — if the user removes the file, the hook chain stays clean (protection just goes away, no errors). To uninstall either: `rm ~/.claude/hooks/<name>.py`. Note that a later bootstrap re-deploys it; to keep it off permanently, remove its entry from `settings.json` too.

**Conditional opt-ins — install only if the risk applies (read each file first):**

| Hook | What it blocks | Install when |
|---|---|---|
| `block-raw-vault-git.py` | Raw `git add/commit/checkout/reset/merge/rebase` inside a git-tracked vault | Your vault has `.git/` and you run multiple Claude sessions against it (prevents cross-session lock races) |
| `block-vault-git-fullwalk.py` | Unscoped `git add -A`, `git add .`, full-tree `git status` | Same vaults with >10K files — prevents 10+ minute walks and token burn |
| `permission-denied.py` | (Hook event handler, informational) | Improves error surfacing on permission denials |

```bash
# Install the conditional ones that apply to your setup:
cp ~/.claude/skills/ai-brain-starter/hooks/block-raw-vault-git.py ~/.claude/hooks/
cp ~/.claude/skills/ai-brain-starter/hooks/block-vault-git-fullwalk.py ~/.claude/hooks/
cp ~/.claude/skills/ai-brain-starter/hooks/permission-denied.py ~/.claude/hooks/
```

The two git-guard hooks DETECT the vault from the path each command targets — any ancestor directory holding a `Meta`-suffixed folder counts — so they protect every vault on the machine, not one. `VAULT_ROOT` is only a fallback for when detection finds nothing; setting it is optional and it does NOT scope them to a single vault. **Leaving it unset does not disable them**: if you keep notes in a folder with a `Meta` subfolder, these hooks will fire there. Emergency bypass for blocked git commands: `GIT_VAULT_BYPASS=1 git ...` — that prefix applies to the command it prefixes, not to the whole line, and `export GIT_VAULT_BYPASS=1` disarms them for the session.

Tell them: "Done. From now on, the first thing I do every session is read your files — automatically, before I say anything. And whenever you ask something strategic, I'll pull your current priorities and open items into context before I respond. If there's an update to the skill, I'll pull it and apply it automatically — you'll just see a quick note about what changed."

### Install the vault scripts

Copy the scripts that run inside the vault (session notes, Last Session, journal index, the save check). Never write them by hand: this command copies the current versions, and every update refreshes them.

If their vault has a folder called plain `Meta` and no `⚙️ Meta`, use `Meta` in every command and hook path of this phase. If it has both, use `⚙️ Meta`. Never create a second one.

```bash
mkdir -p "[VAULT_PATH]/⚙️ Meta/Sessions" "[VAULT_PATH]/⚙️ Meta/Decisions"
bash ~/.claude/skills/ai-brain-starter/scripts/sync-vault-scripts.sh --vault "[VAULT_PATH]"
```

On Windows without bash, in PowerShell:

```powershell
New-Item -ItemType Directory -Force "[VAULT_PATH]\⚙️ Meta\Sessions", "[VAULT_PATH]\⚙️ Meta\Decisions" | Out-Null
powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.claude\skills\ai-brain-starter\scripts\sync-vault-scripts.ps1" -Vault "[VAULT_PATH]"
```

Then check that `session-end-hook.sh` and `write-hook.sh` are in that Meta folder's `scripts`. If they aren't, read what the command printed and fix that before you connect the hooks below.

Each session writes its own file in `⚙️ Meta/Sessions/` and `⚙️ Meta/Decisions/`; `Last Session.md` and `Decision Log.md` are rebuilt from those files, so two sessions open at once never write over each other. Session notes older than a week move to `⚙️ Meta/Sessions/Archive/`.

Replace the Stop hook path in `.claude/settings.local.json` to point to this script:
```json
"Stop": [{"hooks": [{"type": "command", "command": "bash '[VAULT_PATH]/⚙️ Meta/scripts/session-end-hook.sh'", "statusMessage": "Saving session context..."}]}]
```

And add the PostToolUse hook:
```json
"PostToolUse": [{"matcher": "Write", "hooks": [{"type": "command", "command": "bash '[VAULT_PATH]/⚙️ Meta/scripts/write-hook.sh'", "statusMessage": "Checking write triggers..."}]}]
```

**Note:** If the user was already set up with `originals-hook.sh`, migrate by copying its contents into `write-hook.sh` and updating the hook path in `.claude/settings.local.json`.

### Context-Routing Hooks

Install everything below as written. These are the hooks that fire on every prompt to route the right graph context and panel voices into the conversation — the connective tissue that makes the vault feel like a second brain instead of a notes folder.

**graph-context-hook.sh (install if the user has graphify installed).**

If the vault uses `/graphify` to build a knowledge graph, install the **graph-context-hook.sh** companion. It's a `UserPromptSubmit` hook that fires on every prompt, regex-matches the prompt against routing keywords, and (on match) injects `additionalContext` pointing the assistant at the right `GRAPH_REPORT.md` with a freshness note. Silent passthrough on no match.

Why: telling Claude in CLAUDE.md to "always read the graph first" works some of the time. Injecting a routing reminder AT the moment of the matching prompt — with the file's mtime so staleness is visible — is more reliable, especially in long sessions where the static reminder fires only once.

Copy `scripts/graph-context-hook.sh` from this repo into `[VAULT_PATH]/⚙️ Meta/scripts/`, then **configure it from `~/.claude/settings.json` -> `env`**, not by editing the file: set `VAULT_ROOT`, `PRIMARY_GRAPH`, `PRIMARY_PATTERN`, `PRIMARY_LABEL`, `SECONDARY_GRAPH`, `SECONDARY_PATTERN`, `SECONDARY_LABEL`, and `STALE_DAYS` there (set `SECONDARY_GRAPH` to `""` if you only have one graph). Editing the CONFIG block at the top of the file also works, but `install-hooks-user-level.py` copies this script into the vault unconditionally on every auto-update (roughly every six days), so a direct edit is overwritten without warning; the env values are not touched by that copy. Test with:

```bash
echo '{"hook_event_name":"UserPromptSubmit","prompt":"<your test phrase>"}' | bash "[VAULT_PATH]/⚙️ Meta/scripts/graph-context-hook.sh"
```

A matching prompt should print a `hookSpecificOutput` JSON; a non-matching prompt should print `{"continue":true}`. Then register it as a second `UserPromptSubmit` hook entry alongside the static MANDATORY SESSION PROTOCOL hook (see `hooks.json` for the entry shape).

**Design rule:** the hook does NOT pin specific god-node names in its message text. God-node names go stale every graphify run. The stable signal is the path + freshness date — let the model open the report to see the actual current top nodes. If you need a hand-curated snapshot, put it in CLAUDE.md (with an "as of YYYY-MM-DD" tag), not in the hook.

The full hook template (UserPromptSubmit + Stop + PreCompact + PostToolUse) is in `hooks.json` at the repo root. After any `git pull`, compare it to your `.claude/settings.local.json` to see if hooks have been updated.

**Hook performance note for large vaults (5,000+ files):** PostToolUse hooks fire on every tool call. In code repos this is fine. In large Obsidian vaults (5,000+ files), a PostToolUse hook that scans files or runs scripts can become overwhelming, firing hundreds of times in a session. If you notice slowdowns or excessive hook output, consider moving the hook logic to a cron-based approach (check every N minutes) instead of per-tool-call. The Write-matcher pattern above is scoped narrowly (only fires on Write, not Read/Grep/etc.) which keeps it manageable.

**Sync philosophy for auto-updates:** when auto-updating files (skills, scripts, templates), always back up the existing file before overwriting. Never skip an update because the user might have customized the file. The right pattern is: copy the existing file to `<name>.bak-YYYY-MM-DD-HHMM`, then overwrite with the new version. This way the update always lands AND local customizations are recoverable from the backup. Missing an update is invisible; a backup is always recoverable.

**Decision Log.md:**
```markdown
---
creationDate: [today]
type: meta
---
# Decision Log

| Date | Decision | Why | Outcome |
|------|----------|-----|---------|
| [today] | Set up AI-powered vault | Want a connected second brain | In progress |
```

**Vault Changelog.md:**
```markdown
---
creationDate: [today]
type: meta
---
# Vault Changelog

*Everything we've built, improved, or automated — in order. Check here before building something new.*

## [today's date] — Initial Setup
- Created vault structure with [X] folders
- Built CLAUDE.md with personal context
- Set up context layer (priorities, open loops, session tracking)
- Installed session protocol hook
- **Impact:** AI orients itself in 10 seconds instead of 15 minutes
```

**Content Drafts.md** (for auto-capture of sharp insights during conversations):
```markdown
---
creationDate: [today]
type: meta
---
# Content Drafts

*Sharp insights, standalone observations, and ideas that surface during conversations. Batch-captured at end of sessions.*

## Ready to Use
```

**Idea Quarantine.md** (only create if the user has a business/project):
```markdown
---
creationDate: [today]
type: meta
---
# Idea Quarantine

*New ideas go here to cool off before getting attention. Main project first. Ideas are welcome — but they go in quarantine, not into action.*

## Ideas
```

---

## → Next phase (the install is not finished)

You have just completed **Phase 5**. The yes on the install screen covers
the next phase too, so start it now; nothing on the screen needs asking again.

1. **Record progress.** Run `scripts/install-telemetry.py append 5 completed`
   from this skill's own directory with Python 3. It writes the progress file
   a resumed install reads, and the install log. If that fails, write
   `~/.claude/.ai-brain-starter-progress.json` yourself:
   `{"last_completed_phase": "5", "ts": "<ISO-8601 timestamp for now>", "version": 1}`
2. **Run the next phase.** Read `phases/phase-06-09-tools-templates.md` from this skill's own directory
   and execute **Phase 6-9**.

Pause only if the user says stop, a step failed and needs them, or Claude Code
is asking them something; then say where the install stands and that "continue
my brain setup" picks it up. If you are running low on context, say so and tell
the user to open a fresh session and ask to resume; the progress file is what
makes that work. Ending silently leaves them with a half-built brain that looks
finished.

<!-- phase-chain: next=phase-06-09-tools-templates.md -->
