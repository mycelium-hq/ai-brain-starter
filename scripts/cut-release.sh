#!/usr/bin/env bash
# exit-contract: NOT-A-CHECKER -- tags a release and moves the stable branch to it
# Cut a release (tickets#6581): tag main's tip and move `stable` to it in ONE
# atomic push, so the tag the README names and the branch new installs follow
# never disagree.
#
#   bash scripts/cut-release.sh X.Y.Z
#
# Run it right after the release PR (scripts/set-release-version.py) merges:
# until the tag exists, the README's install links point at a tag that is not
# there yet. It runs with your own GitHub credentials on purpose: the Actions
# token may not move a branch past commits that change .github/workflows.
# The tag push then runs release.yml, which publishes the release and its notes.
set -euo pipefail

die() { echo "cut-release: $*" >&2; exit 1; }

[[ $# -eq 1 && "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: cut-release.sh X.Y.Z"
VER="$1"; TAG="v$VER"

git fetch --quiet origin main
git fetch --quiet origin stable 2>/dev/null || true
SHA="$(git rev-parse origin/main)"

GOT="$(git show "$SHA:.claude-plugin/plugin.json" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')"
[[ "$GOT" == "$VER" ]] || die "main's plugin.json says $GOT, not $VER: merge the release PR first"
git show "$SHA:README.md" | grep -q "refs/tags/$TAG\." || die "main's README does not pin $TAG"
git cat-file -e "$SHA:docs/release-notes/$TAG.md" 2>/dev/null || die "docs/release-notes/$TAG.md is missing on main"
if git ls-remote --exit-code --tags origin "refs/tags/$TAG" >/dev/null 2>&1; then
  die "$TAG already exists: never reuse a version"
fi
if git rev-parse -q --verify origin/stable >/dev/null; then
  git merge-base --is-ancestor origin/stable "$SHA" || die "stable is not an ancestor of main: refusing to move it sideways"
fi

git tag -a "$TAG" "$SHA" -m "$TAG"
git push --atomic origin "refs/tags/$TAG" "$SHA:refs/heads/stable" \
  || { git tag -d "$TAG" >/dev/null; die "push failed; nothing changed on GitHub and the local tag was removed, so you can run this again"; }
echo "Cut $TAG at $SHA; stable moved to it. release.yml now publishes the release."
