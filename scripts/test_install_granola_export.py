#!/usr/bin/env python3
"""Offline scheduler controls: real plist/CLI, recording launchctl, no host job or API."""
import contextlib
import importlib.util
import io
import json
import os
import plistlib
import runpy
import shutil
import stat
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
        self.disabled_text = None
        self.mismatch = False
        self.wrong_program = False
        self.fail_bootstrap = False
        self.calls = []

    def run(self, argv, **_kwargs):
        self.calls.append(argv[1:])
        action = argv[1]
        if action == "print-disabled":
            # Current macOS format, with unrelated rows like a real Mac has.
            text = (
                'disabled services = {\n\t\t"com.example.other" => enabled\n'
                '\t\t"com.granola-export" => %s\n\t\t"com.example.off" => disabled\n\t}\n'
                % ("disabled" if self.disabled else "enabled")
            )
            return subprocess.CompletedProcess(argv, 0, self.disabled_text if self.disabled_text is not None else text, "")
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


class LaunchctlDecoding(unittest.TestCase):
    def decode_child(self, stdout, stderr=b""):
        command = "import os; os.write(1, " + repr(stdout) + "); os.write(2, " + repr(stderr) + ")"
        program = (
            "import importlib.util, json, locale, subprocess, sys\n"
            "spec = importlib.util.spec_from_file_location('decode_fixture', "
            + repr(str(SCRIPTS / "install-granola-export.py")) + ")\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "real_run = subprocess.run\n"
            "def emit(_argv, **kwargs):\n"
            "    return real_run([sys.executable, '-c', " + repr(command) + "], **kwargs)\n"
            "module.subprocess.run = emit\n"
            "try:\n"
            "    result = module.launchctl('print', 'gui/fixture')\n"
            "    payload = dict(decode_error=False, stdout=result.stdout, stderr=result.stderr)\n"
            "except UnicodeDecodeError:\n"
            "    payload = dict(decode_error=True)\n"
            "payload['utf8_mode'] = sys.flags.utf8_mode\n"
            "payload['locale_encoding'] = locale.getpreferredencoding(False)\n"
            "print(json.dumps(payload))\n"
        )
        environment = dict(os.environ, LC_ALL="C", LANG="C", PYTHONCOERCECLOCALE="0")
        result = subprocess.run([sys.executable, "-X", "utf8=0", "-c", program], env=environment,
                                capture_output=True, text=True, encoding="utf-8", check=True)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["utf8_mode"], 0)
        self.assertIn(payload["locale_encoding"].lower(), ["ascii", "us-ascii", "ansi_x3.4-1968"])
        return payload

    def test_utf8_registration_paths_decode_under_an_ascii_parent_locale(self):
        result = self.decode_child(b"program = /fixture/caf\xc3\xa9\n", b"scheduler-\xc3\xb1\n")
        self.assertFalse(result["decode_error"])
        self.assertEqual(result["stdout"], "program = /fixture/caf\u00e9\n")
        self.assertEqual(result["stderr"], "scheduler-\u00f1\n")

    def test_ascii_registration_output_still_decodes(self):
        result = self.decode_child(b"program = /fixture/python\n")
        self.assertFalse(result["decode_error"])
        self.assertEqual(result["stdout"], "program = /fixture/python\n")

    def test_invalid_utf8_is_refused_instead_of_replacing_identity_bytes(self):
        self.assertTrue(self.decode_child(b"program = /fixture/\xff\n")["decode_error"])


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
        custom.write_text("# the owner's custom exporter stays untouched\n", encoding="utf-8")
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

    def test_sensitive_config_is_private_at_first_write_not_after_chmod(self):
        secret = "synthetic-config-secret"
        self.legacy({"EnvironmentVariables": {"GRANOLA_API_KEY": secret}})
        first_write_modes = []
        original_open, original_fdopen = Path.open, os.fdopen

        class Witness:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                self.stream.__enter__()
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self.stream, name)

            def write(self, data):
                if isinstance(data, (bytes, bytearray, memoryview)) and secret.encode() in bytes(data):
                    first_write_modes.append(stat.S_IMODE(os.fstat(self.stream.fileno()).st_mode))
                return self.stream.write(data)

        def opened(path, *args, **kwargs):
            return Witness(original_open(path, *args, **kwargs))

        def fdopened(*args, **kwargs):
            return Witness(original_fdopen(*args, **kwargs))

        previous_mask = os.umask(0o022)
        try:
            with patch.object(Path, "open", opened), patch.object(os, "fdopen", fdopened):
                code, output = self.invoke("--apply", "--adopt")
        finally:
            os.umask(previous_mask)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(len(first_write_modes), 2, "both backup and target writes must be observed")
        self.assertEqual(first_write_modes, [0o600] * len(first_write_modes), "sensitive bytes were written before private mode")
        self.assertNotIn(secret, output)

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

    def test_unknown_truncated_or_contradictory_opt_out_read_preserves_job(self):
        _, before = self.legacy()
        old = self.launch.jobs["com.granola-export"][:]
        for text in [
            'disabled services = {\n"com.granola-export" => unknown\n}\n',
            'disabled services = {\n"com.granola-export" => false\n',
            'disabled services = {\n"com.granola-export" => false\n"com.granola-export" => true\n}\n',
        ]:
            with self.subTest(text=text):
                self.plist.write_bytes(before)
                self.launch.jobs["com.granola-export"] = old[:]
                self.launch.programs["com.granola-export"] = old[0]
                self.launch.disabled_text = text
                self.launch.calls = []
                code, _ = self.invoke("--apply", "--adopt")
                self.assertNotEqual(code, 0)
                self.assertEqual(self.plist.read_bytes(), before)
                self.assertEqual(self.launch.jobs["com.granola-export"], old)
                self.assertFalse(any(c[0] in ["bootstrap", "bootout"] for c in self.launch.calls))

    def test_legacy_true_false_opt_out_format_is_read(self):
        self.launch.disabled_text = 'disabled services = {\n"com.example.other" => true\n"com.granola-export" => false\n}\n'
        self.assertEqual(self.invoke("--apply", "--vault-root", str(self.vault))[0], 0)

    def test_absent_opt_out_in_a_complete_read_is_enabled(self):
        self.launch.disabled_text = "disabled services = {\n}\n"
        self.assertEqual(self.invoke("--apply", "--vault-root", str(self.vault))[0], 0)

    def relative_job(self, env_root=False, working_directory=True):
        old_dir, invoking = self.root / "old-working", self.root / "invoking"
        old_dir.mkdir()
        invoking.mkdir()
        self.vault = old_dir / "vault"
        self.vault.mkdir()
        other = invoking / "vault"
        other.mkdir()
        arguments = [sys.executable, str(self.root / "custom-export.py"), "--meeting-dir", "Chosen notes", "--key-file", "relative-key"]
        environment = {"HOME": str(old_dir / "job-home"), "USERPROFILE": str(old_dir / "job-home")}
        if env_root:
            environment["VAULT_ROOT"] = "vault"
        else:
            arguments += ["--vault-root", "vault"]
        extra = {"ProgramArguments": arguments, "EnvironmentVariables": environment}
        if working_directory:
            extra["WorkingDirectory"] = str(old_dir)
        self.legacy(extra)
        return old_dir, invoking, other

    def execute_registered_empty(self):
        argv = self.launch.jobs["com.granola-export"]
        spec = importlib.util.spec_from_file_location("granola_core", self.skill / "scripts/granola_core.py")
        core = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(core)
        previous_dir = Path.cwd()
        try:
            os.chdir(self.read()["WorkingDirectory"])
            with patch.dict(sys.modules, {"granola_core": core}), patch.object(sys, "argv", argv[1:]), \
                    patch.object(sys, "path", list(sys.path)), patch.object(core, "load_api_key", return_value="fixture"), \
                    patch.object(core, "api_get", return_value={"notes": [], "hasMore": False, "cursor": None}), \
                    contextlib.redirect_stdout(io.StringIO()):
                runpy.run_path(argv[1], run_name="__main__")
        finally:
            os.chdir(previous_dir)

    def check_inherited_relative_root(self, env_root=False):
        old_dir, invoking, other = self.relative_job(env_root=env_root)
        before = json.dumps({"exported": ["kept"], "last_sync": "2026-01-01T00:00:00Z"})
        old_state, other_state = self.vault / ".granola_export_state.json", other / ".granola_export_state.json"
        old_state.write_text(before, encoding="utf-8")
        other_state.write_text(before, encoding="utf-8")
        previous_dir = Path.cwd()
        try:
            os.chdir(invoking)
            code, _ = self.invoke("--apply", "--adopt")
        finally:
            os.chdir(previous_dir)
        self.assertEqual(code, 0)
        args = self.read()["ProgramArguments"]
        with self.subTest(boundary="registered destination"):
            self.assertEqual(args[args.index("--vault-root") + 1], str(self.vault))
        self.assertEqual(args[args.index("--key-file") + 1], "relative-key")
        self.assertEqual(args[args.index("--meeting-dir") + 1], "Chosen notes")
        self.assertEqual(self.read()["WorkingDirectory"], str(old_dir))
        self.assertEqual(self.read()["EnvironmentVariables"]["HOME"], str(old_dir / "job-home"))
        self.execute_registered_empty()
        with self.subTest(boundary="actual old state"):
            self.assertNotEqual(old_state.read_text(encoding="utf-8"), before)
        with self.subTest(boundary="other state untouched"):
            self.assertEqual(other_state.read_text(encoding="utf-8"), before)

    def test_inherited_argument_root_keeps_the_old_runtime_directory(self):
        self.check_inherited_relative_root()

    def test_inherited_environment_root_keeps_the_old_runtime_directory(self):
        self.check_inherited_relative_root(env_root=True)

    def test_inherited_relative_root_without_runtime_context_requires_explicit_choice(self):
        _, invoking, _ = self.relative_job(working_directory=False)
        before = self.plist.read_bytes()
        old = self.launch.jobs["com.granola-export"][:]
        previous_dir = Path.cwd()
        try:
            os.chdir(invoking)
            code, _ = self.invoke("--apply", "--adopt")
        finally:
            os.chdir(previous_dir)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.plist.read_bytes(), before)
        self.assertEqual(self.launch.jobs["com.granola-export"], old)
        self.assertFalse(any(c[0] in ["bootstrap", "bootout"] for c in self.launch.calls))

    def test_explicit_new_relative_root_and_key_use_the_invokers_directory(self):
        old_dir, invoking, other = self.relative_job()
        previous_dir = Path.cwd()
        try:
            os.chdir(invoking)
            code, _ = self.invoke("--apply", "--adopt", "--vault-root", "vault", "--key-file", "new-key")
        finally:
            os.chdir(previous_dir)
        self.assertEqual(code, 0)
        args = self.read()["ProgramArguments"]
        self.assertEqual(args[args.index("--vault-root") + 1], str(other))
        self.assertEqual(args[args.index("--key-file") + 1], str(invoking / "new-key"))
        self.assertEqual(self.read()["WorkingDirectory"], str(old_dir))

    def test_inherited_tilde_is_literal_and_does_not_expand_against_installer_home(self):
        old_dir, invoking, _ = self.relative_job()
        literal = old_dir / "~" / "vault"
        literal.mkdir(parents=True)
        caller_home = invoking / "home"
        (caller_home / "vault").mkdir(parents=True)
        data = self.read()
        args = data["ProgramArguments"]
        args[args.index("--vault-root") + 1] = "~/vault"
        self.plist.write_bytes(plistlib.dumps(data))
        self.launch.jobs["com.granola-export"] = args[:]
        with patch.dict(os.environ, {"HOME": str(caller_home), "USERPROFILE": str(caller_home)}):
            code, _ = self.invoke("--apply", "--adopt")
        self.assertEqual(code, 0)
        updated = self.read()["ProgramArguments"]
        self.assertEqual(updated[updated.index("--vault-root") + 1], str(literal))
        self.assertEqual(updated[updated.index("--key-file") + 1], "relative-key")
        self.assertEqual(self.read()["EnvironmentVariables"]["HOME"], str(old_dir / "job-home"))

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
        state.write_text(json.dumps({"exported": ["kept"], "last_sync": "2026-01-01T00:00:00Z"}), encoding="utf-8")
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
