# Granola exports that stay up to date

The standalone exporter reads Granola's Public REST API. It needs the API access
and key described in [Power tools](POWER_TOOLS.md#granola--meeting-transcript-export).
An MCP connection is a separate way to read notes when you ask your assistant;
it does not install this scheduled exporter. If another service already handles
your notes, leave this local export off.

Use the maintained checkout rather than copying its Python files into your vault:

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/granola_sync.py --vault-root /path/to/vault --dry-run
```

`--health` checks the first API page and credentials. It does not prove that all
notes have arrived. A normal export follows every page in its window. An invalid
page, missing or repeated continuation, or a page cap reached before the end
fails without advancing the saved sync state. A valid empty result still succeeds.
Keep the state file when retrying; there is no need to reset exported IDs.

## Opt-in scheduling on macOS

First preview the job, with your own vault and optional meeting folder:

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/install-granola-export.py --vault-root /path/to/vault --meeting-dir "Meeting Notes"
```

Repeat that command with `--apply` to install it. New jobs run every two hours,
without a run at load. The installer reads back the registered executable and
arguments before reporting success. It reads and preserves the selected job's
configuration, which may contain an inline key. It does not open a separate
provider key file or invoke an export itself. A scheduler may start an existing
job according to its preserved run-at-load setting. `--key-file /path/to/key` keeps
a nondefault key-file choice; do not put a key value in the command.

The default job file is `~/Library/LaunchAgents/com.granola-export.plist`. To
change an existing managed job, rerun the installer with `--apply`. It preserves
the interpreter, vault, meeting folder, key-file choice, environment, logs and
schedule unless you explicitly replace a supported option. `--interval SECONDS`
explicitly replaces its calendar/interval schedule; `--python /path/to/python3`
explicitly chooses its interpreter. The helper does not enable disabled jobs or
override their opt-out. An unreadable or ambiguous scheduler opt-out also stops
the change.

## Move an older scheduled copy to maintained code

An older job or custom job is preserved unless you explicitly adopt it. The name
of its label is not proof that the framework owns it. Preview the selected job:

```bash
python3 ~/.claude/skills/ai-brain-starter/scripts/install-granola-export.py --plist /path/to/existing.plist --adopt --vault-root /path/to/vault
```

After reviewing the command, repeat with `--apply`. The helper privately backs up the job
file and changes that job to the maintained exporter. It leaves the old Python
files alone. Existing supported arguments and scheduling choices are retained;
unknown custom arguments need a manual migration. A different registered command
under the same label is refused. Failed registration is reported, with the prior
file restored and the known prior registration recovered when possible.

An inherited relative vault path uses the old job's recorded working folder.
If that context is missing, choose `--vault-root` explicitly. Existing relative
key-file and meeting-folder arguments and the job's home setting stay as configured.

Once the job points to the maintained checkout, its next scheduled run uses that
checkout's code. Existing framework updates still follow their normal staged
deployment rules. Pinned, dirty, divergent or opted-out installs do not silently
update, and detached copies need this explicit migration. Updating a template
does not overwrite a customized meeting-workflow rule in your vault.

This helper is macOS-only. Manual exports remain available on other platforms.
