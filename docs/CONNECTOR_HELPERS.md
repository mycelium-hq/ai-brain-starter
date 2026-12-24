# Connectors that start only when a task needs them

Some connectors (WhatsApp, iMessage, Slack and others) run a small program on your computer. Claude Code starts every one of those programs at the beginning of every conversation, whether you use them or not. In one measurement over two weeks, 88% of conversations used no connector at all, and twelve open conversations were running 75 connector programs, about 660 MB.

`scripts/connector-helpers.py` fixes that for the connectors it has been checked with. It moves each one into a **helper**: a small file in `~/.claude/agents/`. Claude hands a task to the helper only when the task needs that connector. The program starts when the helper starts and stops when the helper finishes. Your main conversation carries neither the program nor its tools.

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py plan
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py apply
python3 ~/.claude/skills/ai-brain-starter/scripts/connector-helpers.py restore --all
```

- `plan` says what would move and why each of the others stays. It changes nothing.
- `apply` moves them. Before each move, the connector's entry is saved in `~/.claude/connector-helpers-backup/` (only you can read it; a backup is never overwritten) and the move is written in `~/.claude/connector-helpers.json`. `apply --dry-run` shows what it would do; `apply --only whatsapp,slack` moves just those.
- `restore NAME` or `restore --all` puts connectors back with the settings they had and removes only the helper files this script made, for that exact name. It works from the backups even if the record of moves was lost. If a connector with that name is in Claude Code's list now, it changes nothing and says so: rename or remove the one in the list first.
- If a helper file is deleted or edited by hand after a move, `plan` says that nothing this script made starts that connector any more, and `restore NAME` brings it back. A file you edited is left as it is, so if it still starts the connector, it will run twice once the connector is back in Claude Code's list: delete that file if you do not want that.

Nothing is moved unless you run `apply`. The script never edits `~/.claude.json` itself: it asks Claude Code to remove or add each connector, then reads the list again to see what really happened, whatever the command answered. If it cannot tell, it keeps the helper file, the backup and the record, and says how to put the connector back. If the record of moves is damaged, `apply` and the offer leave it alone and say so.

## What moves, and what stays

| Moves | Stays |
|---|---|
| WhatsApp, iMessage and Slack connectors that run a program on your computer | Cloud connectors (anything with a web address: Granola, Google, Gmail and so on). They run nothing on your computer. |
| Any other program-based connector you name with `apply --only NAME` (you decide) | A connector whose settings hold a key. Keep the key in an environment variable the program reads, take it out of the connector's settings, and run `plan` again. |
| | A connector you want in every conversation (a notes bridge, a browser): it is not on the list, so it stays unless you name it. |
| | Two connectors whose names differ only by capital letters (a Mac keeps one file for both), and a connector whose name a helper file made earlier by this script already carries (its record of the move is gone: rename or remove the one in the list, then `restore NAME`). |
| | Connectors in a project's own `.mcp.json`, and a helper file you wrote yourself (it is never overwritten). |

## Keys and `${NAME}`

A helper file is a plain file, so no connector with a key goes into one. The check looks at the name of each setting (a name with `KEY`, `TOKEN`, `SECRET`, `PASSWORD` and the like), at how well-known keys start (Slack, Anthropic, OpenAI, Stripe, GitHub, GitLab, AWS, Google, a password inside a web address), at flags named like a key and the value after them, and at any long random-looking run of letters and digits, also inside a longer text (a web address with `?apikey=`, a key in its path or after a `#`, a header such as `X-Api-Key:`, a value inside a JSON setting, an id and a token joined by a colon, a token written in dotted parts). A folder or file location made of words is not a key, whatever the setting holding it is called (`--auth-data-path /some/folder`). When in doubt the connector stays, and `plan` says where the doubt is (never the value); a package pinned to a commit hash is one such doubt. The check goes by shape, so a short key under an ordinary name can get past it: read `plan` before you run `apply`. Claude Code does not fill in `${NAME}` inside a helper's connector settings (the program would receive the literal text). It does give the helper's program the environment Claude Code itself runs in. So a setting that is only `NAME: "${NAME}"` is left out of the helper file, and the program reads `NAME` from the environment exactly as before. A connector with any other `${...}` reference stays where it is.

## What to know

- **Claude has to hand over the task.** The helper's description says when ("use for anything that needs the person's WhatsApp"). If Claude answers without handing over, say "use the WhatsApp helper".
- **Mycelium Studio** starts connectors from the same list, by itself and only when a chat needs one. It does not read helper files, so a moved connector is gone from Studio. Where Studio is installed, nothing moves unless you name the connector: `apply --only NAME`.
- **Apps and scripts that start Claude Code in strict MCP mode** (`--strict-mcp-config`) do not start helper connectors, and a moved connector is no longer in the list those apps read. If you use such an app, `restore` the connector.
- **It moves only what answers.** `apply` starts each connector once and asks what tools it has. One that takes more than 15 seconds, or has no tools, stays in the list and `apply` says so.
- **A very busy computer can still be too slow later.** Claude Code gives a helper's connector 30 seconds to start. If it is late, the helper says it "would be spawned with zero tools", and asking again in the same conversation does not help. Open a new one when the computer is calmer. If it happens often, give it longer with `"env": {"MCP_TIMEOUT": "90000"}` in `~/.claude/settings.json` (90 seconds, for every connector).
- **Helpers that come from a plugin** ignore connector settings, and managed settings that deny a connector skip it.
- **Your hooks still fire.** A hook on `mcp__whatsapp__*` tools runs when the helper calls them (the WhatsApp auto-export hook keeps working).
- **Measured on Claude Code 2.1.337, 2.1.353 and 2.1.355, macOS and Linux.** On Windows the script changes nothing yet.
- A connector that needs a browser sign-in inside the helper is not documented by Claude Code. The ones moved by default do not need it.
