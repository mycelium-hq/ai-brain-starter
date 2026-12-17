#!/usr/bin/env python3
# exit-contract: NOT-A-CHECKER -- writes the release version into the manifests and README
"""Set the release version everywhere a new install reads it (tickets#6581).

    python3 scripts/set-release-version.py 1.6.0

Writes the version into both plugin manifests and pins every install command
in README.md to the tag vX.Y.Z, so a new person downloads the release someone
decided to ship, never whatever main holds that minute. Run it in the release
PR (docs/RELEASE_PROCESS.md); the tag is pushed after that PR merges.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "mycelium-hq/ai-brain-starter"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not re.fullmatch(r"\d+\.\d+\.\d+", argv[0]):
        print("usage: set-release-version.py X.Y.Z", file=sys.stderr)
        return 2
    ver = argv[0]

    plugin = ROOT / ".claude-plugin/plugin.json"
    data = json.loads(plugin.read_text(encoding="utf-8"))
    data["version"] = ver
    plugin.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    market = ROOT / ".claude-plugin/marketplace.json"
    data = json.loads(market.read_text(encoding="utf-8"))
    for p in data.get("plugins", []):
        if p.get("name") == "ai-brain-starter":
            p["version"] = ver
    market.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    # Source archives of a tag (GitHub names the folder inside without the v).
    text = re.sub(rf"github\.com/{REPO}/archive/refs/(?:heads/main|tags/v[\d.]+)\.(tar\.gz|zip)",
                  rf"github.com/{REPO}/archive/refs/tags/v{ver}.\1", text)
    text = re.sub(r"ai-brain-starter-(?:main|\d+\.\d+\.\d+)\\", f"ai-brain-starter-{ver}\\\\", text)
    # The consent screens, read at the same tag.
    text = re.sub(rf"raw\.githubusercontent\.com/{REPO}/(?:main|v[\d.]+)/install/",
                  f"raw.githubusercontent.com/{REPO}/v{ver}/install/", text)
    readme.write_text(text, encoding="utf-8")

    left = re.findall(r"refs/heads/main\.|ai-brain-starter-main\\|ai-brain-starter/main/install/", text)
    if left:
        print(f"README still has unpinned install links: {left}", file=sys.stderr)
        return 1
    print(f"Set version {ver}: plugin.json, marketplace.json, README install links -> v{ver}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
