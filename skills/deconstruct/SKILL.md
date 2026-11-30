---
name: deconstruct
description: 'Use before fixing anything: a bug, an error, a failing check, a regression, "it''s broken", "it doesn''t work", "fix this", or a problem that came back after an earlier fix. Run problem mode on the PROBLEM before any code. Also use when a decision or strategy rests on unexamined convention ("that''s how it''s done", "best practice", "everyone does it this way", copying a competitor), on a pricing model, business model, roadmap, hiring process or career path the user can''t justify from scratch, on any high-stakes decision before commit, or when the user types /deconstruct or asks to question assumptions or reason from first principles.'
trigger: /deconstruct
---

# Deconstruct

Find what is actually true, drop what is only assumed, and act from what is left.

Three modes:

| Mode | Use for | Output |
|---|---|---|
| **Problem** | Anything to fix: a bug, an error, a red check, a regression, a repeat | A short block, posted where the work is tracked, before any code |
| **Fast** | Everyday decisions, auto-offers on `stakes: high` | Phases 1 + 4 below |
| **Full** | Pricing, business model, career, hiring, strategy pivots | Phases 1 to 4 below |

Pick the mode from the request. Something is broken or wrong → Problem. A choice to make → Fast or Full.

---

## Problem mode

Deconstruct the **problem**, not the fix. The report, the ticket and your first guess all carry a diagnosis. Treat it as a hypothesis to test, not a fact to build on.

Answer each question in one or two lines. Check the code, the logs, the data or the live app for each answer; don't answer from memory.

1. **Symptom.** What the person saw, in their words. Not your diagnosis.
2. **Expected vs actual.** What should happen, and who said so: a recorded decision, a spec, the person, or only you.
3. **Is it a bug at all?** Check the expected behavior against past decisions and designs. If the system does what was decided, it is not a bug: stop, say so, and hand the open question (keep it, or change the design) to whoever owns that decision. No code. This is a good outcome, not a failed run.
4. **Reproduce or measure.** Make it happen, or count how often it happens. If you can't reproduce it, say so and don't fix a guess.
5. **Test the load-bearing assumption.** Name the one belief the proposed fix depends on (often the ticket's "likely cause"), and check it. Many reports name the wrong cause.
6. **Cause, not symptom.** Ask why until you reach something in the code, config or data you can point to. Say what it is **not**, too, when a plausible cause turned out false.
7. **Seen before?** Search closed tickets, merged PRs and the git log for the same symptom or the same cause. If an earlier fix didn't hold, say why it didn't. Look for siblings: other places with the same cause.
8. **Remove instead?** Can the broken thing be deleted rather than repaired? If not, say what it is still needed for.
9. **Smallest fix.** The least change that removes the cause. Name its cost or trade-off in one line.
10. **How a person confirms it.** One line: who does what in the real product, and what they see.

### Output

Post this block where the work is tracked (the ticket, the issue, the task) before writing code. Keep it under 12 lines. Skip a line only when it truly doesn't apply.

```
Deconstruct (YYYY-MM-DD)
- Symptom: <their words>
- Bug? <yes / no: works as decided in X. Owner decides: keep it or change the design>
- Reproduced: <how, or what was measured / could not reproduce: what was tried>
- Cause: <the cause> (not: <the plausible cause that turned out false>)
- Seen before: <earlier ticket or PR and why its fix didn't hold / none found in closed tickets and PRs>. Siblings: <other places with this cause / none>
- Remove instead? <yes: what / no: still needed for X>
- Fix: <smallest change>. Trade-off: <one line>
- Done when: <person> does <X> and sees <Y>
```

If the answer to "Bug?" is no, the block ends there with what the owner has to decide.

A tiny, obvious fix (a typo, a wrong label) still gets one line: `Deconstruct: <symptom>; cause is <X>, nothing behind it.`

### What problem mode is not

- Not the fix's design. "Which of three architectures?" comes after the cause is known.
- Not A/B/C approaches, first-principles lists or long essays. If the block runs past 12 lines, cut.
- Not a replacement for debugging. It decides **what** to fix; debugging finds **where**.

---

## Decision modes (Fast and Full)

When invoked with `/deconstruct` and no context, ask:

> "Describe the problem, decision, or situation. Tell me what you know is true and what you believe is true."

If it's too vague, ask one or two questions. Don't guess.

### Phase 1: Surface the assumptions

List the assumptions in how the user framed it. For each:
- State it in one sentence.
- Name its origin: **convention** (industry habit), **imitation** (competitors do it), **precedent** (it worked before), **fear** (we'd lose X), or **unexamined default**.
- Rate how load-bearing it is: if false, would the problem change shape? High / Medium / Low.

Order by load-bearing, High first. Focus on assumptions the user can't see. Don't invent any to fill space; if the framing is sound, say so.

**Fear flag:** after any fear-origin assumption, add: *"This one isn't an analysis problem. It's a journal entry. What are you actually afraid of?"*

**Constraints:** list real constraints (money, time, people, physics, legal) apart from perceived ones (things that feel fixed but could change). Most hidden assumptions live in that gap.

### Phase 2: First principles (Full only)

What is left that is true without convention or prior strategy? Keep a statement only if it is:
1. true even if every competitor disappeared tomorrow,
2. true even if the user had never tried any prior approach, and
3. statable without any industry norm or "best practice".

Aim for 3 to 7. One or two is fine. Don't pad.

### Phase 3: Rebuild (Full only)

From the principles alone, build three approaches: **A** fastest, **B** largest long-term impact, **C** simplest. For each, show the chain from principles to action. No references to what competitors do.

### Phase 4: The high-leverage move

The one action that first-principles thinking reveals and convention hides, with outsized impact for its cost, startable within two weeks:
- **What to do** (one sentence)
- **Why convention hides it** (one sentence)
- **First step this week**

If two candidates tie, give both and the honest trade-off.

### Saving

After the user is satisfied:
- Led to a decision → a decision file per the vault's template, with `deconstruct: true` in frontmatter and the principles in "Why". (The weekly review in `insights` checks high-stakes decisions for this flag.)
- Surfaced a new concept → a concept note.
- Exploratory → a note with frontmatter `type: deconstruction`, `topic:`, `mode: fast | full`, and the phase outputs as sections.

---

## Auto-triggers (optional)

- **High-stakes decisions:** when a decision is logged with `stakes: high`, offer: "This is high-stakes. Want me to deconstruct it before you commit?" Yes → Fast mode. Enable with `deconstruct_auto: true` in the decision template's frontmatter.
- **Advisory panel:** on convention language ("that's how it's done", "best practice"), one panel voice names 1 or 2 hidden assumptions and asks: "Is that actually true for you, or is it convention?"

## Rules

- Plain, direct prose. No filler, no "it depends" without saying on what.
- Cite sources for facts. Never fabricate.
- If the framing is already sound, say so. Don't manufacture problems to justify the method.
- Full mode is heavy. Don't use it on small decisions.
