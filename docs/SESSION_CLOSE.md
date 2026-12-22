# Session close — how the cascade works

When you finish a Claude Code session, a multi-step capture cascade saves what the session produced — your belief shifts, journal seeds, decisions, to-dos, learnings, and time tracking — to your vault, so the next session builds on it instead of starting cold. That capture is the whole point; everything below is the plumbing that makes it reliable and keeps it out of your way. You do not need to be a developer to use it — most people running it journal and plan, they don't code. This doc explains what runs, when, and how to control it.

## TL;DR

- **Just say "bye" (or any natural close in EN / ES / PT) and the cascade fires automatically.** No slash command needed.
- **Power-user shortcut:** type `/close`, `/wrap-up`, `/bye`, `/cerrar`, or `/tchau` to be explicit. They are detector keywords, not registered commands.
- **The cascade is silent by default.** The model says a clean goodbye and writes captures invisibly. To see a one-line summary at close, set `sessionCloseFeedback: minimal` in your CLAUDE.md frontmatter.
- **Trivial sessions skip.** Fewer than 5 messages from you = a clean goodbye and no protocol. Anything you decided or told it that isn't saved yet is written down first.
- **Nothing is ever silently lost.** If the model bails mid-cascade and you have `ANTHROPIC_API_KEY` set, a Haiku fallback fills the session file from the transcript. Without an API key, a partial-flag is left for `recover-last-close.py`.
- **Undo:** `python3 ~/.claude/skills/ai-brain-starter/scripts/undo-last-close.py` rolls back the most recent close (interactive).

## Layered architecture

The close cascade lives in three coordinated layers. Each layer is independent and fails open — if any layer breaks, the next one degrades gracefully rather than blocking you.

### Layer 1 — UserPromptSubmit hook (`hooks/detect-closing-signal.py`)

Fires on every user message, before the model sees the prompt. Responsibilities:

1. **Detect close signals** via regex against language packs (`templates/closing-signals/{en,es,pt}.json`).
2. **Apply false-positive guards** — code blocks, quoted "bye", "done with X" mid-conversation transitions, meta-questions.
3. **Optional Haiku second look** for ambiguous prompts ("ok", "cool") if `closeDetection: hybrid` is set.
4. **Pre-resolve all paths** — timestamp, worktree, vault root, session file, decisions dir, captures file.
5. **Pre-build the session file shell** — frontmatter + section headers, ready for the model to fill.
6. **Pre-fetch decisions with empty Outcome** — so the model can backfill any that this session resolved.
7. **Write a marker file** at `~/.claude/.closing-signal-{session_id}.json` for the Stop hook to detect.
8. **Inject the cascade context** as `additionalContext` so the model receives complete instructions without reading a separate rule file.

Performance budget: under 500ms.

### Layer 2 — Model's turn

The model receives the injected context and runs the creative phases:

1. **Phase 0b — incomplete-work gate.** Surface any background tasks still running, killed mid-run, or pipeline phases that didn't complete. Wait for the user's call ("finish now, or defer?").
2. **Phase 1 — single-pass conversation scan** for: belief shifts, journal seeds (verbatim), writing notes, actionable content, to-dos, decisions, delegations, time tracking entry.
3. **Phase 2 — batch writes** to the pre-built shell + per-decision files.
4. **Phase 4 — final summary** in one line + warm goodbye.

The model never re-runs the deterministic work the hook already did.

### Layer 3 — Stop hook (`scripts/session-end-hook.sh`)

Fires after the model's turn ends. If the marker file exists:

1. **Haiku fallback** — if the session file body is still empty (model bailed), `scripts/session-close-fallback.py` calls Haiku 4.5 with the conversation transcript and fills the file. Flagged for next-session review.
2. **Aggregators** — `aggregate-sessions.py` rebuilds Last Session.md, `aggregate-decisions.py` rebuilds Decision Log.md.
3. **Targeted git snapshot** — only if vault is git-tracked. Stages explicit paths only (session file, decision files, captures, aggregated views). Never `git add -A`. Waits up to 60s for any concurrent index lock. No push.
4. **Retention cleanup** — session notes older than 7 days move to `Sessions/Archive/`. Nothing is deleted.
5. **Marker cleanup** — removes the closing-signal marker.

If no marker exists (normal turn), only the cheap-path runs (timestamp log + retention sweep).

## Configuration

Add any of these to the YAML frontmatter at the top of your CLAUDE.md:

```yaml
---
closingSignals.custom: ["k done", "okkk", "i'm out for real"]
closeDetection: regex                # or "hybrid" — adds Haiku fallback for ambiguous closes; needs ANTHROPIC_API_KEY
sessionCloseFeedback: silent         # or "minimal" (one summary line) or "verbose" (phase-by-phase)
cascadeTelemetry: false              # opt in to anonymized cascade-fire / completion-rate logging
---
```

## Which vault does the cascade write to?

Session artifacts go to the **nearest folder that declares it owns a close cascade**, walking up from the working directory. If none does, resolution falls back to `$VAULT_ROOT`, then to the working directory itself.

That fallback matters more than it looks. `VAULT_ROOT` is usually set once, globally. So a folder that does *not* declare itself gets its session notes filed into whatever other vault `VAULT_ROOT` names — the cascade runs, the paths look normal, and one project's notes land in another project's vault. If the resolved root is not the folder you are working in, the injected block now says so explicitly.

A folder declares itself in either of two ways.

**A heading in its `CLAUDE.md`** (zero-config, and what `/setup-brain` writes for you). Matched case-insensitively in the same three languages as the closing signals, and it must also have a `Meta` (or `⚙️ Meta`) directory:

| Language | Headings that declare a root |
|---|---|
| English | `## Session End`, `## Session Close` |
| Spanish | `## Cierre de sesión`, `## Fin de sesión` (accent optional) |
| Portuguese | `## Fim de sessão`, `## Encerramento` |

Session-adjacent headings like `## Session Protocol` deliberately do **not** count — a vault can discuss sessions without owning a cascade.

**A declarative marker** (prose-independent, survives translation and rewording). Either:

- an empty `.session-close-root` file in the folder, or
- `sessionCloseRoot: true` in the frontmatter of its `CLAUDE.md`.

Either marker replaces the heading, but **both routes still require a `Meta` (or `⚙️ Meta`) directory** — a folder has to have somewhere to write before it can claim your session artifacts.

That requirement is deliberate. `.session-close-root` is a dotfile, and dotfiles travel by accident in ways a heading never does: committed to a repo and cloned, swept up by `cp -r`, baked into a template, invisible in `ls`. If a stray marker could claim a folder on its own, your session notes would land inside it — inside a cloned client repo, that means your private notes in someone else's tree. Requiring a `Meta` directory keeps a stray marker inert until a person deliberately creates one.

To make an existing folder own its cascade:

```bash
mkdir -p "Meta/Sessions" "Meta/Decisions" && touch .session-close-root
```

## Closing signals (what gets matched)

Three confidence levels:

**Explicit** (always fires the cascade with no confirmation):
- `/close`, `/wrap-up`, `/bye`, `/done`, `/finish`
- `/cerrar`, `/terminar`, `/chao`
- `/fechar`, `/encerrar`, `/tchau`

**A goodbye** (closes) when it is the whole message, give or take a thank-you:
- EN: bye, good night, ttyl, cya, signing off, talk to you later, that's all for today, thanks that's all, close the session
- ES: chao, chau, nos vemos, hasta luego, hasta mañana, eso es todo por hoy, buenas noches, me voy, cierra la sesión
- PT: tchau, até logo, falou, boa noite, é tudo por hoje, encerra a sessão

"Close the session" also closes as the last sentence of a longer message ("The report is ready. Close the session").

**Unclear** (closes nothing). If something was pending, it's the answer to that; otherwise Claude asks once whether to close and save, and a yes closes:
- EN: thanks, I'm done, I'm good, ok, cool, great, perfect
- ES: listo, gracias, eso es todo, ya quedó, ya está, dale, bueno, perfecto
- PT: pronto, obrigado, valeu, beleza, legal, é isso
- A goodbye after anything else, because it may be the end of a text: "improve this: Hi Tom, thanks. See you tomorrow", "send the email and close the session"

**Emoji-only**:
- 👋, 🙏, ✌️, 🫡, 💤

**False-positive guards** (do NOT fire):
- "what does ttyl mean?" (meta-question)
- `say bye to feature X` (idiom)
- "ok now do Y" (transition, not close)
- "done with auth, lets move on" (subtask completion)
- "listo para empezar" (readiness, not close)
- "tell Juan we'll talk tomorrow", "ya terminé la tarea 1, ahora la 2" (a request, not a goodbye)
- "before we close the session, add the total", "don't close the session" (naming it is not closing it)
- Code blocks containing close keywords
- Quoted close keywords ("bye" in quotes)
- Your own `closingSignals.custom` phrase, or a command, with a negation just before it in the same clause: "don't close this session", "no cerremos esta sesión". A comma, a period or "but"/"pero" ends the negation's reach, so "don't worry, close this session" still closes. Each pack lists its own negation words under `negations`

## Recovery + rollback

| Situation | Command |
|---|---|
| Last close failed because model bailed + no API key was set | `python3 scripts/recover-last-close.py` (auto) |
| Want to manually fill in a partial session file | `python3 scripts/recover-last-close.py --manual` |
| List all partial-completion flags | `python3 scripts/recover-last-close.py --list` |
| Rollback most recent close (move files to `.undone/` archive) | `python3 scripts/undo-last-close.py` |
| Rollback specific worktree | `python3 scripts/undo-last-close.py --worktree NAME` |
| Preview rollback without changes | `python3 scripts/undo-last-close.py --dry-run` |

## Testing the detector

If you change a language pack or add custom signals, run the fixture test harness:

```bash
python3 scripts/test-closing-signals.py
python3 scripts/test-closing-signals.py --verbose
python3 scripts/test-closing-signals.py --fixture en-bye
```

The harness checks hundreds of real messages in the three languages: goodbyes, unclear ones, and work that only sounds like one. CI-runnable: exits 0 on all-pass, 1 on any failure.

## Adding custom close signals

Two paths:

**Per-user (in CLAUDE.md):**
```yaml
---
closingSignals.custom: ["k thx bai", "im out for real"]
---
```

These match as **explicit** confidence (no ambiguity check, fires immediately). The one thing that still cancels them is a negation just before the phrase, see the false-positive list above.

**Per-language pack (PR-worthy):** edit `templates/closing-signals/{lang}.json`, add to the appropriate level (`explicit`, `close`, `goodbyes`, `maybe`, `emoji_only`), run the test harness with new fixtures, open a PR.

To add a new language entirely, create `templates/closing-signals/{lang}.json` following the schema of `en.json` and add `{lang}` to `CLOSING_SIGNAL_LANGS` env var.

## Disabling the cascade

**Temporarily (this shell session only):**
```bash
export CLOSING_SIGNAL_DETECTION=off
```

**Permanently:** remove the UserPromptSubmit hook entry and the Stop hook entry from `hooks.json`. The cascade then falls back to model-side rule reading from `templates/rules/session-close.md` (the prior architecture).

## Debugging

All hook errors are logged to `~/.claude/logs/session-close-errors.log`. Common ones:

- `aggregate-sessions failed` — check `⚙️ Meta/Sessions/` for malformed frontmatter; the aggregator skips bad files but logs them.
- `aggregate-decisions failed` — same, for `⚙️ Meta/Decisions/`.
- `git index.lock held >60s` — concurrent session was mid-commit; snapshot was skipped. Will retry next close.
- `language pack not found` — check `templates/closing-signals/` is intact and `CLOSING_SIGNAL_LANGS` env var is correct.
- `fallback exited non-zero` — `session-close-fallback.py` had an issue; check `ANTHROPIC_API_KEY` is set and the SDK is installed.

For verbose tracing during a session, set `CLOSING_SIGNAL_DEBUG=1` and watch stderr.

## Why this exists

The prior architecture relied entirely on the model "noticing" closing signals and choosing to read the cascade rule file before responding. Three brittle steps (notice signal → read rule → execute the cascade), any one of which could fail silently. Reports came back of users saying "bye" and the cascade not firing — captures lost.

This architecture moves detection to a deterministic hook (Layer 1), preserves all model-required creative work in Phase 1, and adds a Haiku backstop (Layer 3) that guarantees no silent loss even if the model bails. The full cascade — every capture from the prior 7-phase spec — is preserved.

## Internals (maintainer reference)

Most users never need this section. It documents the engineering that keeps the Layer 3 git snapshot safe on large or busy vaults — relocated here from the user-facing rule so the rule stays plain-language. The behavior lives in the shipped hooks/scripts and is exercised by CI on every PR; this is the prose that explains it.

### Worktree invariant (issue #65)

The Stop hook resolves the main vault before it writes a session from a worktree. The prune script keeps branches whose commits it cannot confirm as merged. The startup check separately looks for an exact squash of a linear branch in the last 256 first-parent commits. It compares paths, file modes and before-and-after Git object IDs. Older history, uncertain matches and scans over 1,024 distinct branch commits stay visible for review.

Use the read-only command in the startup message to inspect a branch. It includes the installed helper and the vault path. Running the helper without flags also previews. An exact historical match means the changes landed together, even if someone edited the files later. If main has since undone any of those changes, the branch stays visible.

Review the diff and check with anyone using the branch before recovery. Only an explicit `--apply claude/topic` can fast-forward one branch. Use it from a clean main or master checkout. An attached branch, diverged history or failed read blocks recovery. Nothing deletes the branch.

### Resource-aware close (mature vaults)

On a mature vault (10k–60k+ tracked files), the close-time git snapshot is the one genuinely heavy operation on the interactive path: `git add` + `git commit` read and rewrite an index that is megabytes large. If the machine is already saturated (many parallel sessions, a sync client churning, a graph build running), piling that IO on at close can pin or crash the machine right as you wrap up. Two primitives — shared by the close hook and the daily-maintenance cron via `scripts/_session_close_guard.sh` — prevent it:

- **Load gate.** Before the aggregators + git snapshot, the hook reads the 1-min load average per core. At or above `CLOSE_MAX_LOAD_PER_CORE` (default `3.0`, env-overridable) it **defers** that heavy work. The cheap path (turn-end timestamp + retention) always runs. The load read fails open: a platform whose load it cannot read never defers.
- **Close-cascade mutex.** A `set -C` (noclobber) lock at `${TMPDIR:-/tmp}/abs-close-cascade.lock` serializes concurrent closes so two never hammer the git index at once. Stale locks (dead holder PID, or older than 600s) are reclaimed. `flock(1)` is absent on stock macOS, so the portable noclobber primitive is used instead.

**Nothing is lost on a deferred close.** The captured session file is already on disk (the model or the Haiku fallback wrote it). The daily-maintenance cron re-runs the aggregators and commits any session / decision / captures files a deferred close left uncommitted, so the work is snapshotted within a day rather than right now.

**Heavy hygiene lives in the daily cron, never on the close path.** The full-tree / git-log-walking scripts the substrate ships (`drift-detection.py`, `check-rule-conflicts.py --scan-all`, `passive-capture.py --scan-today`) are too heavy to run at every close. They run once a day via `scripts/vault-daily-maintenance.sh`, itself load-gated + mutex-serialized + at low CPU/IO priority. The hook installer schedules it by default (launchd on macOS, cron elsewhere; `ABS_NO_AUTO_GC=1` opts out) — it also drives the auto-GC tier that reclaims worktrees, caches and merged branches. See [docs/MAINTENANCE.md](MAINTENANCE.md). The CI test `tests/integration/test_resource_aware_session_close.sh` enforces the gate + the catch-up on every PR.

## Schema reference

### Closing-signal marker (`~/.claude/.closing-signal-{session_id}.json`)

```json
{
  "timestamp": "2026-04-30 14:23",
  "timestamp_file": "2026-04-30T14-23",
  "matched_signal": "^(ok(ay)?[,.\\s]+)?bye\\b",
  "confidence": "high_confidence",
  "language_packs": ["en", "es", "pt"],
  "worktree": "main",
  "vault_root": "/Users/.../My Vault",
  "meta_dir": "/Users/.../My Vault/⚙️ Meta",
  "session_file": "/Users/.../⚙️ Meta/Sessions/2026-04-30T14-23-main-abc123.md",
  "user_msg_count": 23,
  "is_trivial": false,
  "elapsed_ms": 4
}
```

### Partial-completion flag (`~/.claude/.cascade-partial-{session_id}.json`)

```json
{
  "session_id": "abc-123",
  "session_file": "/Users/.../Sessions/2026-04-30T14-23-main-abc123.md",
  "reason": "session body empty + haiku unavailable, mechanical fallback used (recover-last-close.py can still write a summary)"
}
```

### Pre-built session file shell

```yaml
---
creationDate: 2026-04-30 14:23
type: session
worktree: main
session_id: "abc-123"
session_date: 2026-04-30
session_label: "update pending"
---

# Session — 2026-04-30 14:23

## What happened
## Decisions
## Captures
## To-dos filed
## Delegations
## Pending / incomplete
```

The file is named `<minute>-<worktree>-<first 8 alphanumerics of the session id>.md` and claimed with an exclusive create, so two sessions closing in the same minute on the same checkout never share a file. `session_id` in the frontmatter is the owner: a second close by the same session in the same minute reuses its own file, and a file owned by any other session is never handed out (the next free `-2`, `-3`, ... name is used instead).

The model fills bodies under each header and changes the `session_label` from `"update pending"` to a short title. If it forgets, `aggregate-sessions.py` takes the label from the first line written (or it becomes `"fallback (haiku)"` when the Stop hook had to backfill). Without an API key the Stop hook writes the transcript tail, secrets redacted and quoted, as `"fallback (mechanical)"`; that file still counts as empty, so `scripts/recover-last-close.py` can replace it with a summary later. If redaction is unavailable it writes no transcript and labels the file `"fallback (no-api-key)"`.
