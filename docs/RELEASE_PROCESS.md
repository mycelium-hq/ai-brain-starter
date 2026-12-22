---
name: release-process
description: Maintainer-facing release procedure for ai-brain-starter — how to cut a tag, what the workflow does, what artifacts ship.
---

# Release Process

Maintainer-facing reference. User-facing release notes are in [`RELEASES.md`](RELEASES.md). Full development history is in [`CHANGELOG.md`](CHANGELOG.md).

## Two install paths in parallel

1. **Full bootstrap**, started by pasting the block in [`README`](../README.md) into Claude Code. It sets up the Obsidian vault, hooks, resolver, meeting workflow, everything that compounds across sessions. Recommended path for new users. No email is required; signing up is optional and asked at the end ([ADR 0002](adr/0002-no-email-gate.md)).
2. **`--plugin-url` quick-try** for existing Claude Code 2.1.129+ users — loads the plugin (skills, commands, agents) for the current session only against an existing vault. Frame as evaluation, not substitute. Documented in [`README`](../README.md#quick-try-existing-claude-code-users).

The `--plugin-url` path requires a published GitHub release with a `.zip` artifact at the stable URL.

## Cut a release

New installs download the release tag the README names, then follow the `stable` branch; their updater follows it too. So nothing reaches a new person until a release is cut. Clones from before v1.6.0 track `main` and keep doing so.

```bash
# 1. In a PR: set the version (both manifests + every README install link)
python3 scripts/set-release-version.py X.Y.Z
# 2. Write the user-facing notes: docs/release-notes/vX.Y.Z.md
#    (plain English; release.yml publishes this file as the release notes)
# 3. Add an entry at the top of docs/CHANGELOG.md and docs/RELEASES.md
# 4. Land the PR through the gate, then right away:
bash scripts/cut-release.sh X.Y.Z
```

`cut-release.sh` checks main carries the version, README pins and notes, then pushes the tag and moves `stable` to it in one atomic push, with your own credentials (the Actions token may not move a branch past workflow-file changes). The tag push runs `.github/workflows/release.yml`, which builds the archives and publishes the release with the notes file. Run it right after the PR merges: until the tag exists, the README's install links point at a tag that is not there yet.

Never reuse a version number. Semver: `vX.Y.0` for new features, `vX.Y.Z` for fixes, `vN.0.0` for breaking install-path or schema changes.

## What `release.yml` does

1. **Checkout the tag's tree** — `actions/checkout@v4` with `ref: ${{ github.ref }}`.
2. **Validate plugin manifest** — confirms `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` exist and parse as JSON.
3. **Build staged tree** — `rsync` to `/tmp/ai-brain-starter`, excluding `.git`, `.github`, `node_modules`, `__pycache__`, `.venv`, `*.bak`, `.DS_Store`, secrets (`.env`, `.env.*`, `*.key`, `*.pem`, `*.pfx`, `*.p12`, `secrets.json`, `.zsh_secrets`), per-vault state (`.claude/settings.local.json`, `.promote-state.json`, `.driftignore`). `.env.example` explicitly included.
4. **Archive** — `zip -rq` produces `ai-brain-starter.zip`; `tar czf` produces `ai-brain-starter.tar.gz`. Both archives have the `ai-brain-starter` directory at root, which is what `--plugin-url` expects.
5. **Sign** — `sha256sum` produces `.sha256` files alongside both archives.
6. **Publish** — `gh release create $TAG` with `docs/release-notes/$TAG.md` as the notes (auto-generated notes when that file is missing). `--clobber` upload on workflow_dispatch re-runs.
`stable` is moved by `scripts/cut-release.sh`, not by this workflow.

## Artifacts

| Asset | Purpose |
|---|---|
| `ai-brain-starter.zip` | Plugin archive consumable by `claude --plugin-url` |
| `ai-brain-starter.zip.sha256` | SHA256 of the zip |
| `ai-brain-starter.tar.gz` | Cross-platform alternative archive |
| `ai-brain-starter.tar.gz.sha256` | SHA256 of the tarball |

Stable URL pattern (latest, regardless of version):

```
https://github.com/mycelium-hq/ai-brain-starter/releases/latest/download/ai-brain-starter.zip
https://github.com/mycelium-hq/ai-brain-starter/releases/latest/download/ai-brain-starter.zip.sha256
```

## Privacy gating (PR-scoped)

`.github/workflows/lint.yml` includes a `privacy` job that fires on every pull request. Scans files **changed in the PR** for tokens that match the maintainer's local hookify guard. Pre-existing committed content is never re-scanned (already passed hookify on every prior write). Pushes to main bypass — local hookify catches direct pushes; only external contributions need CI gating.

If the maintainer's hookify rule changes, update the CI scan in `lint.yml` to match.

## Re-run a release

If a release needs new assets (workflow bug shipped bad zip):

```bash
gh workflow run release.yml -f tag=vX.Y.Z
```

Workflow detects the existing release, uploads assets with `--clobber`. Release notes are not regenerated.

## Manual smoke-test (no real tag)

For workflow verification without a real release:

```bash
gh workflow run release.yml -f tag=v0.0.0-test
# verify, then clean up:
gh release delete v0.0.0-test --yes
git push origin --delete v0.0.0-test
```

## See also

- `.github/workflows/release.yml` — the workflow itself
- `.github/workflows/lint.yml` — `privacy` job + other PR gates
- `docs/CHANGELOG.md` — version history
- `docs/RELEASES.md` — user-facing release notes
