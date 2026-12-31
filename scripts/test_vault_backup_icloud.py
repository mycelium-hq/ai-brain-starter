#!/usr/bin/env python3
"""Which old backups leave the Mac's disk, with invented files and a pretend macOS (tickets#9182)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vault_backup_icloud as icloud  # noqa: E402

UP, WAITING, SENDING, FAILED, SILENT = (
    [True, False, "nothing"], [False, False, "nothing"], [True, True, "nothing"], [True, False, "something"],
    ["nothing", "nothing", "nothing"])


class PretendMac(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = os.path.join(self.tmp, "Library", "Mobile Documents", "Backups")
        os.makedirs(self.folder)
        self.states, self.freed, self.asked, self.refuses = {}, [], [], False
        self.osascript = None  # an answer of its own, in place of the states
        self.only_in_cloud = set()
        self.macos = "14.0"
        for patch in (mock.patch.object(icloud.sys, "platform", "darwin"),
                      mock.patch.object(icloud.platform, "mac_ver", lambda: (self.macos, ("", "", ""), "")),
                      mock.patch.object(icloud.subprocess, "run", self.mac),
                      mock.patch.object(icloud, "on_this_mac", lambda p: os.path.exists(p) and p not in self.only_in_cloud)):
            patch.start()
            self.addCleanup(patch.stop)

    def mac(self, command, **_):
        if command[0] == "/usr/bin/brctl":
            self.assertEqual(command[1], "evict")
            if not self.refuses:
                self.freed.append(os.path.basename(command[2]))
            return subprocess.CompletedProcess(command, int(self.refuses), "", "")
        self.assertEqual(command[0], "/usr/bin/osascript")
        paths = command[5:]
        self.asked += [os.path.basename(p) for p in paths]
        if isinstance(self.osascript, Exception):
            raise self.osascript
        if self.osascript is not None:
            return self.osascript
        return subprocess.CompletedProcess(command, 0, json.dumps([self.states[os.path.basename(p)] for p in paths]), "")

    def night(self, *states):
        """Snapshots newest first, each with what macOS says about it. Returns what the person is told."""
        self.paths = []
        for n, state in enumerate(states):
            name = f"vault-backup-{n}.tar.gz"
            with open(os.path.join(self.folder, name), "wb") as f:
                f.write(b"notes")
            self.states[name] = state
            self.paths.append(os.path.join(self.folder, name))
        told = "\n".join(icloud.free(self.folder, self.paths))
        self.assertTrue(all(os.path.exists(p) for p in self.paths))  # freed is never deleted
        return told

    def test_the_older_uploaded_ones_are_freed_and_the_newest_two_stay(self):
        self.assertIn("copy of 3 older", self.night(UP, UP, UP, UP, UP))
        self.assertEqual(self.freed, ["vault-backup-2.tar.gz", "vault-backup-3.tar.gz", "vault-backup-4.tar.gz"])

    def test_one_that_icloud_does_not_have_whole_stays(self):
        told = self.night(UP, UP, WAITING, SENDING, FAILED, UP)
        self.assertEqual(self.freed, ["vault-backup-5.tar.gz"])
        self.assertIn("3 older snapshot(s) stay", told)

    def test_when_macos_does_not_say_it_stays_and_the_run_tells(self):
        self.assertIn("did not say whether iCloud has 2", self.night(UP, UP, SILENT, [None, None, None]))
        done = subprocess.CompletedProcess
        for answer in (done([], 1, "", "not allowed"), done([], 0, "", ""), done([], 0, "[[true", ""), done([], 0, "null", ""),
                       done([], 0, json.dumps([UP]), ""), OSError("no such program"), subprocess.TimeoutExpired("osascript", 120)):
            self.osascript = answer
            with self.subTest(answer=answer):
                self.assertIn("did not say whether iCloud has 2", self.night(UP, UP, UP, UP))
        self.assertEqual(self.freed, [])

    def test_two_stay_on_the_disk_when_a_newer_one_is_only_in_icloud(self):
        self.only_in_cloud = {os.path.join(self.folder, "vault-backup-1.tar.gz")}
        self.night(UP, UP, UP, UP)
        self.assertEqual(self.freed, ["vault-backup-3.tar.gz"])
        self.assertEqual(icloud.count(self.folder, self.paths), ["3 on this Mac, 1 only in iCloud"])

    def test_a_refusal_is_said_and_never_counted_as_freed(self):
        self.refuses = True
        told = self.night(UP, UP, UP)
        self.assertIn("did not free 1", told)
        self.assertNotIn("Freed", told)

    def test_where_a_freed_file_would_change_its_name_nothing_is_freed(self):
        for self.macos in ("13.7", "10.16", ""):
            self.assertEqual(self.night(UP, UP, UP, UP), "")
        self.assertEqual((self.asked, self.freed), ([], []))
        self.assertEqual(icloud.count(self.folder, self.paths), ["4 on this Mac, 0 only in iCloud"])

    def test_another_folder_is_left_alone(self):
        self.folder = os.path.join(self.tmp, "External disk")
        os.makedirs(self.folder)
        self.assertEqual(self.night(UP, UP, UP, UP), "")
        self.assertEqual((self.asked, self.freed), ([], []))
        self.assertIsNone(icloud.uploaded(self.folder, self.paths))
        self.assertEqual(icloud.count(self.folder, self.paths), [])


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "vault-backup.sh is for macOS and Linux")
class TheNightlyRun(unittest.TestCase):
    """The real vault-backup.sh, with the freeing step replaced by one that writes down what it was given."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        scripts, self.dest, self.vault = (os.path.join(self.tmp, n) for n in ("scripts", "backups", "vault"))
        for folder in (scripts, self.dest, self.vault):
            os.makedirs(folder)
        self.script = os.path.join(scripts, "vault-backup.sh")
        for name in os.listdir(HERE):
            if name.startswith(("vault", "check-vault")) and name != "vault_backup_icloud.py":
                os.symlink(os.path.join(HERE, name), os.path.join(scripts, name))
        os.symlink(os.path.join(HERE, "..", "hooks"), os.path.join(self.tmp, "hooks"))
        self.given = os.path.join(self.tmp, "given")
        with open(os.path.join(scripts, "vault_backup_icloud.py"), "w", encoding="utf-8") as f:
            f.write(f"import json, sys\njson.dump([sys.argv[1:], sys.stdin.read().splitlines()], open({self.given!r}, 'w'))\n"
                    "print('3 on this Mac, 1 only in iCloud')\nsys.exit(1)\n")
        with open(os.path.join(self.vault, "note.md"), "w", encoding="utf-8") as f:
            f.write("a note")
        conf = os.path.join(self.tmp, "conf.json")
        with open(conf, "w", encoding="utf-8") as f:
            json.dump({"vaults": {self.vault: {"dest": self.dest, "encrypt": False, "keep": 4}}}, f)
        self.env = dict(os.environ, HOME=self.tmp, USERPROFILE=self.tmp, VAULT_BACKUP_CONF=conf,
                        VAULT_BACKUP_MARKER=os.path.join(self.tmp, "marker"))
        for day in range(1, 6):
            old = os.path.join(self.dest, f"vault-backup-2026010{day}-030000.tar.gz")
            with open(old, "wb") as f:
                f.write(b"old")
            os.utime(old, (1767200000 + day * 86400,) * 2)

    def backup(self, command):
        return subprocess.run(["bash", self.script, command, "--vault", self.vault], env=self.env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)

    def test_it_is_given_the_kept_snapshots_newest_first_and_its_trouble_never_fails_the_night(self):
        done = self.backup("run")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(self.given, encoding="utf-8") as f:
            args, paths = json.load(f)
        self.assertEqual(args, ["free", self.dest])
        there = sorted((os.path.join(self.dest, n) for n in os.listdir(self.dest)), reverse=True)
        self.assertEqual(paths, there)
        self.assertEqual(len(paths), 4)
        self.assertEqual([p[-15:-7] for p in paths[1:]], ["5-030000", "4-030000", "3-030000"])

    def test_status_says_how_many_are_on_this_mac(self):
        self.assertIn("5 in destination (3 on this Mac, 1 only in iCloud)", self.backup("status").stdout)


if __name__ == "__main__":
    unittest.main()
