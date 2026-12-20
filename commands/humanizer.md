---
description: "Strip AI-isms from external prose and rewrite in your actual voice"
---

The user typed `/humanizer`. The humanizer skill is installed from its own repo into `~/.claude/skills/humanizer/`. Read `~/.claude/skills/humanizer/SKILL.md` with the Read tool and follow it, using whatever the user typed after `/humanizer` as the text or file to work on. Do not call the Skill tool for `humanizer` from here: when the skill is not loaded, the Skill tool finds only this command and hands you this same text again.

If that file does not exist, tell the user the humanizer skill is not installed and suggest running `bash ~/.claude/skills/ai-brain-starter/bootstrap.sh` to install it.
