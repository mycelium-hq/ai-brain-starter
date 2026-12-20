#!/usr/bin/env bash
# CI integration wrapper: runs tests/integration/test_bootstrap_ps1_granola_connector.ps1
# (tickets#8786) on pwsh 7 as part of scripts/ci.sh. Same pattern as
# test_bootstrap_ps1_git_install.sh: pwsh is preinstalled on GitHub's ubuntu
# runner, so CI always runs it; without pwsh locally we LOUDLY skip.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"

if ! command -v pwsh >/dev/null 2>&1; then
  echo "SKIP: pwsh not installed here; CI's ubuntu runner enforces this suite."
  exit 0
fi

pwsh -NoProfile -File "$ROOT/tests/integration/test_bootstrap_ps1_granola_connector.ps1"
