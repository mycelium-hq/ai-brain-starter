#!/usr/bin/env python3
"""Offline scheduler controls: real plist/CLI, recording launchctl, no host job or API."""
import contextlib
import importlib.util
import io
import json
import plistlib
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parent


class Launchctl:
    def __init__(self):
        self.jobs = {}
        self.programs = {}
        self.disabled = False
        self.mismatch = False
        self.wrong_program = False
        self.fail_bootstrap = False
        self.calls = []

    def run(self, argv, **_kwargs):
        self.calls.append(argv[1:])
        action = argv[1]
        if action == "print-disabled":
            text = 'disabled services = {\n"com.granola-export" => %s\n}\n' % str(self.disabled).lower()
            return subprocess.CompletedProcess(argv, 0, text, "")
        if action == "print":
            label = argv[2].split("/")[-1]
            if label not in self.jobs:
                return subprocess.CompletedProcess(argv, 113, "", "Could not find service")
            args = self.jobs[label]
            program = "/unexpected" if self.wrong_program else self.programs.get(label, args[0])
            return subprocess.CompletedProcess(argv, 0, "program = " + program + "\narguments = {\n" + "\n".join(args) + "\n}\n", "")
        if action == "bootout":
            self.jobs.pop(argv[2].split("/")[-1], None)
        elif action == "bootstrap":
            if self.fail_bootstrap:
                self.fail_bootstrap = False
                return subprocess.CompletedProcess(argv, 5, "", "fixture bootstrap refused")
            data = plistlib.loads(Path(argv[3]).read_bytes())
            self.jobs[data["Label"]] = ["/unexpected"] if self.mismatch else data["ProgramArguments"]
            self.programs[data["Label"]] = data.get("Program", data["ProgramArguments"][0])
        else:
            raise AssertionError("unexpected scheduler action: " + action)
        return subprocess.CompletedProcess(argv, 0, "", "")


class InstallGranolaExport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "vault"
        self.vault.mkdir()
        self.skill = self.root / "maintained"
        (self.skill / "scripts").mkdir(parents=True)
        for name in ["granola_core.py", "granola_sync.py", "ai-brain-auto-update.py"]:
            shutil.copyfile(SCRIPTS / name, self.skill / "scripts" / name)
        self.plist = self.root / "LaunchAgents" / "com.granola-export.plist"
        self.launch = Launchctl()

    def invoke(self, *args):
        path = SCRIPTS / "install-granola-export.py"
        self.assertTrue(path.is_file(), "the supported scheduler install/adopt operation is missing")
        spec = importlib.util.spec_from_file_location("granola_install_fixture", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out = io.StringIO()
        with patch.object(module.platform, "system", return_value="Darwin"), \
                patch.object(module.subprocess, "run", side_effect=self.launch.run), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = module.main(["--skill-dir", str(self.skill), "--plist", str(self.plist), *args])
        return code, out.getvalue()

    def read(self):
        return plistlib.loads(self.plist.read_bytes())

    def legacy(self, extra=None):
        self.plist.parent.mkdir()
        custom = self.root / "custom-export.py"
        custom.write_text("# the owner's custom exporter stays untouched\n")
        data = {"Label": "com.granola-export", "ProgramArguments": [sys.executable, str(custom),
                "--vault-root", str(self.vault), "--meeting-dir", "Chosen notes", "--key-file", str(self.root / "chosen-key")],
                "StartCalendarInterval": {"Hour": 4, "Minute": 25}, "RunAtLoad": False,
                "EnvironmentVariables": {"OWNER_SETTING": "keep"},
                "StandardOutPath": str(self.root / "chosen.log")}
        data.update(extra or {})
        self.plist.write_bytes(plistlib.dumps(data))
        self.launch.jobs[data["Label"]] = data["ProgramArguments"]
        self.launch.programs[data["Label"]] = data.get("Program", data["ProgramArguments"][0])
        return custom, self.plist.read_bytes()

    def test_preview_does_not_write_or_contact_scheduler(self):
        code, _ = self.invoke("--vault-root", str(self.vault))
        self.assertEqual(code, 0)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.launch.calls, [])

    def test_new_install_registers_maintained_exporter_and_explicit_vault(self):
        code, _ = self.invoke("--apply", "--vault-root", str(self.vault))
        self.assertEqual(code, 0)
        data = self.read()
        self.assertEqual(data["ProgramArguments"][1:4],
                         [str(self.skill / "scripts/granola_sync.py"), "--vault-root", str(self.vault)])
        self.assertFalse(data["RunAtLoad"])
        self.assertEqual(data["StartInterval"], 7200)
        self.assertEqual(self.launch.jobs["com.granola-export"], data["ProgramArguments"])
        self.assertEqual(self.launch.calls[-1][0], "print", "registration was not read back")

    def test_label_alone_does_not_authorize_replacing_custom_job(self):
        custom, before = self.legacy()
        body = custom.read_bytes()
        code, _ = self.invoke("--apply")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(custom.read_bytes(), body)
        self.assertFalse(any(c[0] in ["bootstrap", "bootout"] for c in self.launch.calls))

    def test_an_empty_existing_plist_is_not_ownership(self):
        self.plist.parent.mkdir()
        before = plistlib.dumps({})
        self.plist.write_bytes(before)
        code, _ = self.invoke("--apply", "--vault-root", str(self.vault))
        self.assertNotEqual(code, 0)
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(self.launch.calls, [])

    def test_a_zero_byte_existing_file_is_not_an_absent_job(self):
        self.plist.parent.mkdir()
        for adopt in [[], ["--adopt"]]:
            with self.subTest(adopt=bool(adopt)):
                self.plist.write_bytes(b"")
                code, _ = self.invoke("--apply", "--vault-root", str(self.vault), *adopt)
                self.assertNotEqual(code, 0)
                self.assertEqual(self.plist.read_bytes(), b"")
                self.assertEqual(self.launch.calls, [])

    def test_malformed_existing_job_preserves_bytes_and_registered_command(self):
        self.plist.parent.mkdir()
        before = b"not a plist"
        self.plist.write_bytes(before)
        original = ["/custom/python", "/custom/command"]
        self.launch.jobs["com.granola-export"] = original[:]
        for adopt in [[], ["--adopt"]]:
            code, _ = self.invoke("--apply", "--vault-root", str(self.vault), *adopt)
            self.assertNotEqual(code, 0)
            self.assertEqual(self.plist.read_bytes(), before)
            self.assertEqual(self.launch.jobs["com.granola-export"], original)
            self.assertEqual(self.launch.calls, [])

    def test_explicit_adoption_preserves_choices_and_custom_script(self):
        custom, before = self.legacy()
        body = custom.read_bytes()
        code, _ = self.invoke("--apply", "--adopt")
        self.assertEqual(code, 0)
        data = self.read()
        self.assertEqual(data["ProgramArguments"][2:], ["--vault-root", str(self.vault), "--meeting-dir", "Chosen notes", "--key-file", str(self.root / "chosen-key")])
        self.assertEqual(data["StartCalendarInterval"], {"Hour": 4, "Minute": 25})
        self.assertNotIn("StartInterval", data)
        self.assertEqual(data["EnvironmentVariables"]["OWNER_SETTING"], "keep")
        self.assertEqual(data["StandardOutPath"], str(self.root / "chosen.log"))
        self.assertEqual(custom.read_bytes(), body)
        self.assertTrue(any(p.read_bytes() == before for p in self.plist.parent.glob("*.backup-*")))

    def test_managed_update_preserves_choices_without_requiring_adoption_again(self):
        self.legacy()
        self.assertEqual(self.invoke("--apply", "--adopt")[0], 0)
        data = self.read()
        data["StartCalendarInterval"] = {"Hour": 6}
        self.plist.write_bytes(plistlib.dumps(data))
        code, _ = self.invoke("--apply")
        self.assertEqual(code, 0)
        self.assertEqual(self.read()["StartCalendarInterval"], {"Hour": 6})
        self.assertEqual(self.launch.jobs["com.granola-export"][1], str(self.skill / "scripts/granola_sync.py"))

    def test_disabled_job_stays_unchanged_even_with_explicit_adoption(self):
        for local in [False, True]:
            with self.subTest(plist_disabled=local):
                if self.plist.exists():
                    self.plist.unlink()
                    self.plist.parent.rmdir()
                _, before = self.legacy({"Disabled": local})
                self.launch.disabled = not local
                code, _ = self.invoke("--apply", "--adopt")
                self.assertNotEqual(code, 0)
                self.assertEqual(self.plist.read_bytes(), before)
                self.assertFalse(any(c[0] in ["bootstrap", "bootout"] for c in self.launch.calls))

    def test_successful_bootstrap_without_matching_registered_argv_is_failure(self):
        self.launch.mismatch = True
        code, _ = self.invoke("--apply", "--vault-root", str(self.vault))
        self.assertNotEqual(code, 0, "bootstrap exit0 was mistaken for the registered command")

    def test_matching_arguments_with_a_different_registered_program_is_failure(self):
        self.launch.wrong_program = True
        code, _ = self.invoke("--apply", "--vault-root", str(self.vault))
        self.assertNotEqual(code, 0, "argv alone was mistaken for the actual executable")

    def test_failed_adoption_restores_the_previous_registered_job(self):
        _, before = self.legacy()
        old = self.launch.jobs["com.granola-export"][:]
        self.launch.fail_bootstrap = True
        code, _ = self.invoke("--apply", "--adopt")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(self.launch.jobs.get("com.granola-export"), old,
                         "the previous active job was lost on failed adoption")

    def test_a_distinct_old_program_needs_an_explicit_interpreter_choice(self):
        _, before = self.legacy({"Program": "/custom/launcher"})
        self.assertNotEqual(self.invoke("--apply", "--adopt")[0], 0)
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(self.invoke("--apply", "--adopt", "--python", sys.executable)[0], 0)
        self.assertEqual(self.read()["Program"], sys.executable)
        self.assertEqual(self.launch.programs["com.granola-export"], sys.executable)

    def check_registered_incomplete(self):
        argv = self.launch.jobs["com.granola-export"]
        state = self.vault / ".granola_export_state.json"
        state.write_text(json.dumps({"exported": ["kept"], "last_sync": "2026-01-01T00:00:00Z"}))
        before = state.read_bytes()
        spec = importlib.util.spec_from_file_location("granola_core", self.skill / "scripts/granola_core.py")
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        # This is the recorded scheduler command's real entrypoint and shared core; only HTTP/key access is stubbed.
        with patch.dict(sys.modules, {"granola_core": core}), patch.object(sys, "argv", argv[1:]), \
                patch.object(sys, "path", list(sys.path)), \
                patch.object(core, "load_api_key", return_value="fixture"), \
                patch.object(core, "api_get", return_value={"notes": [], "hasMore": True, "cursor": None}), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_path(argv[1], run_name="__main__")
        self.assertNotEqual(stopped.exception.code, 0)
        self.assertEqual(before, state.read_bytes())

    def test_new_registered_command_executes_maintained_incomplete_read_behavior(self):
        self.assertEqual(self.invoke("--apply", "--vault-root", str(self.vault))[0], 0)
        self.check_registered_incomplete()

    def test_adopted_registered_command_executes_maintained_incomplete_read_behavior(self):
        self.legacy()
        self.assertEqual(self.invoke("--apply", "--adopt")[0], 0)
        self.check_registered_incomplete()

    def test_updated_managed_command_executes_maintained_incomplete_read_behavior(self):
        self.legacy()
        self.assertEqual(self.invoke("--apply", "--adopt")[0], 0)
        self.assertEqual(self.invoke("--apply")[0], 0)
        self.check_registered_incomplete()


if __name__ == "__main__":
    unittest.main()
