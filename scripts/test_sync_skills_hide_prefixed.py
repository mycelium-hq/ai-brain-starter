#!/usr/bin/env python3
"""Each skill shows once in the slash menu after an update, and humanizer stays loadable.

tickets#6817: a folder in ~/.claude/skills with a .claude-plugin manifest is also
loaded as a "skills-dir" plugin, so every skill shows twice (cierre and
ai-brain-starter:cierre). sync-skills.py turns the starter's own plugin off.

tickets#8789: the same switch on humanizer@skills-dir hid humanizer for good. A
plugin that is off takes its plain skill with it, so nothing named humanizer was
left but the /humanizer command stub, which asked for the skill and got the stub
back. humanizer is now made a plain skill (its plugin manifest is dropped) and
the switch is never set for it.

Runs hide_prefixed_copies() and make_humanizer_plain() from sync-skills.py, and
the whole script, against throwaway homes.
Run: python3 scripts/test_sync_skills_hide_prefixed.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("sync_skills", HERE / "sync-skills.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

BASE = tempfile.TemporaryDirectory()
failures = []
counter = [0]

PLUGIN_KEY = "humanizer@skills-dir"
STARTER_KEY = "ai-brain-starter@skills-dir"


def check(name, cond):
    if not cond:
        failures.append(name)
    print(("PASS " if cond else "FAIL ") + name)


def home(settings_text, plugins=("ai-brain-starter", "humanizer"), skill_md=True):
    """A throwaway ~ with the given skills-dir plugins; returns (root, starter, skills)."""
    counter[0] += 1
    root = Path(BASE.name) / ("home%d" % counter[0])
    skills = root / ".claude" / "skills"
    for name in plugins:
        manifest = skills / name / ".claude-plugin"
        manifest.mkdir(parents=True)
        (manifest / "plugin.json").write_text("{}", encoding="utf-8")
        (manifest / "marketplace.json").write_text("{}", encoding="utf-8")
    (skills / "ai-brain-starter").mkdir(parents=True, exist_ok=True)
    if "humanizer" in plugins and skill_md:
        (skills / "humanizer" / "SKILL.md").write_text("---\nname: humanizer\n---\n", encoding="utf-8")
        (skills / "humanizer" / "voice-indexer.py").write_text("print('x')\n", encoding="utf-8")
    if settings_text is not None:
        (root / ".claude" / "settings.json").write_text(settings_text, encoding="utf-8")
    return root, skills / "ai-brain-starter", skills


def read(root):
    return json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))


def manifest_of(skills):
    return skills / "humanizer" / ".claude-plugin"


# --- The whole script, the way the auto-update runs it -----------------------
def run_script(root, starter, skills):
    env = dict(os.environ, HOME=str(root), USERPROFILE=str(root),
               ABS_SYNC_STARTER_DIR=str(starter), ABS_SYNC_INSTALL_DIR=str(skills))
    return subprocess.run([sys.executable, str(HERE / "sync-skills.py")], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


# The state of a machine after #791: both plugins off, humanizer still plugin-shaped.
root, starter, skills = home(json.dumps({"_comment": "keep", "enabledPlugins": {
    STARTER_KEY: False, PLUGIN_KEY: False}}))
proc = run_script(root, starter, skills)
check("script exits 0", proc.returncode == 0)
check("humanizer plugin manifest gone", not manifest_of(skills).exists())
check("humanizer skill files kept", (skills / "humanizer" / "SKILL.md").is_file()
      and (skills / "humanizer" / "voice-indexer.py").is_file())
check("stale humanizer off-switch removed", PLUGIN_KEY not in read(root)["enabledPlugins"])
check("starter stays off", read(root)["enabledPlugins"].get(STARTER_KEY) is False)
check("other settings kept", read(root)["_comment"] == "keep")
check("the run says what it did", "humanizer" in proc.stdout)
proc = run_script(root, starter, skills)
check("second script run changes nothing", "Made humanizer" not in proc.stdout
      and PLUGIN_KEY not in read(root)["enabledPlugins"])

# A fresh install: no settings choices yet.
root, starter, skills = home("{}")
run_script(root, starter, skills)
check("fresh: humanizer plugin manifest gone", not manifest_of(skills).exists())
check("fresh: only the starter is switched off",
      read(root)["enabledPlugins"] == {STARTER_KEY: False})

# --- hide_prefixed_copies: the starter only, never humanizer ------------------
root, starter, skills = home('{"_comment": "keep", "hooks": {"Stop": []}}')
check("reports the change", mod.hide_prefixed_copies(starter, skills) is not None)
s = read(root)
check("only the starter turned off", s["enabledPlugins"] == {STARTER_KEY: False})
check("other keys kept", s["_comment"] == "keep" and s["hooks"] == {"Stop": []})
check("second run changes nothing", mod.hide_prefixed_copies(starter, skills) is None)

# A choice the user made stays.
root, starter, skills = home('{"enabledPlugins": {"ai-brain-starter@skills-dir": true}}')
mod.hide_prefixed_copies(starter, skills)
check("user's true kept", read(root)["enabledPlugins"][STARTER_KEY] is True)

# Odd files are left alone, never crash.
for label, text in [("missing", None), ("malformed", "{nope"), ("list", "[]"),
                    ("plugins null", '{"enabledPlugins": null}')]:
    root, starter, skills = home(text)
    check(label + " returns quietly", mod.hide_prefixed_copies(starter, skills) is None)
    path = root / ".claude" / "settings.json"
    check(label + " left as it was",
          (not path.exists()) if text is None else path.read_text(encoding="utf-8") == text)

# BOM file still works.
root, starter, skills = home("\ufeff{}")
check("BOM file handled", mod.hide_prefixed_copies(starter, skills) is not None)

# Not a clone install: nothing changes.
root, starter, skills = home("{}")
check("non-clone untouched", mod.hide_prefixed_copies(starter, root / "elsewhere") is None)

# --- make_humanizer_plain ------------------------------------------------------
# Turns the plugin-shaped clone into one plain skill and drops the stale switch.
root, starter, skills = home(json.dumps({"_comment": "keep", "enabledPlugins": {
    STARTER_KEY: False, PLUGIN_KEY: False}}))
note = mod.make_humanizer_plain(skills)
check("plain: reports the change", note is not None and "humanizer" in note)
check("plain: manifest folder gone", not manifest_of(skills).exists())
check("plain: skill files kept", (skills / "humanizer" / "SKILL.md").is_file()
      and (skills / "humanizer" / "voice-indexer.py").is_file())
s = read(root)
check("plain: stale off-switch removed, starter's kept",
      s["enabledPlugins"] == {STARTER_KEY: False} and s["_comment"] == "keep")
check("plain: second run changes nothing", mod.make_humanizer_plain(skills) is None)

# A choice the user made stays: they turned the plugin on themselves.
root, starter, skills = home(json.dumps({"enabledPlugins": {PLUGIN_KEY: True}}))
check("user's true: nothing reported", mod.make_humanizer_plain(skills) is None)
check("user's true: manifest kept", (manifest_of(skills) / "plugin.json").is_file())
check("user's true: switch kept", read(root)["enabledPlugins"][PLUGIN_KEY] is True)

# The switch left behind after the manifest is already gone is cleaned up too,
# so a later git checkout that brings the manifest back cannot hide the skill again.
root, starter, skills = home(json.dumps({"enabledPlugins": {PLUGIN_KEY: False, "x@y": True}}),
                             plugins=("ai-brain-starter",))
(skills / "humanizer").mkdir()
(skills / "humanizer" / "SKILL.md").write_text("x", encoding="utf-8")
check("manifest already gone: cleans the switch", mod.make_humanizer_plain(skills) is not None)
check("manifest already gone: other keys kept", read(root)["enabledPlugins"] == {"x@y": True})

# Nothing to load: no root SKILL.md means the plugin may be the only copy. Leave it.
root, starter, skills = home(json.dumps({"enabledPlugins": {PLUGIN_KEY: False}}), skill_md=False)
check("no SKILL.md: nothing reported", mod.make_humanizer_plain(skills) is None)
check("no SKILL.md: manifest kept", (manifest_of(skills) / "plugin.json").is_file())
check("no SKILL.md: switch kept", read(root)["enabledPlugins"][PLUGIN_KEY] is False)

# No humanizer at all.
root, starter, skills = home("{}", plugins=("ai-brain-starter",))
check("no humanizer folder: nothing reported", mod.make_humanizer_plain(skills) is None)
check("no humanizer folder: none created", not (skills / "humanizer").exists())
text = json.dumps({"enabledPlugins": {PLUGIN_KEY: False}})
root, starter, skills = home(text, plugins=("ai-brain-starter",))
check("no humanizer folder, switch set: settings untouched",
      mod.make_humanizer_plain(skills) is None
      and (root / ".claude" / "settings.json").read_text(encoding="utf-8") == text)

# A linked folder is someone else's checkout: never touch it.
root, starter, skills = home("{}", plugins=("ai-brain-starter",))
target = Path(BASE.name) / ("elsewhere%d" % counter[0])
(target / ".claude-plugin").mkdir(parents=True)
(target / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
(target / "SKILL.md").write_text("x", encoding="utf-8")
try:
    os.symlink(str(target), str(skills / "humanizer"), target_is_directory=True)
except (OSError, NotImplementedError, AttributeError):
    print("SKIP linked folder untouched (cannot make links here)")
else:
    check("linked: nothing reported", mod.make_humanizer_plain(skills) is None)
    check("linked: manifest kept", (target / ".claude-plugin" / "plugin.json").is_file())

# No settings file yet: still made plain, and no settings file appears.
root, starter, skills = home(None)
check("no settings: reports the change", mod.make_humanizer_plain(skills) is not None)
check("no settings: manifest gone", not manifest_of(skills).exists())
check("no settings: no file created", not (root / ".claude" / "settings.json").exists())

# A settings file that cannot be read: we cannot tell what the user chose. Leave all.
for label, text in [("malformed", "{nope"), ("list", "[]"),
                    ("plugins null", '{"enabledPlugins": null}'),
                    ("plugins list", '{"enabledPlugins": []}')]:
    root, starter, skills = home(text)
    check("plain, " + label + " settings: returns quietly", mod.make_humanizer_plain(skills) is None)
    check("plain, " + label + " settings: manifest kept", (manifest_of(skills) / "plugin.json").is_file())
    check("plain, " + label + " settings: file as it was",
          (root / ".claude" / "settings.json").read_text(encoding="utf-8") == text)

# BOM file still works.
root, starter, skills = home("\ufeff" + json.dumps({"enabledPlugins": {PLUGIN_KEY: False}}))
check("plain: BOM file handled", mod.make_humanizer_plain(skills) is not None
      and PLUGIN_KEY not in read(root)["enabledPlugins"])

BASE.cleanup()
sys.exit(1 if failures else 0)
