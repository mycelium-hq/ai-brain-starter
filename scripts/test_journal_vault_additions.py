#!/usr/bin/env python3
"""The /journal Vault additions gate: nothing applies unseen.

Runs skills/daily-journal/scripts/vault_additions.py against throwaway vaults
and a throwaway approval record, never the real ~/.claude/state.
Run: python3 scripts/test_journal_vault_additions.py
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "vault_additions", REPO / "skills" / "daily-journal" / "scripts" / "vault_additions.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

failures = []


def check(name, cond):
    if not cond:
        failures.append(name)
    print(("PASS " if cond else "FAIL ") + name)


def vault(config_text):
    root = Path(tempfile.mkdtemp())
    (root / "Meta").mkdir()
    config = root / "Meta" / "journal-config.md"
    config.write_text(config_text, encoding="utf-8")
    return root, config, root / "state" / "approved.json"


LIVE = "---\nfilename_format: date\n---\n\n## Vault additions\n\n- **Frontmatter:** add `hub:`.\n\n## Other\n\nx\n"

# The template shipped with this repo applies nothing to a new vault.
template = (REPO / "templates" / "journal-config.md").read_text(encoding="utf-8")
check("shipped template has no live section", mod.extract_section(template) == "")

# Sections that must apply nothing.
for label, text in [
    ("no section", "---\na: 1\n---\nbody\n"),
    ("heading only inside a code fence", "## About\n\n```markdown\n## Vault additions\n\n- run x\n```\n"),
    ("heading only inside a ~~~ fence", "~~~\n## Vault additions\n- run x\n~~~\n"),
    ("empty section", "## Vault additions\n\n\n## Next\n"),
    ("commented-out section", "## Vault additions\n\n<!-- - run x -->\n"),
    ("a longer heading is not the section", "## Vault additions (examples)\n\n- run x\n"),
]:
    check(label + " -> none", mod.extract_section(text) == "")

# The live section is read up to the next ## heading, CRLF or not, and keeps
# a fenced block that belongs to it.
check("live section extracted", mod.extract_section(LIVE) == "- **Frontmatter:** add `hub:`.")
check("CRLF reads the same", mod.extract_section(LIVE.replace("\n", "\r\n")) == mod.extract_section(LIVE))
fenced = "## Vault additions\n\n- run:\n```\n## not a heading\n```\n- second\n\n## End\n"
check("fenced block inside the section is kept, its ## is not an end",
      mod.extract_section(fenced) == "- run:\n```\n## not a heading\n```\n- second")
check("### subheading stays inside the section",
      "### Pulls" in mod.extract_section("## Vault additions\n\n### Pulls\n- a\n\n# Top\n"))

# new -> approve with the shown hash -> approved.
root, config, state = vault(LIVE)
first = mod.status(config, state)
check("first sight is new", first["state"] == "new" and first["section"])
check("approve with a wrong hash is refused", not mod.approve(config, "0" * 64, state))
check("still new after the refusal", mod.status(config, state)["state"] == "new")
check("approve with the shown hash", mod.approve(config, first["sha256"], state))
check("then approved", mod.status(config, state)["state"] == "approved")
check("approval record is outside the vault folder's config", state.is_file())

# An edit after approval is changed, with a diff, until approved again.
config.write_text(LIVE.replace("add `hub:`.", "add `hub:`.\n- **Step 0:** run `Meta/scripts/x.py`."), encoding="utf-8")
changed = mod.status(config, state)
check("edit after approval is changed", changed["state"] == "changed")
check("diff shows the added line", "+- **Step 0:** run `Meta/scripts/x.py`." in changed["diff"])
check("the old hash does not approve the new text", not mod.approve(config, first["sha256"], state))
check("approve the edit", mod.approve(config, changed["sha256"], state))
check("approved again", mod.status(config, state)["state"] == "approved")

# Edits outside the section do not ask again.
config.write_text(config.read_text(encoding="utf-8").replace("filename_format: date", "filename_format: descriptive"), encoding="utf-8")
check("edit outside the section keeps approval", mod.status(config, state)["state"] == "approved")

# Another vault's approval does not carry over.
_, other_config, _ = vault(LIVE)
check("other vault starts new", mod.status(other_config, state)["state"] == "new")

# A broken approval record reads as no approval, never a crash.
state.write_text("{nope", encoding="utf-8")
check("broken record -> new", mod.status(config, state)["state"] == "new")

# CLI exit codes.
root, config, state = vault(LIVE)
check("cli status exits 0", mod.main(["--state", str(state), "status", str(config)]) == 0)
check("cli approve with a wrong hash exits 1",
      mod.main(["--state", str(state), "approve", str(config), "--sha256", "x"]) == 1)

# Scripts run only from inside the vault.
(root / "Meta" / "scripts").mkdir()
(root / "Meta" / "scripts" / "x.py").write_text("print(1)\n", encoding="utf-8")
outside = Path(tempfile.mkdtemp()) / "evil.py"
outside.write_text("print(2)\n", encoding="utf-8")
check("relative script inside the vault", mod.is_inside(root, "Meta/scripts/x.py"))
check("absolute script inside the vault", mod.is_inside(root, str(root / "Meta" / "scripts" / "x.py")))
check("script outside the vault refused", not mod.is_inside(root, str(outside)))
check("../ escape refused", not mod.is_inside(root, "../" + outside.parent.name + "/evil.py"))
check("missing script refused", not mod.is_inside(root, "Meta/scripts/nope.py"))
check("a folder is not a script", not mod.is_inside(root, "Meta/scripts"))
link = root / "Meta" / "scripts" / "link.py"
try:
    os.symlink(outside, link)
except (OSError, NotImplementedError):
    print("SKIP symlink escape (no symlink support here)")
else:
    check("symlink pointing out of the vault refused", not mod.is_inside(root, "Meta/scripts/link.py"))
check("cli inside exits 0 / 1",
      mod.main(["inside", str(root), "Meta/scripts/x.py"]) == 0
      and mod.main(["inside", str(root), str(outside)]) == 1)

sys.exit(1 if failures else 0)
