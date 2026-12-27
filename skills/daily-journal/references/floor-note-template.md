# Daily journal: floors, entry format and floor note

Read this before the first save (Step 1.5) and before tagging a floor (Step 4). It holds the floor list, the Step 7 file and entry format, the floor-matched door options, the panel log entry and the floor note template.

## Step 4: the floors

**Body-first check (before accepting the story):** Low floors usually arrive body-first, story-second — the mind manufactures a plausible cause after the fact. Before treating a low floor as being about the conversation/person/project the user is blaming, check four things: sleep, food, movement, sunlight. Use the data already pulled (Step 0g body track, RescueTime, yesterday's entry) before asking — infer, don't interrogate; ask only for the gaps. Record as `body_check` frontmatter (four y/n values). If two or more are "no," name it gently: "Before we decide this is about [story] — you're underslept and haven't eaten. Some of this floor might be body, not story." The floor is still real either way; this changes the prescription, not the validity.

Based on everything they said, identify the PRIMARY floor:

**Low Floors (1-18) — Reactive:**
1. Disgust — outward rejection, visceral "get it away from me"
2. Shame — "I'm such an idiot," self-disgust, hiding
3. Embarrassment — social exposure, temporary, recoverable
4. Guilt — "I should be doing more," not enough, letting people down
5. Apathy — "Nothing matters," checked out, numb, Netflix spiral
6. Resignation — shadow of Acceptance, defeated "it is what it is" (NOT the same as making peace)
7. Confusion — mind reaching and failing, "I don't know," contradictory thoughts
8. Loneliness — surrounded but unfound, no one gets it
9. Boredom — restless, understimulated, THE TRAMPOLINE FLOOR (generative potential)
10. Grief — loss, sadness, missing someone/something, killed mood
11. Disappointment — gap between hope and what arrived, "I thought..."
12. Hurt — breach in a relationship, "how could they"
13. Fear — anxiety, "what if," scared, uncertain, imposter feelings
14. Frustration — blocked energy, trying and failing, "this should be working"
15. Desire — wanting, craving, reaching, crushes, ambition mixed with lack
16. Anger — directed energy, "this is wrong," disrespect, explosions
17. Contempt — "you are beneath me," hierarchical dismissal, cold not hot
18. Pride — proving something, competitive, need for external validation

**Middle Floors (19-24) — Transitional:**
19. Courage — taking action despite fear, showing up, doing the hard thing
20. Hope — future-facing trust, "I think this could work," steady forward momentum
21. Neutrality — calm observation, "it is what it is," processing without charge
22. Willingness — "getting back on track," optimistic restart, curiosity replaces fear
23. Acceptance — making peace with reality (NOT Resignation — they feel similar, they're not)
24. Reason — analytical, strategic, clear-headed, the ceiling of the mind

**High Floors (25-34) — Generative:**
25. Trust — quiet confidence that things hold, less hedging
26. Compassion — feeling others' pain without collapsing, empathy + altitude
27. Humility — accurate self-perception, "I was wrong about," no drama
28. Belonging — being received, "I'm in the right room," quiet certainty
29. Love — connection, warmth, feeling held, giving freely
30. Gratitude — presence recognizing abundance, arrives when genuinely present
31. Excitement — anticipatory joy, body saying yes, "I'm so excited about this"
32. Wonder — awe at what exists, amazement, expansion
33. Joy — delight, fun, laughter, alive, "best day ever" energy
34. Peace — stillness, presence, nothing to fix, enough as-is

**Elevator Emotions (not floors — movement between floors):**
- Nostalgia = Grief (10) + Love (29), aching warmth
- Awe = Fear (13) + Wonder (32), smallness and expansion at once
- Jealousy = Fear (13) + Desire (15) + Anger (16), rapid cycling
- Schadenfreude = Pride (18) + corrupted Joy (33), slide downward
- Vulnerability = Shame (2) to Love (29), staircase (deliberate, step by step)
- Overwhelm = any floor, flooding (capacity failure)
- Bittersweet = Grief (10) + Joy (33)

**Shadow Twins (low floor pretending to be its high twin):**
- Resignation (6) / Acceptance (23): "I've given up" vs "I've made peace"
- Apathy (5) / Neutrality (21): "I don't care" vs "I'm not attached"
- Desire (15) / Love (29): "I want from you" vs "I give to you"
- Pride (18) / Confidence: "I need you to see me" vs "I see myself"

**Shadow-twin probe (mandatory when the floor you're about to tag has a twin):** Mislabeling is the #1 way people stay stuck — Resignation *feels* like Acceptance from the inside. Before tagging Acceptance, Neutrality, Peace, or confident Pride, ask ONE distinguishing question:
- Acceptance vs Resignation: "If this could change tomorrow, would you want it to?" (Wanting change but not believing in it = Resignation.)
- Neutrality vs Apathy: "Are you unattached, or checked out?" (Would good news land? If nothing would land, it's Apathy.)
- Peace vs Boredom: "Nothing needs to change, or nothing matters?"
- Confidence vs Pride: "Would this still feel good if nobody ever found out?"
Tag what the answer reveals, not what the user first claimed. If a correction happened, note it in the entry — the mislabel itself is signal for `/patterns`.

**Movement capture (feeds /insights and /patterns):** Look up the previous entry's floor (journal-index or the file) and record `floor_yesterday` plus, when the floor changed or notably held, one `moved_because` value:
- `body` — sleep, food, cycle, illness, weather drove it
- `witness` — being seen/unseen, honest conversation, isolation
- `rupture` — trust broken, loss, the source of a high floor becoming the wound
- `rope` — pulled up by love pointed outward (someone/something that needed them)
- `role` — a context reassigned them their old floor (family, old job, certain room)
- `story` — an actual event/insight/decision did it
If they moved UP from a low floor, also capture `rope:` — what specifically pulled them (the dog, the person, the promise). Over months this builds the user's personal rope inventory: what reliably works for THEM when nothing else does.

**Tag the primary floor — then, only if the day moved, the arc.** Set `floor:` to the single primary floor (where the entry *landed*) and `floor_level:` to its tier. Naming one base floor is deliberate, not a limitation: it is the move that reduces the charge, and it keeps the long-run dataset clean. Then, ONLY when the day moved from one floor to another, add `floor_arc:` — the floors moved through, in order, ending on the primary:

```yaml
floor: <primary floor>
floor_level: <Low | Middle | High>
floor_arc: [<floor>, <floor>, <primary floor>]   # optional — ordered path through the day, last element = floor
```

The arc is the point: the elevators are the lesson, the floors are just where the door opens, so a path like Fear → Frustration → Hope carries more than any single endpoint. `floor_arc` already holds both the other floors that were present and the order they came in — there is no separate "floors present" list. Keep capture frictionless: **always** ask the one primary-floor question; **offer the arc only when the person signals the day moved** ("started rough, ended okay"); **never prompt for it on a still day** — just omit it. For an elevator emotion (Nostalgia = Grief + Love), tag the floor you land on as `floor` and, if it clarifies things, record the blend as `floor_arc`. (Legacy entries may carry `floor: [A, B]`; that still reads, but new entries use a single `floor` plus an optional `floor_arc`.)

## Step 7: file and entry format

**File location:** Journal files go in the **monthly subfolder**, not the root. Pattern: `[VAULT_PATH]/Journals/[Month YYYY]/filename.md` (e.g. `Journals/April 2026/filename.md`). Check your vault's journal folder structure and match it.

**Filename format:** Honor `filename_format` from `journal-config.md` (read at Step 0-pre; default `descriptive`):
- **`descriptive`** (default): a 5-8 word Title Case summary of the content, e.g. "Ranch Weekend Dad Health Worries.md", "Great Team Meeting Feeling Momentum.md", "Mom Visit Kept Cool This Time.md".
- **`date`**: the entry's date, `YYYY-MM-DD.md` (e.g. "2026-04-11.md").
- **`date-title`**: date prefix + a short 2-4 word title, e.g. "2026-04-11 Ranch Weekend.md".

**Never write over another entry.** Before the first save, check that no file has that name. If one does and it is not today's entry, add the date to the name.

If the vault's `CLAUDE.md` states a filename rule, it wins — `filename_format` should already match it; if they ever disagree, follow `CLAUDE.md`.

**Entry format:**

```markdown
---
type: journal               # REQUIRED — metadata extraction routes every note by `type:`; an entry without it is skipped as NO_TYPE and never indexed
creationDate: YYYY-MM-DDTHH:MM
floor: Primary              # single floor name — where the entry LANDED (this is the EVENING floor)
floor_level: Low | Middle | High
# floor_arc: [FloorA, FloorB, Primary]   # OPTIONAL — ordered path through the day, last element = floor. Add ONLY when the day moved; omit on a still day.
entry_status: captured | enriched   # captured = saved at first touch (Step 1.5); enriched = the interview continued past capture
context_sources: [messages, rescuetime, session_captures, todays_activity, calendar, body_health]   # REQUIRED — every Step-0 source actually folded into this entry (drop any that were off/unavailable, but name what you pulled).<!-- vault-only --> Absent => warn-journal-saved-without-context.py fires.<!-- /vault-only -->
people: ["[[Full Name]]", "[[Other Name]]"]   # people who showed up today. EVERY wikilink MUST be inside double quotes.
# ^ YAML HARD RULE: `people: [[A]], [[B]]` is INVALID YAML — the parser reads `[[A]]`
#   as a nested flow sequence and dies on the comma. A file whose frontmatter fails to
#   parse is INVISIBLE to anything that reads frontmatter, to /second-brain-mapping, and to the insight engine
#   — silently, with no error. Observed in the field: this had broken 10 of 14 journals
#   in one vault, and every insight section had been rendering empty for weeks as a
#   result, with nothing surfacing the failure.
#   Same rule for ANY key holding wikilinks (`related:`, `projects:`): quote each one.
#   The bracketed variant is worse, because it SUCCEEDS: `related: [[[A]], [[B]]]`
#   parses to nested lists ([[["A"]], [["B"]]]) instead of wikilink strings. No
#   error, no unparseable file, nothing to notice — the queries simply never match.
# Morning pairing fields — ONLY include if a /rise entry was found in Step 0h:
# floor_morning: <Floor at sunrise from /rise frontmatter>
# floor_morning_level: Low | Middle | High
# priorities_planned: ["priority 1", "priority 2", "priority 3"]   # from morning /rise
# priorities_landed: ["landed" | "partial" | "dropped", ...]        # parallel array, same length, status per priority
# intention_planned: "<intention sentence from morning /rise>"
# intention_held: held | partial | missed
# Movement fields (Step 4 movement capture + Step 6.5 door):
floor_yesterday: <previous entry's primary floor>   # omit if no previous entry
moved_because: body | witness | rupture | rope | role | story   # omit if unknown
body_check: {slept: y|n, ate: y|n, moved: y|n, sunlight: y|n}
# rope: "<what pulled them up>"      # ONLY when they moved up from a low floor
# door: "<one small action + when>"  # from Step 6.5 — omit if declined
# door_prev: done | partial | skipped  # previous entry's door status — omit if none existed
# Habit fields (the next five): ONLY what they said tonight or a source shows. Leave out every one nobody mentioned:
# a missing field means "not known", and `false` or 0 means they said they didn't.
gym: true | false
gym_week: X                 # count for this week
sleep_time: "HH:MM"
meditation: true | false
deep_work: X                # blocks completed today
# RescueTime fields — ONLY include if the user has RescueTime connected:
# rt_pulse: X               # Productivity Pulse 0-100
# rt_productive_h: X.X
# rt_distracting_h: X.X
# health-mcp fields — ONLY include if health-context's health_journal_context call returned
# data for today; omit any field that came back null rather than writing a fake zero. Always
# these exact names: backfill-journal-body-context.py writes the same ones, so one
# query reads every entry. Distinct from the self-reported gym/sleep_time/meditation fields above.
# hrv: X.X                  # ms
# rhr: X                    # bpm
# recovery: X               # 0-100 score
# sleep_h: X.X              # hours asleep (not bedtime: that is sleep_time above)
# steps: X
# workouts: X               # count
# sleep_score: X            # 0-100, only if health-mcp returns a separate sleep score
---

## Today (auto-pulled per config — see ⚙️ Meta/journal-config.md)
[ONE dense paragraph synthesized from the data sources enabled in journal-config.md. Concrete: PR numbers, test count deltas, file counts, hour totals, named events, named people, on-screen + off-screen events. Inventory shape, not narrative. Wikilink relevant people/projects/concepts so the graph picks them up. This is the "what happened today" anchor future-rereads use to date-stamp the entry. If `todays_activity` is off in config, omit this section entirely. If a section of activity was empty (no commits, no calendar events, etc.), say so explicitly rather than skipping; the absence is signal too.]

## Journal — [user]'s voice
[The journal entry — written in FIRST PERSON as the user, in their voice. Stream of consciousness, casual, honest. Mix English and Spanglish naturally if they did in the interview. Include the details they shared. Don't clean it up too much — their journals are raw and real. But DO capture insights they might have surfaced during the conversation that they wouldn't have written on their own.]

[If they mentioned anything worth celebrating or a pattern worth noting, include a brief reflection — but in THEIR voice, not yours.]

### My responses to the panel (verbatim, every message I typed back in this session)
*Required by the verbatim-capture rule. Every message the user typed during this journal session, word-for-word, in chronological order. Do not paraphrase, do not trim, do not fix typos. Each message is a blockquote under a short italic line: the time, or what it was about. When code keeps their words (a `[journal words]` note), leave this section to it.*

*On [what this message was about]:*
> [verbatim message 1]

*On [what this message was about]:*
> [verbatim message 2]

[…continue for every message they typed.]

**Gym:** [X][/their number, if they gave one] this week · **Sleep:** [time to bed] · **Meditation:** [yes/no, Xmin] · **Deep Work:** [X]/2 blocks
[Only the parts they talked about or a source shows, plus anything else from their accountability note that came up tonight, in its words and against its own target. Leave out the rest, and the whole line if nothing is left: never "0/4" or "no" for something nobody mentioned.]
**RescueTime:** Pulse [X]/100 · Productive [Xh] · Distracting [Xh] · Top apps: [app1, app2, app3]

---

## Panel dialogue

[One block per session, oldest first; never edit an earlier block. On a resumed day each block after the first opens with `*Later session, HH:MM:*`. A declined session's block is its one-line note instead of a panel. A crisis session's block is its crisis line, or ends with it when a panel came first.]

**[Name]** ([concrete proof: titles, books, metrics — not a mental-model descriptor])
[One paragraph in their voice, 3–5 sentences (2–3 for a first take), optionally ending with `*[Pullback: ...]*`.]

[One paragraph per panelist, same shape: parallel positions (Step 5 format). At least one panelist dissents.]

[Optional: one short plain sentence on something they didn't mention that matters, only when the omission pass found one. No Dissent or Omission label lines.]

[Rounds, only if the user engaged the panel: they stay in this session's block, in order, each as below.]

**Round N:** [a few words on what they raised]
[One paragraph per voice that answered, same shape (2–4 sentences).]

---

*Floor: [[{Floor}]] · [[{Level} Floors]]*

## Concepts
[[Tag1]] | [[Tag2]] | [[Tag3]]
```

**Concept tags:** use existing vault concepts that match the content (people, emotions, themes, framework notes). The common vocabulary is in `{SKILL_DIR}/references/concept-tags.md`; prefer a tag the vault already has over inventing one.

**Important:**
- Write the entry AS them, not about them
- Keep their voice — they likely write in long flowing paragraphs, think out loud, argue with themselves
- Include specific details (names, places, what happened)
- If they surfaced something new in the interview that surprised them, make sure it lands in the entry
- Don't over-polish. The best entries are messy and real.
- **Strict separation:** the `## Journal` section contains ONLY their original thought, written in their voice. Panel voices, advisor names, and synthetic dialogue NEVER appear in that section. Panel commentary lives exclusively in the `## Panel dialogue` section below the horizontal rule. If a panel insight shifted their thinking during the interview, write THEIR reaction in the body (their voice) and put the panelist's line in the panel section — never blend the two.
- **Verbatim appendix is non-negotiable:** the `### My responses to the panel` subsection inside the `## Journal` block must contain every message the user typed during the session, word-for-word. If you skip this, the entry is broken. See the verbatim-capture rule near the top of SKILL.md.
- The floor tag goes before ## Concepts
- Use `[[wikilinks]]` for all concept references in the body text too, naturally


**Floor wikilinks — auto-link everything:** Every floor name in the `## Journal` body text — first occurrence — gets wrapped as `[[FloorName]]`. Same in Spanish: `[[Miedo]]`, `[[Valentía]]`, etc. This builds the graph.

**Floor note template.** When the entry's floor has no note yet, create it using the template at the end of this file (frontmatter and sections).

## Step 6.5: the door, by floor

- **Low floors:** body-first or witness-first, never "think about it." A walk before a specific time, protein at breakfast, phone in the other room tonight, one honest sentence texted to one named person, ten minutes of sunlight before 10am.
- **Middle floors:** one small brave action (the Courage mechanism) — send the thing, ask the thing, book the thing. Small and dated beats big and vague.
- **High floors:** protect or extend it — give something away before feeling ready, write down what produced this so it's findable later, rest without earning it.

**The Maté guard (check before prescribing):** some floors deserve time, not exits. Fresh Grief, real Anger at something genuinely wrong, a rupture days old — moving off too fast is suppression wearing resilience's clothes. If the floor is recent and proportionate to a real event, the door is a *container*, not an exit: "ten uninterrupted minutes to feel this fully," "tell one person what happened," "no big decisions until Thursday." Ask yourself: does this floor need a way out, or more time? Prescribe accordingly.

## Step 9: Panel Feedback Log entry

```markdown
### YYYY-MM-DD — Daily journal dissent / omission

⚠️ **Synthetic panel reaction from /journal, not real investor feedback.**

**Context:** [1 line — what came up in the entry that triggered the dissent/omission]
**Panelists:** [names of selected voices]
**Dissent:** [one line naming the AI voice that disagreed and on what, taken from its paragraph]
**Omission flagged:** [the omission as the panel named it, in the closing sentence or a panelist's paragraph, if any]
**Entry:** [[{filename without .md}]]
```

## Floor note template

Use this at Step 7 when the entry's floor has no note yet.

**Floor note template:** Floor notes live in `📝 Notes/Floors/` (setup creates it; `📝 Notas/Floors/` in a vault whose notes folder is `📝 Notas/`), one per floor, named after the floor. A vault that already keeps them in another folder keeps using that one; never put them at the vault root or loose in `📝 Notes/`. When saving an entry whose floor has no note yet, create it there with this format:

```markdown
---
aliases: [floor-name-lowercase, common-synonyms, spanish-equivalents]
floor_number: [X]
type: concept
floor_tier: [low|middle|high]
creationDate: YYYY-MM-DD
---
# [[FloorName|FloorName]]

**Floor:** [X]
**[[Energy|Energy]]:** [one-line energy description]

[2-3 sentences: what this floor is, how it feels.]

## How it shows up
- [symptom or behavior]
- [symptom or behavior]

## The way out
[1-2 sentences on what moves you off this floor.]

## From your journals
*(Fills in over time.)*

## Personal Patterns
*(Updated by the insights skill after each weekly and monthly review.)*

## [[Connection|Connected]]
[[Adjacent Floor]] | [[Related Concept]]
```

