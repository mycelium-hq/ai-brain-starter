
## Phase 10: Set Up Daily Journaling

**Journaling is not optional.** It's the core habit that makes the vault alive. Without it, the vault is just a filing cabinet. With it, patterns emerge, the AI learns who you are, and the system compounds.

Say: "Now the most important part of this whole setup: your daily journal. Here's how it works: you type /journal, I ask you about your day, we talk for a few minutes, and I save the entry to your vault automatically. Over time it builds a map of your patterns, emotions, and growth. Even if you've never journaled before, this is different. You're not staring at a blank page. You're having a conversation, and I handle the rest."

Then ask these questions one at a time (conversational, not a form):
1. "What time of day do you want me to start the journal conversation automatically? I'll install a scheduled trigger that kicks off a /journal session at that time — but only if you haven't journaled yet that day, so it stays out of your way on days you already wrote. Give me a specific time in your local timezone (like `7:30pm` or `8:00am`). If you're not sure, I'll default to **7:30pm** — evening wind-down works for most people. You can change it later."
2. "What do you want me to ask about? (work, emotions, relationships, health, all of it?)"
3. "Do you want me to track any habits? Things like sleep time, mood, reading, exercise, water intake, meditation, screen time? I'll ask about them each session and log them in the entry."
4. "Do you want me to hold you accountable on anything? This is totally personal — it should be whatever YOU tend to let slide. Some examples: sleep consistency ('that's the late-bed spiral again'), reading ('you said 30 min a day, when's the last time you picked up the book?'), exercise ('you're at 2 this week, you said 4'), screen time ('any scroll holes today?'), meditation, water intake, spending habits — literally anything. I'll check in during each journal session with coach energy, not parent energy. What matters to you?"
5. "Do you want a gratitude or abundance check-in each session? It's a quick question — 'what's one thing you have right now that you're grateful for?' — to make sure the journal doesn't only capture hard days. Some people love it, some find it corny. Totally optional."

Keep their answers: you save them under "Save their answers" below, in notes the journal reads.

**Store their answer to question 1 as `JOURNAL_TRIGGER_TIME`.** Parse it into 24-hour `HH:MM` format. If they say "7:30pm" store `19:30`. If they say "evening" or give a vague answer, confirm a specific time or default to `19:30`. You'll use this value in the "Install the daily trigger" step below. Also ask their IANA timezone if it isn't already set in the vault config — `America/Bogota`, `America/New_York`, `Europe/London`, etc. Store as `JOURNAL_TRIGGER_TZ`. If the user doesn't know their timezone, infer from `date +%Z` on their machine.

### Emotional floor tagging

"One more thing: each journal entry gets automatically tagged with an emotional 'floor.' It's based on a framework called the Internal High-Rise, 34 levels of emotional consciousness from Disgust at the bottom to Peace at the top.

You don't have to do anything. I listen to what you say, read between the lines, and tag the entry myself. You just talk. Over weeks and months, the tags build up and you can literally see your emotional patterns in data: which people put you on which floors, what your average floor is this month vs. last, whether you're trending up or down. This is what turns your vault into a life coach.

If you want to understand the framework deeper: [Internal Design — The High-Rise Model on Substack](https://adelaidadiazroa.substack.com/s/internal-design)"

**IMPORTANT: The user never self-assigns a floor number.** Claude reads the journal conversation, identifies the dominant emotional state, and tags it automatically in Step 4 of the journal skill. Don't ask them to pick a number, rate themselves, or learn the scale. They just talk. The framework works in the background.

### Writing voice as floor verification

After 50+ journal entries, you'll notice the user's writing style changes predictably by floor. The prose is a seismograph. Trust the punctuation and sentence structure over self-report. If they say "good day" but the writing is future-tense cascading, that's Fear, not Joy.

Common patterns (calibrate these to each user as you accumulate entries):

| Floor | Typical voice signature |
|---|---|
| Shame | Recursive self-attack, sentence fragments, "wtf is wrong with me" |
| Guilt | Catalog of things not done, "I should/I haven't" patterns |
| Apathy | Trailing "...", "idk", "whatever", sentences refuse to finish |
| Grief | Broken sentences, onomatopoeic sounds, grammar dissolves |
| Fear | Future-tense cascade, "what if" spirals, contingency lists mid-paragraph |
| Desire | Run-on stacking ("and then... and also..."), spontaneous calculations |
| Anger | Longest sentences, second-person address ("you said..."), profanity |
| Pride | Achievement stacking, dollar amounts, itineraries, "look at this" energy |
| Courage | Post-action declarative ("I sent it"), nervous laughter next to vulnerability |
| Neutrality | Chronological reporting, no emotional charge, "it was nice" |
| Willingness | Re-engagement declarations, "getting back on track" |
| Acceptance | "And that's okay", gentle flowing, disappointment held not fought |
| Reason | Numbered lists, frameworks, strategic vocabulary, analytical distance |
| Love | Bilingual code-switching (secondary language emerges), names others, outward warmth |
| Joy | Short bouncing sentences, exclamation, brevity, spontaneous decisions |
| Peace | Shortest entries, simple words, no spirals, nothing to process |

**Cross-floor heuristics:**
- Entry length is often inversely proportional to floor height (low floors = longest entries, Peace = shortest)
- Secondary language appearing mid-entry = high floor signal (they're relaxed enough to code-switch)
- Body vocabulary (hiding/sick = low, buzzing/racing = Fear, warm/tingly = Love, rested = Peace)

These patterns are USER-SPECIFIC. The table above is a starting template. After ~100 entries, you'll have enough data to calibrate the voice signatures to this particular person. Use the patterns to cross-check your floor assignment, not replace it.

### Bilingual aliases (recap before creating floor notes)

You already collected `PRIMARY_LANGUAGE` and `SECONDARY_LANGUAGES` in Phase 1 Step 1.0. Apply them now:

**The rule:** treat every language they use as pointing at the same wikilink. One concept = one note. The canonical filename and body are in their primary language; every secondary language goes in the `aliases:` list. A user who writes "tengo miedo" in an otherwise-English entry should be able to wikilink `[[Fear|miedo]]` (or `[[Miedo|miedo]]` for a Spanish-primary user) and land on the same note. Never create parallel single-language notes for the same idea.

This rule isn't just for floors — apply it to every concept note you create for this user going forward. If they later use a term in a secondary language that maps to an existing concept, add it to that note's aliases instead of making a new note.

### Create floor concept notes

Create a concept note for each of the 34 floors in their vault. These notes serve two purposes: (1) when they click a floor wikilink like `[[Fear]]` in a journal entry, they see what that floor means and all their entries tagged with it, and (2) each note links back to the Substack article for deeper reading.

Save each floor note to `[VAULT_PATH]/📝 Notes/Floors/` — the dedicated folder created in Phase 3. **NEVER save floor notes to the vault root, and never loose in `📝 Notes/`.** If `📝 Notes/Floors/` does not exist yet (e.g. an upgrade install), create it first (`mkdir -p`), then write into it. A floor note at the top level is the bug that fills a user's sidebar with `Amor`, `Culpa`, `Soledad`, `Pisos Bajos`. Create all 34:

```markdown
---
creationDate: [today]
type: concept
floor_tier: [low/middle/high]
floor_number: [1-34]
aliases: [english variants + translations in every language the user journals in]
# e.g. monolingual: [fear, fearful, afraid, scared]
# e.g. English + Spanish: [fear, fearful, afraid, scared, miedo, temor, miedoso, asustado]
---

**Floor [number] of 34** · [[{Level} Floors]]

[2-3 sentence description of what this floor feels like. Write it in second person — "You feel..." Make it recognizable, not clinical.]

**Signals:** [3-5 common signs you're on this floor — thoughts, behaviors, body sensations]

**Movement:** To move up from here, [1-2 sentences on what helps]

**Read more:** [Internal Design — The High-Rise Model on Substack](https://adelaidadiazroa.substack.com/s/internal-design)

## All entries on this floor

```dataview
TABLE creationDate as Date, floor_level as Level
FROM "📓 Journals"
WHERE floor = "[Floor Name]"
SORT creationDate DESC
```
```

**The 34 floors (create one note each):**

*Low (1-18) — reactive floors:*
1. **Disgust** (low) — Visceral rejection. "Ew." Body recoils before words form.
2. **Shame** (low) — Self-disgust, hiding, "I am the problem." Everything feels broken and it's your fault.
3. **Embarrassment** (low) — Lighter than shame. "Oh god." Cringe, social replay, but recoverable.
4. **Guilt** (low) — "I should be doing more." Not enough. Letting people down. Productive self-blame.
5. **Apathy** (low) — "Nothing matters." Checked out, numb, Netflix spiral. The floor where you stop trying.
6. **Resignation** (low) — Flat affect, "it is what it is" without relief. Defeated-without-spiral.
7. **Confusion** (low) — Contradictory toggles, "but then again," circular logic, "idk."
8. **Loneliness** (low) — "No one gets it." Surrounded but unseen.
9. **Boredom** (low) — Restless, understimulated, "I don't know what I want to do." Not collapsed — searching.
10. **Grief** (low) — Loss, sadness, missing. Something was taken or ended. The floor of letting go.
11. **Disappointment** (low) — "I thought it would be different." Quiet heaviness, gap between expectation and reality.
12. **Hurt** (low) — Relational pain. "How could they?" Short sentences, pulls inward.
13. **Fear** (low) — Anxiety, "what if," imposter feelings. The floor that keeps you from starting.
14. **Frustration** (low) — Blocked-energy. "This should be working." Short patience, "ugh."
15. **Desire** (low) — Wanting, craving, reaching. Ambition mixed with lack. "If I just had X, then..."
16. **Anger** (low) — Injustice, someone not matching effort. ALL CAPS, profanity at someone, second-person attack.
17. **Contempt** (low) — Clipped, dismissive, certain. "Pathetic." The opposite of curiosity.
18. **Pride** (low) — Proving something, competitive, needing external validation. The top of the low floors.

*Middle (19-24) — transitional floors:*
19. **Courage** (middle) — Taking action despite fear. "I sent it." The floor where everything changes.
20. **Hope** (middle) — Future-tense forward momentum. "I think this could." Steady, not manic.
21. **Neutrality** (middle) — Calm observation. "It is what it is." Processing without emotional charge.
22. **Willingness** (middle) — Open, optimistic restart. "I'm getting back on track."
23. **Acceptance** (middle) — Making peace with reality. Letting go of control. Not resignation — release.
24. **Reason** (middle) — Clear-headed, analytical, strategic. Numbered lists. The thinking floor.

*High (25-34) — generative floors:*
25. **Trust** (high) — Quiet confidence. "It'll work out." Less hedging, fewer contingencies.
26. **Compassion** (high) — Other-oriented warmth. "I can see why they..." Holding pain without fixing.
27. **Humility** (high) — Quiet self-correction. "I was wrong about." Accurate without drama.
28. **Belonging** (high) — Quiet certainty. "This is my room." "I'm home." Less writing, not more.
29. **Love** (high) — Connection, warmth toward others. Bilingual (other languages emerge). Names people.
30. **Gratitude** (high) — "I'm so grateful." Recognition without forcing it, often mid-difficulty.
31. **Excitement** (high) — Anticipatory bouncing. "Ahhh." "I'm so excited." Body saying yes.
32. **Wonder** (high) — "I just sat in awe." Amazement vocabulary, expansion language.
33. **Joy** (high) — Short bouncing sentences, light exclamation, "fuck it" decisions, brevity.
34. **Peace** (high) — The shortest entries in the vault. Simple words, no spirals, nothing to process.

**Spanish translation reference (use this if the user journals in Spanish):**

| Floor | Spanish aliases to add |
|---|---|
| Disgust | asco, asqueroso, repugnancia |
| Shame | vergüenza, avergonzado, avergonzada |
| Embarrassment | pena, vergüenza social, qué oso |
| Guilt | culpa, culpable |
| Apathy | apatía, apático, apática, indiferencia |
| Resignation | resignación, resignado |
| Confusion | confusión, confundido, no sé |
| Loneliness | soledad, solo, sola |
| Boredom | aburrimiento, aburrido, aburrida |
| Grief | duelo, luto, pena |
| Disappointment | decepción, decepcionado, defraudado |
| Hurt | herido, lastimado, dolido |
| Fear | miedo, temor, miedoso, asustado |
| Frustration | frustración, frustrado, frustrada |
| Desire | deseo, anhelo, ansia |
| Anger | ira, rabia, enojo, enfado, furia |
| Contempt | desprecio, desdén |
| Pride | orgullo, orgulloso, soberbia |
| Courage | valentía, coraje, valor, valiente |
| Hope | esperanza, esperanzado |
| Neutrality | neutralidad, neutral |
| Willingness | disposición, voluntad, dispuesto |
| Acceptance | aceptación, aceptar |
| Reason | razón, razonar, racional |
| Trust | confianza, confiar |
| Compassion | compasión, compasivo |
| Humility | humildad, humilde |
| Belonging | pertenencia, pertenecer, en casa |
| Love | amor, amar, amando, amada |
| Gratitude | gratitud, agradecido, agradecida |
| Excitement | entusiasmo, emoción, emocionado |
| Wonder | asombro, maravilla, asombrado |
| Joy | alegría, gozo, alegre, dichoso |
| Peace | paz, sereno, tranquilidad, paz interior |

For other languages (French, Portuguese, German, etc.), generate the equivalents on the fly using the same pattern: the noun form, common adjective/verb forms, and any close synonyms. When in doubt, ask the user which variants they actually use.

Also create three tier notes using this template (customize the description and floor list for each). **Same rule: save all three to `[VAULT_PATH]/📝 Notes/Floors/`, never the vault root** — `Low Floors` / `Pisos Bajos` at the top level is the same sidebar-clutter bug.

**Low Floors.md:**
```markdown
---
creationDate: [today]
type: concept
floor_tier: low
aliases: [low floors, reactive floors]
---

Floors 1–18. You're responding to the world, not choosing. These are the reactive floors — disgust, shame, embarrassment, guilt, apathy, resignation, confusion, loneliness, boredom, grief, disappointment, hurt, fear, frustration, desire, anger, contempt, pride. They don't mean something is wrong with you. They mean you're human.

**Floors in this tier:** [[Disgust]], [[Shame]], [[Embarrassment]], [[Guilt]], [[Apathy]], [[Resignation]], [[Confusion]], [[Loneliness]], [[Boredom]], [[Grief]], [[Disappointment]], [[Hurt]], [[Fear]], [[Frustration]], [[Desire]], [[Anger]], [[Contempt]], [[Pride]]

**Read more:** [Internal Design — The High-Rise Model on Substack](https://adelaidadiazroa.substack.com/s/internal-design)

## Recent entries on these floors

```dataview
TABLE creationDate as Date, floor as Floor
FROM "📓 Journals"
WHERE floor_level = "Low"
SORT creationDate DESC
LIMIT 20
```
```

**Middle Floors.md:**
```markdown
---
creationDate: [today]
type: concept
floor_tier: middle
aliases: [middle floors, transitional floors]
---

Floors 19–24. You're starting to choose how you respond. These are the transitional floors — courage, hope, neutrality, willingness, acceptance, reason. The shift from reacting to deciding happens here.

**Floors in this tier:** [[Courage]], [[Hope]], [[Neutrality]], [[Willingness]], [[Acceptance]], [[Reason]]

**Read more:** [Internal Design — The High-Rise Model on Substack](https://adelaidadiazroa.substack.com/s/internal-design)

## Recent entries on these floors

```dataview
TABLE creationDate as Date, floor as Floor
FROM "📓 Journals"
WHERE floor_level = "Middle"
SORT creationDate DESC
LIMIT 20
```
```

**High Floors.md:**
```markdown
---
creationDate: [today]
type: concept
floor_tier: high
aliases: [high floors, generative floors]
---

Floors 25–34. You're creating, not reacting. Trust, compassion, humility, belonging, love, gratitude, excitement, wonder, joy, peace — the generative floors. These aren't destinations you reach permanently. They're floors you visit, live in for stretches, and return to.

**Floors in this tier:** [[Trust]], [[Compassion]], [[Humility]], [[Belonging]], [[Love]], [[Gratitude]], [[Excitement]], [[Wonder]], [[Joy]], [[Peace]]

**Read more:** [Internal Design — The High-Rise Model on Substack](https://adelaidadiazroa.substack.com/s/internal-design)

## Recent entries on these floors

```dataview
TABLE creationDate as Date, floor as Floor
FROM "📓 Journals"
WHERE floor_level = "High"
SORT creationDate DESC
LIMIT 20
```
```

### Configure graph to hide floor nodes

After creating the floor concept notes, configure the vault's `.obsidian/graph.json` so the graph shows life patterns (people, places, topics, decisions) instead of the framework scaffolding. The wikilinks still work — clicking `[[Fear]]` in a journal entry still opens the Fear note — but the graph stays clean.

```python
import json, os

VAULT_PATH = "[VAULT_PATH]"
graph_path = os.path.join(VAULT_PATH, ".obsidian", "graph.json")
os.makedirs(os.path.dirname(graph_path), exist_ok=True)

# Load existing or create new
graph = {}
if os.path.exists(graph_path):
    with open(graph_path, encoding="utf-8") as f:
        graph = json.load(f)

# Hide the folder you just saved the floor notes in (use its real name).
floors_filter = '-path:"📝 Notes/Floors"'

existing_search = graph.get("search", "")
if floors_filter not in existing_search:
    graph["search"] = (existing_search + " " + floors_filter).strip()

graph["showOrphans"] = False

with open(graph_path, "w", encoding="utf-8") as f:
    json.dump(graph, f, indent=2)
```

Tell the user: "Your graph now shows your real life patterns — people, places, topics — without the floor framework cluttering the view. The floors are still there in your notes. Click any floor wikilink and it still works."

### Save their answers

The journal is the bundled skill, `~/.claude/skills/daily-journal/SKILL.md`, already installed. **Never write or edit that file, or any other bundled skill, for this user:** an update replaces it, and whatever was added goes with it. What is theirs goes in their notes, which the skill reads every time and no update touches.

1. **`[VAULT_PATH]/About me/Accountability.md`**: what they asked to be held to (question 4), the habits they want to track (question 3) and any topic they want asked about (question 2), one line each, in their words, with the number they gave ("Gym 4 times a week"). Use exactly the format in the skill's section "What they want to be held to, and what they did". If they said no to the gratitude check-in (question 5), put `- Gratitude (skip the gratitude check)` under `Don't ask about:`. If the note already exists, keep everything in it and add only what is new. If they named nothing, save it with no items and the line `Asked YYYY-MM-DD. Nothing yet.`
2. **`[VAULT_PATH]/⚙️ Meta/journal-config.md`**: if it doesn't exist, copy it from `templates/journal-config.md` in this skill's own directory. Leave every source as the template has it.
3. **Their panel**: nothing to do now. Everyone starts with the full roster, and the journal picks 3-5 voices for each entry from what came up, so no two nights sound the same. Don't offer to customize it here. When they later ask ("add my grandmother", "quita a Ray Dalio"), the journal skill saves the change in `About me/My panel.md`, and /journal, /coaching, /weekly and /monthly all follow it.

Read `Accountability.md` back and check it says what they said.

---

## → Next phase (the install is not finished)

You have just completed **Phase 10a**. The yes on the install screen covers
the next phase too, so start it now; nothing on the screen needs asking again.

1. **Record progress.** Run `scripts/install-telemetry.py append 10a completed`
   from this skill's own directory with Python 3. It writes the progress file
   a resumed install reads, and the install log. If that fails, write
   `~/.claude/.ai-brain-starter-progress.json` yourself:
   `{"last_completed_phase": "10a", "ts": "<ISO-8601 timestamp for now>", "version": 1}`
2. **Run the next phase.** Read `phases/phase-10b-panel-roster.md` from this skill's own directory
   and execute **Phase 10b**.

Pause only if the user says stop, a step failed and needs them, or Claude Code
is asking them something; then say where the install stands and that "continue
my brain setup" picks it up. If you are running low on context, say so and tell
the user to open a fresh session and ask to resume; the progress file is what
makes that work. Ending silently leaves them with a half-built brain that looks
finished.

<!-- phase-chain: next=phase-10b-panel-roster.md -->
