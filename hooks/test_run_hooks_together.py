#!/usr/bin/env python3
"""run-hooks-together.py must mean what the separate hooks meant. Every case here runs the same made-up
hook twice: through its own shell line, as Claude Code runs it today, and through the runner.

Run: python3 hooks/test_run_hooks_together.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "run-hooks-together.py")
spec = importlib.util.spec_from_file_location("together", RUNNER)
together = importlib.util.module_from_spec(spec)
spec.loader.exec_module(together)
PY = sys.executable
ECHO = "echo '{\"continue\":true,\"suppressOutput\":true}'"

SCRIPTS = {
    "allow": "pass",
    "block2": "import sys; print('no: rule A', file=sys.stderr); sys.exit(2)",
    "deny": "import json; print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'no: rule B'}}))",
    "ask": "import json; print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'ask','permissionDecisionReason':'sure?'}}))",
    "warn": "import json,sys; d=json.load(sys.stdin); print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','additionalContext':'saw '+d['tool_input']['command']}}))",
    "crash": "raise RuntimeError('boom')",
    "syntax": "def (:",
    "exit3": "import sys; print('odd', file=sys.stderr); sys.exit(3)",
    "hard_exit": "import os; os._exit(7)",
    "killed": "import os,signal; os.kill(os.getpid(), signal.SIGKILL)",
    "crash_after_deny": "import json; print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','permissionDecision':'deny','permissionDecisionReason':'no'}}), flush=True); raise RuntimeError()",
    "big_output": "import json; print(json.dumps({'hookSpecificOutput':{'hookEventName':'PreToolUse','additionalContext':'x'*300000}}))",
    "stdin_fd": "import os,json; print(json.dumps({'systemMessage': str(len(os.read(0, 40)))}))",
    "from_child": "import subprocess; subprocess.run(['/bin/sh','-c','echo \"{\\\\\"systemMessage\\\\\":\\\\\"child\\\\\"}\"'])",
    "main_guard": "import sys\nif __name__ == '__main__':\n    sys.stderr.write(sys.argv[0].rsplit('/',1)[-1]); sys.exit(2)",
}
WRAPPERS = {
    "guarded": "if [ -f {s} ] && [ -r {s} ]; then {py} {s}; fi",
    "guarded-else": "if [ -f {s} ] && [ -r {s} ]; then {py} {s}; else " + ECHO + "; fi",
    "or-true": "[ -f {s} ] && {py} {s} || true",
    "or-echo": "{py} {s} 2>/dev/null || " + ECHO,
    "or-echo-loud": "{py} {s} || " + ECHO,
    "plain": "{py} {s}",
}


def meaning(code, out, err):
    """What Claude Code does with one hook's answer."""
    try:
        data = json.loads(out.strip()) if out.strip().startswith("{") else {}
    except ValueError:
        data = {}
    spec_ = data.get("hookSpecificOutput") or {}
    decision = spec_.get("permissionDecision")
    return {"blocked": code == 2 or decision == "deny", "ask": decision == "ask",
            "context": spec_.get("additionalContext"),
            "reason": (spec_.get("permissionDecisionReason") if decision in ("deny", "ask") else
                       err.strip() if code == 2 else None)}


@unittest.skipUnless(hasattr(os, "fork"), "the runner is Unix only: it forks")
class Together(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        for name, body in SCRIPTS.items():
            with open(os.path.join(self.root, name + ".py"), "w", encoding="utf-8") as f:
                f.write(body + "\n")
        self.payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}})

    def line(self, script, wrapper):
        return WRAPPERS[wrapper].replace("{py}", PY).replace("{s}", os.path.join(self.root, script + ".py"))

    def alone(self, command, payload=None):
        r = subprocess.run(["/bin/sh", "-c", command], input=payload or self.payload, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        return r.returncode, r.stdout, r.stderr

    def runner(self, entries, payload=None, event="PreToolUse"):
        listed = os.path.join(self.root, "list.json")
        for e in entries:
            e.setdefault("python", PY)
        with open(listed, "w", encoding="utf-8") as f:
            json.dump({event: entries}, f)
        r = subprocess.run([PY, RUNNER, "run", event, "--list", listed], input=payload or self.payload,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return r.returncode, r.stdout, r.stderr

    def same(self, script, wrapper, payload=None):
        command = self.line(script, wrapper)
        self.assertIsNotNone(together.parse(command), command)  # forked here, not handed to a shell
        old = meaning(*self.alone(command, payload))
        new = meaning(*self.runner([{"command": command}], payload))
        self.assertEqual(old, new, f"{script} under {wrapper}")
        return new

    def test_every_behaviour_under_every_wrapper(self):
        for script in SCRIPTS:
            for wrapper in WRAPPERS:
                with self.subTest(script=script, wrapper=wrapper):
                    if script in ("crash", "syntax", "exit3", "hard_exit", "killed"):
                        old = meaning(*self.alone(self.line(script, wrapper)))
                        new = meaning(*self.runner([{"command": self.line(script, wrapper)}]))
                        self.assertEqual((old["blocked"], old["ask"]), (new["blocked"], new["ask"]))
                    else:
                        self.same(script, wrapper)

    def test_a_block_is_still_a_block(self):
        for script, wrapper in (("block2", "guarded"), ("block2", "plain"), ("deny", "or-true"), ("deny", "or-echo")):
            with self.subTest(script=script, wrapper=wrapper):
                self.assertTrue(self.same(script, wrapper)["blocked"])

    def test_one_block_among_crashes_and_warnings_still_blocks_and_keeps_what_the_others_said(self):
        for blocker in ("block2", "deny"):
            with self.subTest(blocker=blocker):
                code, out, err = self.runner([{"command": self.line(s, "guarded")} for s in ("crash", "warn", "killed", blocker, "syntax", "ask")])
                got = meaning(code, out, err)
                self.assertTrue(got["blocked"])
                self.assertIn("rule " + ("A" if blocker == "block2" else "B"), out + err)
                self.assertIn("saw ls", out)
                self.assertIn("crash.py failed (exit 1)", out)

    def test_two_blocks_show_both_reasons(self):
        code, out, err = self.runner([{"command": self.line(s, "guarded")} for s in ("block2", "deny")])
        self.assertEqual(code, 2)
        for text in (out, err):
            self.assertIn("rule A", text)
            self.assertIn("rule B", text)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_hang_is_stopped_said_and_does_not_lose_the_others(self):
        with open(os.path.join(self.root, "hang.py"), "w", encoding="utf-8") as f:
            f.write("import time\ntime.sleep(60)\n")
        started = time.monotonic()
        code, out, err = self.runner([{"command": self.line("hang", "guarded"), "timeout": 1},
                                      {"command": self.line("block2", "guarded")}])
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(code, 2)
        self.assertIn("hang.py did not finish", out)

    def test_a_hang_after_a_guard_that_reads_its_input_does_not_lose_the_block(self):
        with open(os.path.join(self.root, "reader.py"), "w", encoding="utf-8") as f:
            f.write("import sys,json\njson.load(sys.stdin)\nprint('no: rule C', file=sys.stderr)\nsys.exit(2)\n")
        with open(os.path.join(self.root, "hang.py"), "w", encoding="utf-8") as f:
            f.write("import time\ntime.sleep(60)\n")
        code, out, err = self.runner([{"command": self.line("reader", "guarded"), "timeout": 3},
                                      {"command": self.line("hang", "guarded"), "timeout": 3}])
        self.assertEqual(code, 2, out + err)
        self.assertIn("rule C", err)
        self.assertNotIn("reader.py did not finish", out)

    def test_an_answer_of_the_wrong_shape_does_not_lose_the_others(self):
        with open(os.path.join(self.root, "odd.py"), "w", encoding="utf-8") as f:
            f.write("print('{\"systemMessage\": {\"a\": 1}, \"hookSpecificOutput\": [1], \"reason\": 5}')\n")
        code, out, err = self.runner([{"command": self.line(s, "guarded")} for s in ("odd", "block2", "warn")])
        self.assertEqual(code, 2, out + err)
        self.assertIn("rule A", err)
        self.assertIn("saw ls", out)

    def test_a_check_that_leaves_a_process_behind_still_blocks(self):
        with open(os.path.join(self.root, "leaves.py"), "w", encoding="utf-8") as f:
            f.write("import os,sys,time\n"
                    "if os.fork() == 0:\n"
                    "    null = os.open(os.devnull, os.O_RDWR)\n"
                    "    for fd in (0, 1, 2):\n"
                    "        os.dup2(null, fd)\n"
                    "    time.sleep(8)\n"
                    "    os._exit(0)\n"
                    "print('no: rule D', file=sys.stderr)\n"
                    "sys.exit(2)\n")
        code, out, err = self.runner([{"command": self.line("leaves", "guarded"), "timeout": 5}])
        self.assertEqual(code, 2, out + err)
        self.assertIn("rule D", err)

    def test_checks_run_side_by_side(self):
        for i in range(6):
            with open(os.path.join(self.root, f"slow{i}.py"), "w", encoding="utf-8") as f:
                f.write("import sys,time\nsys.stdin.read()\ntime.sleep(1)\n")
        started = time.monotonic()
        self.runner([{"command": self.line(f"slow{i}", "guarded")} for i in range(6)])
        self.assertLess(time.monotonic() - started, 4)

    def test_a_missing_script_means_what_its_wrapper_made_it_mean(self):
        for wrapper in WRAPPERS:
            with self.subTest(wrapper=wrapper):
                self.same("not_there", wrapper)

    def test_a_large_input_reaches_every_check(self):
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "x" * 400000}})
        self.assertEqual(self.same("warn", "guarded", payload)["context"], "saw " + "x" * 400000)

    def test_a_line_it_does_not_recognise_runs_in_a_shell_as_before(self):
        command = f"echo '{{\"systemMessage\":\"hi\"}}'; {PY} {self.root}/block2.py"
        self.assertIsNone(together.parse(command))
        code, out, err = self.runner([{"command": command}])
        self.assertEqual(code, 2)
        self.assertIn("rule A", err)

    def test_the_registered_line_stops_the_command_when_the_runner_cannot_run(self):
        listed = os.path.join(self.root, "no-such-list.json")
        command = together._entry_command("PreToolUse", listed, [self.line("allow", "plain")])
        for install in (False, True):  # the copy itself gone, then the list gone
            with self.subTest(installed=install):
                if install:
                    together.install_runner(listed)
                code, _, err = self.alone(command)
                self.assertEqual(code, 2)
                self.assertTrue(err.strip())
        self.assertIn("could not run", err)


@unittest.skipUnless(hasattr(os, "fork"), "the runner is Unix only: it forks")
class Switching(unittest.TestCase):
    def settings(self):
        hook = lambda name: {"type": "command", "command": f"{PY} /h/{name}.py"}
        return {"env": {"A": "1"}, "hooks": {
            "PreToolUse": [{"matcher": "Bash", "hooks": [hook("one"), hook("two")]},
                           {"matcher": "Bash|Edit", "hooks": [hook("both")]},
                           {"matcher": "Edit", "hooks": [hook("edit_only")]},
                           {"matcher": "", "hooks": [hook("every_tool")]},
                           {"matcher": "Bash", "hooks": [dict(hook("conditional"), **{"if": "Bash(git *)"})]}],
            "Stop": [{"hooks": [hook("stop")]}]}}

    def covering(self, settings, tool, listed):
        found = []
        for group in settings["hooks"]["PreToolUse"]:
            m = group.get("matcher", "")
            if m == "" or tool in m.split("|"):
                for h in group["hooks"]:
                    if together.NAME in h["command"]:
                        found += [e["command"] for e in listed["PreToolUse"]]
                    else:
                        found.append(h["command"])
        return sorted(found)

    def switch(self, settings, listed):
        return together.switched(settings, listed, together.LIST, starts_as=lambda py: py)

    def test_every_tool_keeps_exactly_the_checks_it_had(self):
        before = self.settings()
        after, listed = self.switch(before, {})
        for tool in ("Bash", "Edit", "Write"):
            self.assertEqual(self.covering(before, tool, {}), self.covering(after, tool, listed), tool)
        self.assertEqual(len(listed["PreToolUse"]), 3)
        self.assertEqual(after["env"], before["env"])
        self.assertEqual(after["hooks"]["Stop"], before["hooks"]["Stop"])

    def test_switching_again_after_an_installer_added_them_back_runs_nothing_twice(self):
        after, listed = self.switch(self.settings(), {})
        after["hooks"]["PreToolUse"] += self.settings()["hooks"]["PreToolUse"][:2]  # as merge_hooks would
        again, listed = self.switch(after, listed)
        for tool in ("Bash", "Edit"):
            self.assertEqual(self.covering(self.settings(), tool, {}), self.covering(again, tool, listed), tool)

    def test_two_wrappers_of_one_script_are_two_checks(self):
        settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": f"{PY} /h/x.py"},
            {"type": "command", "command": f"{PY} /h/x.py || {ECHO}"}]}]}}
        self.assertEqual(len(self.switch(settings, {})[1]["PreToolUse"]), 2)

    def test_restore_gives_every_tool_its_checks_back(self):
        before = self.settings()
        after, listed = self.switch(before, {})
        back = together.restored(after, listed)
        self.assertNotIn(together.NAME, json.dumps(back))
        self.assertNotIn('"python"', json.dumps(back))
        def shape(x):  # two groups under one matcher run the same as one
            by = {}
            for g in x["hooks"]["PreToolUse"]:
                by.setdefault(g.get("matcher"), []).extend(h["command"] for h in g["hooks"])
            return {m: sorted(c) for m, c in by.items()}
        self.assertEqual(shape(back), shape(before))

    def test_the_command_line_writes_a_copy_first_and_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            settings, listed = os.path.join(root, "settings.json"), os.path.join(root, "list.json")
            with open(settings, "w", encoding="utf-8") as f:
                json.dump(self.settings(), f)
            run = lambda *a: subprocess.run([PY, RUNNER, *a, "--settings", settings, "--list", listed], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(run("switch", "--dry-run").returncode, 0)
            self.assertEqual(sorted(os.listdir(root)), ["settings.json"])
            self.assertEqual(run("switch").returncode, 0)
            time.sleep(1.1)  # copies are named by the second
            self.assertEqual(run("switch").returncode, 0)
            before = sorted(f for f in os.listdir(root) if f.startswith("settings.json.before-hooks-together"))
            with open(os.path.join(root, before[-1]), encoding="utf-8") as f:  # the copy the runner's message names: the unswitched one
                self.assertEqual(json.load(f), self.settings())
            os.rename(listed, listed + ".away")
            with open(settings, encoding="utf-8") as f:
                switched = f.read()
            for action in ("restore", "switch"):  # with no list, neither may write "no checks"
                self.assertEqual(run(action).returncode, 1, action)
            with open(settings, encoding="utf-8") as f:
                self.assertEqual(f.read(), switched)
            os.rename(listed + ".away", listed)
            self.assertEqual(run("restore").returncode, 0)
            self.assertTrue(os.path.exists(listed))  # a session still on the old line reads it


@unittest.skipUnless(hasattr(os, "fork"), "the runner is Unix only: it forks")
class Installer(unittest.TestCase):
    """An update must leave a switched install switched, with each check once, and an uninstall must find them all."""

    INSTALLER = os.path.join(HERE, "..", "scripts", "install-hooks-user-level.py")

    def commands(self, root):
        with open(os.path.join(root, ".claude", "settings.json"), encoding="utf-8") as f:
            settings = json.load(f)
        listed = together.read_list(os.path.join(root, ".claude", "hooks-together.json"))
        view = together.restored(settings, listed)
        found = sorted((e, g.get("matcher"), h["command"]) for e, groups in view["hooks"].items() for g in groups for h in g["hooks"])
        return settings, found

    def test_update_and_uninstall_of_a_switched_install(self):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, HOME=root, USERPROFILE=root)
            env.pop("CLAUDE_CONFIG_DIR", None)
            env.pop("VAULT_ROOT", None)
            settings = os.path.join(root, ".claude", "settings.json")
            os.makedirs(os.path.join(root, ".claude", "skills"))
            os.symlink(os.path.dirname(HERE), os.path.join(root, ".claude", "skills", "ai-brain-starter"))
            run = lambda *a: subprocess.run([PY, *a], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=300)
            install = lambda *a: run(self.INSTALLER, "--settings", settings, "--quiet", *a)
            self.assertEqual(install().returncode, 0)
            _, plain = self.commands(root)
            switched = run(RUNNER, "switch", "--settings", settings, "--list", os.path.join(root, ".claude", "hooks-together.json"))
            self.assertEqual(switched.returncode, 0, switched.stderr)
            after_switch, found = self.commands(root)
            self.assertEqual(found, plain)
            again = install()
            self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
            after_update, found = self.commands(root)
            self.assertEqual(found, plain)
            self.assertTrue(together.is_switched(after_update))
            runner = together.installed_runner(os.path.join(root, ".claude", "hooks-together.json"))
            answer = subprocess.run(["/bin/sh", "-c", after_update["hooks"]["PreToolUse"][0]["hooks"][0]["command"]],
                                    input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "printenv"}, "cwd": root}),
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
            self.assertTrue(os.path.isfile(runner))
            self.assertEqual(answer.returncode, 2, answer.stdout + answer.stderr)  # the env-dump guard, through the runner
            with open(settings, encoding="utf-8") as f:
                switched_text = f.read()
            hooks_dir = os.path.join(HERE, "..")
            healed = run(os.path.join(hooks_dir, "scripts", "heal-journal-guard.py"))  # runs at every session start
            self.assertEqual(healed.returncode, 0, healed.stderr)
            behind = subprocess.run([PY, os.path.join(hooks_dir, "hooks", "surface-deployed-hooks-behind.py")], input="{}",
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
            self.assertNotIn("not active", behind.stdout)
            with open(settings, encoding="utf-8") as f:
                self.assertEqual(f.read(), switched_text)

            # The same repair when one of its two registrations really is gone: only that one comes back.
            damaged = json.loads(switched_text)
            damaged["hooks"]["PreToolUse"] = [g for g in damaged["hooks"]["PreToolUse"] if not (
                "Write" in g.get("matcher", "") and any("journal-saved" in h["command"] for h in g["hooks"]))]
            with open(settings, "w", encoding="utf-8") as f:
                json.dump(damaged, f)
            healed = subprocess.run([PY, os.path.join(hooks_dir, "scripts", "heal-journal-guard.py"), "--heal-now"],
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=200)
            self.assertEqual(healed.returncode, 0, healed.stderr)
            with open(settings, encoding="utf-8") as f:
                after = json.load(f)["hooks"]["PreToolUse"]
            lines = [(g.get("matcher"), h["command"]) for g in after for h in g["hooks"]]
            self.assertEqual(len([c for _, c in lines if "run-hooks-together.py" in c]), 1, lines)
            self.assertFalse([c for m, c in lines if m == "Bash" and "journal-saved" in c], lines)
            self.assertTrue([c for m, c in lines if m and "Write" in m and "journal-saved" in c], lines)
            with open(settings, "w", encoding="utf-8") as f:
                f.write(switched_text)
            listed = os.path.join(root, ".claude", "hooks-together.json")
            os.rename(listed, listed + ".away")
            self.assertEqual(install().returncode, 2)  # an update must not rebuild from a list that is gone
            with open(settings, encoding="utf-8") as f:
                self.assertEqual(f.read(), switched_text)
            os.rename(listed + ".away", listed)
            removed = install("--uninstall")
            self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
            with open(settings, encoding="utf-8") as f:
                left = f.read()
            self.assertNotIn(together.NAME, left)
            self.assertNotIn("ai-brain-starter/hooks/observe-tool-calls.py", left)


if __name__ == "__main__":
    unittest.main()
