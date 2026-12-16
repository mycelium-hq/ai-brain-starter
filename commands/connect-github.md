---
description: "Connect your GitHub account with a few clicks in the browser, no typing in the Terminal"
---

The user typed `/connect-github` (or asked to connect GitHub, sign in to GitHub, or run `gh auth login`). Connect their GitHub account for them. They never type in a terminal: you run everything, they only click in the browser.

Talk to them in their language, one plain sentence per step, no technical words. Pass `--lang es` (Mac) or `-Lang es` (Windows) when they write in Spanish, `en` otherwise.

The script is in the starter's folder:

- Mac or Linux: `bash ~/.claude/skills/ai-brain-starter/scripts/connect-github.sh <step> --lang <en|es>`
- Windows, from the Bash tool (Git Bash): `powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME/.claude/skills/ai-brain-starter/scripts/connect-github.ps1" <step> -Lang <en|es>`
- Windows, from PowerShell: `powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\.claude\skills\ai-brain-starter\scripts\connect-github.ps1" <step> -Lang <en|es>`

Steps:

1. Run `start` with a 10-minute timeout (`timeout: 600000`), since installing the GitHub tool can take a few minutes (or `switch` if they said the connected account is the wrong one, or asked to connect a different account). It installs the GitHub tool if missing, copies a one-time code, opens the GitHub page in their browser, and returns at once.
   - If it says they are already connected, tell them which account and stop.
   - Otherwise tell them what it printed, in their words: the page that opened, paste the code (it is already copied), click Continue, then the green Authorize button. Tell them the code too, in case the paste does not work. Say: if the page shows someone else's GitHub account, click the picture at the top right, sign out, sign in with theirs, and paste the code again.
2. Right after, run `wait` with a 10-minute timeout (`timeout: 600000`). It finishes as soon as they click Authorize.
   - Exit 0: tell them which GitHub account is now connected, and ask if that is theirs. If not, start again with `switch`.
   - Exit 4 (still waiting): ask if they finished in the browser, then run `wait` again.
   - Exit 1: say what it printed (for example, the code expired) and offer to start again.

Never ask them to open Terminal, type a command, or press Enter. To only check which account is connected, run `status`.
