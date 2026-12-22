#!/usr/bin/env python3
"""Install, update, sync and uninstall beside hooks of a person's own that share a file
name with one of the kit's: theirs stay as they were and keep running, the kit's are
installed too, and an old copy of a kit file still gets updated."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MINE = "# mine, do not touch\nprint('{}')\n"
OLD_KIT = "# the version the kit shipped before\nprint('{}')\n"
GEAR_META = "\u2699\ufe0f Meta"


class OwnHooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        # Not TemporaryDirectory: git's read-only objects stop its cleanup on Windows.
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.home = Path(tmp).resolve() / "home"
        self.kit = self.home / ".claude" / "skills" / "ai-brain-starter"
        self.settings = self.home / ".claude" / "settings.json"
        self.vault = self.home / "My Vault"
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", check=True)
        for name in filter(None, listed.stdout.split("\0")):
            (self.kit / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / name, self.kit / name)
        self.env = {**os.environ, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "ABS_NO_AUTO_GC": "1", "PYTHONUTF8": "1"}
        for name in ("VAULT_ROOT", "STARTER_DIR", "ABS_FORCE_WINDOWS"):
            self.env.pop(name, None)
        self.kit_history("hooks/retry-budget.py", "scripts/session-end-hook.sh")

    def kit_history(self, *files: str) -> None:
        """Make the copy a clone that once shipped OLD_KIT under these names."""
        def git(*args: str) -> None:
            subprocess.run(["git", "-C", str(self.kit), "-c", "user.email=t@example.invalid",
                            "-c", "user.name=t", "-c", "commit.gpgsign=false",
                            "-c", "core.hooksPath=none", *args], capture_output=True, check=True)
        current = {f: (self.kit / f).read_bytes() for f in files}
        for f in files:
            (self.kit / f).write_bytes(OLD_KIT.encode())
        git("init", "-q")
        git("add", *files)
        git("commit", "-qm", "earlier release")
        for f, data in current.items():
            (self.kit / f).write_bytes(data)

    def run_ok(self, *argv) -> str:
        done = subprocess.run([str(a) for a in argv], env=self.env, cwd=self.home,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=240, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def install(self, *args: str) -> str:
        return self.run_ok(sys.executable, self.kit / "scripts" / "install-hooks-user-level.py",
                           "--settings", self.settings, *args)

    def mine(self, relative: str) -> Path:
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(MINE.encode())
        return path

    def wired(self) -> list[tuple[str, str]]:
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        return [(event, h["command"]) for event, groups in data.get("hooks", {}).items()
                for g in groups for h in g.get("hooks", [])]

    def command(self, path: Path) -> str:
        if os.name == "nt":
            return f'python "{path}"'
        return f"python3 ~/{path.relative_to(self.home).as_posix()}"

    def slot(self, script: str) -> tuple[str, str | None]:
        """Where the kit wires this script: (event, matcher)."""
        template = json.loads((REPO / "hooks.json").read_text(encoding="utf-8"))
        for event, groups in template["hooks"].items():
            for g in groups:
                if any(script in h["command"] for h in g["hooks"]):
                    return event, g.get("matcher")
        raise AssertionError(f"hooks.json no longer wires {script}")

    def test_their_hooks_survive_install_update_and_uninstall(self):
        files = [
            self.mine("mine/detect-closing-signal.py"),      # the name of a kit hook
            self.mine("mine/log-skill-usage.py"),            # of a retired one
            self.mine(".claude/mine/surface-orphan-claude-branches.py"),  # of a developer one
            self.mine(".claude/hooks/vault-context.py"),     # where the kit copies its own
        ]
        theirs = {self.command(p): self.slot(n)[0] for p, n in zip(
            files, ("detect-closing-signal.py", "detect-closing-signal.py",
                    "detect-closing-signal.py", "vault-context.py"))}
        data: dict = {"hooks": {}}
        for command, path in zip(theirs, files):
            event, matcher = self.slot("vault-context.py" if path.name == "vault-context.py"
                                       else "detect-closing-signal.py")
            group = {"hooks": [{"type": "command", "command": command}]}
            if matcher:
                group["matcher"] = matcher
            data["hooks"].setdefault(event, []).append(group)
        # A quoted path with a space, outside .claude, in a group of its own.
        spaced = self.mine("my scripts/detect-closing-signal.py")
        python = "python" if os.name == "nt" else "python3"
        command = f'{python} "{spaced.as_posix()}"'
        theirs[command] = "UserPromptSubmit"
        files.append(spaced)
        data["hooks"].setdefault("UserPromptSubmit", []).append(
            {"hooks": [{"type": "command", "command": command}]})
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        self.settings.write_text(json.dumps(data), encoding="utf-8")
        old_copy = self.home / ".claude" / "hooks" / "retry-budget.py"
        old_copy.write_bytes(OLD_KIT.encode())

        said = self.install()
        self.install()  # an update

        for path in files:
            self.assertEqual(path.read_text(encoding="utf-8"), MINE, path)
        for command, event in theirs.items():
            self.assertEqual(self.wired().count((event, command)), 1, command)
        commands = [c.replace("\\", "/") for _, c in self.wired()]
        self.assertTrue(any("ai-brain-starter/hooks/vault-context.py" in c for c in commands))
        self.assertTrue(any("ai-brain-starter/hooks/detect-closing-signal.py" in c for c in commands))
        self.assertEqual(old_copy.read_bytes(), (self.kit / "hooks" / "retry-budget.py").read_bytes())
        self.assertIn("left exactly as they are", said)
        self.assertIn("vault-context.py", said)
        self.assertIn("detect-closing-signal.py", said)

        self.install("--uninstall")

        self.assertEqual(sorted(c for _, c in self.wired()), sorted(theirs))

    def test_the_notes_folder_sync_leaves_their_hook_and_updates_ours(self):
        scripts = self.vault / GEAR_META / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "write-hook.sh").write_bytes(MINE.encode())
        (scripts / "session-end-hook.sh").write_bytes(OLD_KIT.encode())

        if os.name == "nt":
            shell = shutil.which("powershell") or shutil.which("pwsh")
            said = self.run_ok(shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               self.kit / "scripts" / "sync-vault-scripts.ps1", "-Vault", self.vault)
        else:
            said = self.run_ok("bash", self.kit / "scripts" / "sync-vault-scripts.sh",
                               "--vault", self.vault)

        self.assertEqual((scripts / "write-hook.sh").read_text(encoding="utf-8"), MINE)
        self.assertEqual((scripts / "session-end-hook.sh").read_bytes(),
                         (self.kit / "scripts" / "session-end-hook.sh").read_bytes())
        self.assertIn("write-hook.sh (yours", said)


if __name__ == "__main__":
    unittest.main(verbosity=2)
