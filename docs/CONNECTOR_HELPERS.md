# Connectors that start only when a task needs them

Some connectors (WhatsApp, iMessage, Slack and others) run a small program on your computer. Claude Code starts every one of those programs at the beginning of every conversation, whether you use them or not. In one measurement over two weeks, 88% of conversations used no connector at all, and twelve open conversations were running 75 connector programs, about 660 MB.

`scripts/connector-helpers.py` fixes that for the connectors it has been checked with. It moves each one into a **helper**: a small file in `~/.claude/agents/`. Claude hands a task to the helper only when the task needs that connector. The program starts when the helper starts and stops when the helper finishes. Your main conversation carries neither the program nor its tools.

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py plan
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py apply
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py restore --all
```

- `plan` says what would move and why each of the others stays. It changes nothing.
- `apply` moves them. Before each move, the connector's entry is saved in `~/.claude/connector-helpers-backup/` (only you can read it). `apply --dry-run` shows what it would do; `apply --only whatsapp,slack` moves just those.
- `restore NAME` or `restore --all` puts connectors back exactly as they were and removes only the helper files this script made.

Nothing is moved unless you run `apply`. The script never edits `~/.claude.json` itself: it asks Claude Code to remove or add each connector, then checks the list.

## What moves, and what stays

| Moves | Stays |
|---|---|
| WhatsApp, iMessage and Slack connectors that run a program on your computer | Cloud connectors (anything with a web address: Granola, Google, Gmail and so on). They run nothing on your computer. |
| Any other program-based connector you name with `apply --only NAME` (you decide) | A connector whose settings hold a key. Keep the key in an environment variable the program reads, take it out of the connector's settings, and run `plan` again. |
| | A connector you want in every conversation (a notes bridge, a browser): it is not on the list, so it stays unless you name it. |
| | Connectors in a project's own `.mcp.json`, and a helper file you wrote yourself (it is never overwritten). |

## Keys and `${NAME}`

A helper file is a plain file, so it never holds a key. Claude Code does not fill in `${NAME}` inside a helper's connector settings (the program would receive the literal text). It does give the helper's program the environment Claude Code itself runs in. So a setting that is only `NAME: "${NAME}"` is left out of the helper file, and the program reads `NAME` from the environment exactly as before. A connector with any other `${...}` reference stays where it is.

## What to know

- **Claude has to hand over the task.** The helper's description says when ("use for anything that needs the person's WhatsApp"). If Claude answers without handing over, say "use the WhatsApp helper".
- **Apps and scripts that start Claude Code in strict MCP mode** (`--strict-mcp-config`) do not start helper connectors, and a moved connector is no longer in the list those apps read. If you use such an app, `restore` the connector.
- **Helpers that come from a plugin** ignore connector settings, and managed settings that deny a connector skip it.
- **Your hooks still fire.** A hook on `mcp__whatsapp__*` tools runs when the helper calls them (the WhatsApp auto-export hook keeps working).
- **Measured on Claude Code 2.1.337 and 2.1.353, macOS and Linux.** On Windows the script changes nothing yet.
- A connector that needs a browser sign-in inside the helper is not documented by Claude Code. The ones moved by default do not need it.
