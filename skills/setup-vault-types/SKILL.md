---
type: skill
name: setup-vault-types
description: "Use to choose which note types the vault tracks (journals, books, meetings, clients...) or add a custom one. /setup-vault-types"
trigger: /setup-vault-types
argument-hint: "[--add <typename> | --list | --remove <typename>]"
tool_access:
  - Read
  - Write
  - Edit
  - Glob
  - Bash
policy_constraints:
  - rule: Never delete an extractor file the user has customized
    exception_handling: If the user requests removal of a customized extractor, prompt for explicit confirmation before deleting
  - rule: Never enable an extractor whose target type the user did not confirm
    exception_handling: List the type and ask the user to confirm before enabling
  - rule: When scaffolding a new extractor, write to the extractors directory only
    exception_handling: Refuse to write outside the extractors path even if a path argument suggests it
required_inputs:
  - name: mode
    type: string
    required: false
    description: One of --add, --list, --remove. If omitted, runs interactive wizard mode.
  - name: typename
    type: string
    required: false
    description: Extractor type slug. Required when mode is --add or --remove.
output_shape:
  format: terminal-report
  fields:
    enabled_types: list of extractor type slugs now enabled in the vault
    scaffolded_types: list of new extractor files written, with their paths
    summary_line: one-line confirmation of what changed
---

# /setup-vault-types

> **`{SKILL_DIR}`** = this skill's own folder (locally: the directory this SKILL.md lives in; a served brain substitutes the real absolute path before you read this). **`{STARTER}`** = the starter's own folder, with the files the skills share: `{SKILL_DIR}/../ai-brain-starter` when it exists, otherwise `{SKILL_DIR}/../..`. If a path does not resolve, name the missing file and stop — never guess another location.

Figure out which doc types belong in this vault, and add the ones the starter doesn't have.

## Why

`/second-brain-mapping` ships with 18 extractors, all ready: each reads only the notes whose `type:` names it. This wizard:

1. Asks what kinds of notes you take
2. Shows what the matching extractors will add
3. Offers to write new extractors for types we don't ship

No "start small" suggestion. You get all the capability for the types you have.

## Steps

### Step 1 — Detect existing types

Scan the vault for files already declaring `type:` in frontmatter:

```bash
cd "[VAULT_PATH]"
grep -rh "^type:" --include="*.md" -I . 2>/dev/null \
  | sed 's/^type:\s*//' | sort | uniq -c | sort -rn | head -30
```

Tell the user: *"Your vault already has these types declared: …"*

### Step 2 — Ask what they take notes on

Present this list, ask user to pick any/all that apply:

```
Core journaling & reflection:
  [ ] journal        — daily reflection / gratitude / mood
  [ ] daily_log      — task-log style (Roam/Capacities daily)
  [ ] goal           — OKRs, quarterly plans, vision docs

Reading & learning:
  [ ] book           — book notes, highlights, reviews
  [ ] article        — saved essays, blog posts, long reads
  [ ] concept        — evergreen concept notes (PKM backbone)

People & relationships:
  [ ] person         — CRM / contact notes
  [ ] meeting        — 1:1s, team syncs, call notes

Creative & publishing:
  [ ] writing_draft  — blog drafts, book chapters, newsletters
  [ ] talk           — speaking engagements, workshops given

Work & business:
  [ ] business       — pitches, memos, client docs, investor updates
  [ ] strategy       — strategic plans, frameworks, bets
  [ ] negotiation_prep — deal prep, BATNA docs
  [ ] company        — entity notes (past/current ventures)
  [ ] ai_chat        — saved AI conversations (Claude, GPT, etc.)
  [ ] playbook       — SOPs, step-by-step guides

Lifestyle:
  [ ] travel         — trip notes, restaurants, places visited

Assets & reference:
  [ ] asset          — brand files, logos, templates
  [ ] reference      — cheat sheets, quick-lookup docs

Custom:
  [+] Add your own type
```

### Step 3 — Show what they get

Nothing to install: the starter's extractors run from its own folder. For each picked type, say in one line which fields it adds (`{STARTER}/scripts/extractors/schemas.yaml`), and that a note needs `type: <name>` at the top to be read.

### Step 4 — Custom type flow (if user picks "Add your own")

Prompt for:
- Type name (snake_case, e.g., `podcast_episode`, `client_project`)
- 3-8 fields they'd want to extract (e.g., for `podcast_episode`: `guest_name`, `episode_number`, `record_date_iso`, `topics`, `pull_quotes_verbatim`)

Generate the extractor scaffold:

```python
# [VAULT_PATH]/scripts/extractors/<typename>.py
from _base import count_words, iso_date_from, extract_section, wikilinks_in, ExtractionResult

AUTO_FIELDS = ("<field1>", "<field2>", ...)

def extract(filepath, body, fm, context):
    fields = {
        "<field1>": ...,  # TODO: user fills in extraction logic
        "word_count": count_words(body),
    }
    return ExtractionResult(fields, AUTO_FIELDS, auto_fields=AUTO_FIELDS)
```

Write it only in the vault, never in the starter's folder: an update replaces what is there.

Tell the user: *"I scaffolded the extractor. Open `scripts/extractors/<typename>.py` in your vault and fill in the regex/section-parsing logic for each field. Then run `/second-brain-mapping --type <typename>` to test."*

### Step 5 — First run

Offer to run `/second-brain-mapping --metadata-only --dry-run` to preview what would get extracted. If they agree, run it and report the counts per type.

### Step 6 — Teach the Dataview queries

After first real run, show them 3-5 Dataview queries they can now run on their data. Use the `example_query` field from `{STARTER}/scripts/extractors/schemas.yaml` for each type they enabled. Example:

```
Now that you've extracted book metadata, try this query on any note:

```dataview
TABLE book_author, book_rating_1_5, book_themes
FROM "<your-books-folder>"
WHERE book_rating_1_5 >= 4
SORT book_rating_1_5 DESC
```
```

## Non-negotiables

- No "start small" recommendation. The user gets all capability for their doc types.
- No fabricated types. Only types they've confirmed they actually have, or scaffolds for custom types they explicitly name.
- Every custom extractor starts as a scaffold, not a guess. The user fills in the extraction logic.
- Idempotent: re-running `/setup-vault-types` doesn't break existing configuration, and an update of the starter never touches the vault's own extractors.

## Related skills

- `/second-brain-mapping` — runs the full extraction + insight pipeline. Use this AFTER setup.
- `/graphify` — optional Phase 2 of second-brain-mapping. Expensive, opt-in.
