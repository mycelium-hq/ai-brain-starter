#!/usr/bin/env python3
"""vault-backup.sh with restic, on real restic: what a member depends on after a broken computer (tickets#9182).

Skipped, never passed, where restic is not installed.
"""
import contextlib
import glob
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "vault-backup.sh")
spec = importlib.util.spec_from_file_location("vbr", os.path.join(HERE, "vault_backup_restic.py"))
vbr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vbr)


@unittest.skipUnless(vbr.restic_path() and os.name != "nt", "restic is not installed")
class Restic(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.vault, self.dest = os.path.join(self.tmp, "my vault"), os.path.join(self.tmp, "backups")
        self.stores, self.conf = os.path.join(self.tmp, "stores"), os.path.join(self.tmp, "conf.json")
        os.makedirs(self.dest)
        for rel, data in (("Notes/día uno.md", b"uno"), ("Photos/big.jpg", os.urandom(3_000_000)),
                          ("node_modules/x/y.js", b"cache"), ("Big Folder/out.txt", b"left out"),
                          ("Notes/Big Folder/kept.txt", b"kept"), ("clip.MP4", b"video")):
            self.write(rel, data)
        os.symlink("Notes/día uno.md", os.path.join(self.vault, "link.md"))
        passfile = os.path.join(self.tmp, "pass")
        with open(passfile, "w", encoding="utf-8") as f:
            f.write("test passphrase\n")
        self.command = f'cat "{passfile}"'
        with open(self.conf, "w", encoding="utf-8") as f:
            json.dump({"vaults": {self.vault: {"dest": self.dest, "encrypt": True, "keep": 2, "keychain_account": "t",
                                               "store_kind": f"file:{passfile}", "excludes": ["Big Folder"],
                                               "exclude_exts": ["mp4"]}}}, f)
        self.env = dict(os.environ, HOME=self.tmp, USERPROFILE=self.tmp, VAULT_BACKUP_CONF=self.conf, VAULT_BACKUP_STORE_DIR=self.stores,
                        VAULT_BACKUP_MARKER=os.path.join(self.tmp, "marker"))
        self.copy, self.store = os.path.join(self.dest, "restic-store-t"), os.path.join(self.stores, "t")
        time.sleep(2.5)  # so the files are clearly older than the first night

    def write(self, rel, data):
        path = os.path.join(self.vault, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.fill(path, data)

    def fill(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def sh(self, *args, ok=True):
        done = subprocess.run(["bash", SCRIPT, *args, "--vault", self.vault], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env, timeout=300)
        if ok:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def night(self):
        out = self.sh("run").stdout
        time.sleep(1.1)  # archives are named by the second
        return out

    def size(self, folder):
        return sum(vbr.store_files(folder).values())

    def archives(self):
        return glob.glob(os.path.join(self.dest, "vault-backup-*"))

    def restored(self):
        out = os.path.join(self.tmp, "back")
        shutil.rmtree(out, True)
        env = dict(self.env, RESTIC_PASSWORD_COMMAND=self.command)
        subprocess.run([vbr.restic_path(), "-r", self.copy, "restore", f"latest:{self.vault}", "--target", out],
                       check=True, capture_output=True, env=env, timeout=300)
        return out

    def read(self, root, rel):
        with open(os.path.join(root, rel), "rb") as f:
            return f.read()

    def nights_listed(self):
        env = dict(self.env, RESTIC_PASSWORD_COMMAND=self.command)
        return json.loads(subprocess.run([vbr.restic_path(), "-r", self.copy, "snapshots", "--json", "--no-lock"],
                                         capture_output=True, check=True, env=env, timeout=300).stdout)

    def drop(self, later=0, ask=lambda copy, paths: None):
        return vbr.drop_old(self.store, self.copy, self.store + ".sent.json", ask=ask, now=time.time() + later)

    def as_the_script_would(self):
        """For calling the module directly: it finds the excludes and HOME where the script would."""
        before = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(before)))
        os.environ.update(HOME=self.tmp, USERPROFILE=self.tmp)

    def put_back(self, *rels):
        for rel in rels:
            os.makedirs(os.path.dirname(os.path.join(self.store, rel)), exist_ok=True)
            shutil.copyfile(os.path.join(self.copy, rel), os.path.join(self.store, rel))

    def proven(self):
        self.sh("use", "trial")
        self.assertIn("restic is proven", self.night())
        self.sh("use", "restic")

    def test_it_is_used_only_after_a_copy_was_restored_and_matched(self):
        self.assertNotEqual(self.sh("use", "restic", ok=False).returncode, 0)
        self.night()
        self.assertEqual(len(self.archives()), 1)
        self.assertFalse(os.path.exists(self.copy))  # nothing changes until asked
        self.sh("use", "trial")
        out = self.night()
        self.assertIn("match the vault", out)
        self.assertEqual(len(self.archives()), 2)  # the usual backup went on as before
        self.sh("use", "restic")

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "root reads and removes everything")
    def test_a_note_rewritten_since_with_its_old_date_is_not_a_failed_restore(self):
        self.proven()
        note = os.path.join(self.vault, "Notes/día uno.md")
        real, damaged = vbr.restic, []
        as_bad, as_unreadable = (lambda path: self.fill(path, b"bad")), (lambda path: os.chmod(path, 0))

        def check():
            vbr.compare(self.vault, self.copy, self.command, ["./Big Folder", "*.mp4", "*.MP4", "node_modules"])

        def damaging(how):
            def restic(repo, command, *args, **more):
                done = real(repo, command, *args, **more)
                if args[0] == "restore":
                    how(os.path.join(args[args.index("--target") + 1], "Notes/día uno.md"))
                    damaged.append(1)
                return done
            return restic

        self.as_the_script_would()
        check()
        vbr.restic = damaging(as_bad)
        self.addCleanup(setattr, vbr, "restic", real)
        with self.assertRaisesRegex(vbr.Stop, "does NOT match"):  # untouched since the night: a bad restore
            check()
        vbr.restic = real
        old = os.stat(note)
        self.write("Notes/día uno.md", b"uno, with a label")
        os.utime(note, ns=(old.st_atime_ns, old.st_mtime_ns))
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            check()
        self.assertIn("(1 touched since that night, not counted)", said.getvalue())
        vbr.restic = damaging(as_unreadable)
        with self.assertRaisesRegex(vbr.Stop, "does NOT match"):  # the copy's own file cannot be read
            check()
        self.assertEqual(len(damaged), 2)
        vbr.restic = real
        os.chmod(note, 0)  # also newer than the night, but nobody can say it matches
        self.addCleanup(os.chmod, note, 0o600)
        with self.assertRaisesRegex(vbr.Stop, "does NOT match"):
            check()
        os.chmod(note, 0o600)
        for rel in ("Photos/big.jpg", "Notes/Big Folder/kept.txt"):
            self.write(rel, b"other")
        with self.assertRaisesRegex(vbr.Stop, "too little could be compared"):  # says nothing about the copy
            check()

    def test_a_normal_night_sends_what_changed_and_the_copy_alone_restores_everything(self):
        self.proven()
        before, archives = self.size(self.copy), len(self.archives())
        self.write("Notes/new.md", b"today")
        self.night()
        self.assertEqual(len(self.archives()), archives)  # no whole archive any more
        self.assertLess(self.size(self.copy) - before, 200_000)  # not the 3 MB photo again
        checking = importlib.util.spec_from_file_location("cvb", os.path.join(HERE, "check-vault-backup.py"))
        checker = importlib.util.module_from_spec(checking)
        checking.loader.exec_module(checker)
        for archive in self.archives():
            os.remove(archive)
        with open(self.conf, encoding="utf-8") as f:
            entry = json.load(f)["vaults"][self.vault]
        self.assertLess(checker.check_vault_backup(entry), 1)  # not reported as a backup that stopped
        shutil.rmtree(self.stores)  # the computer is gone
        back = self.restored()
        for rel in ("Notes/día uno.md", "Photos/big.jpg", "Notes/new.md", "Notes/Big Folder/kept.txt"):
            self.assertEqual(self.read(back, rel), self.read(self.vault, rel), rel)
        self.assertTrue(os.path.islink(os.path.join(back, "link.md")))
        for rel in ("node_modules", "Big Folder/out.txt", "clip.MP4"):
            self.assertFalse(os.path.exists(os.path.join(back, rel)), rel)
        self.assertIn("gone but its copy exists", self.sh("run", ok=False).stderr)  # never started over on top of it

    def test_old_nights_leave_the_copy_only_when_it_can_do_without_them(self):
        self.proven()
        for _ in range(4):
            self.write("Photos/big.jpg", os.urandom(3_000_000))
            self.night()
        self.as_the_script_would()
        self.assertEqual(len(vbr.store_files(self.store)) < len(vbr.store_files(self.copy)), True)  # still held
        full = vbr.store_files(self.copy)
        week = 8 * 86400
        self.drop()  # writes down when they were first seen as dropped
        self.drop()
        self.assertEqual(vbr.store_files(self.copy), full)  # a folder that cannot be asked: not before a week
        self.assertEqual(self.drop(later=week, ask=lambda copy, paths: []), [])
        self.assertEqual(vbr.store_files(self.copy), full)  # iCloud has not uploaded what replaced them
        lacking = max((r for r in vbr.store_files(self.store) if r.startswith("data/")), key=len)
        os.rename(os.path.join(self.copy, lacking), os.path.join(self.tmp, "aside"))
        self.drop(later=week)
        self.assertEqual(len(vbr.store_files(self.copy)), len(full) - 1)  # a copy that lacks a piece loses nothing more
        os.rename(os.path.join(self.tmp, "aside"), os.path.join(self.copy, lacking))
        self.drop(ask=lambda copy, paths: paths)  # iCloud says all of it is up: no waiting
        self.assertEqual(vbr.store_files(self.copy), vbr.store_files(self.store))
        self.assertEqual(len(self.nights_listed()), 2)
        env = dict(self.env, RESTIC_PASSWORD_COMMAND=self.command)
        subprocess.run([vbr.restic_path(), "-r", self.copy, "check", "--read-data", "--no-lock"], check=True,
                       capture_output=True, env=env, timeout=300)
        self.assertEqual(self.read(self.restored(), "Photos/big.jpg"), self.read(self.vault, "Photos/big.jpg"))

    def test_the_nightly_run_removes_what_has_waited_long_enough(self):
        self.proven()
        for _ in range(4):
            self.write("Photos/big.jpg", os.urandom(3_000_000))
            self.night()
        held = self.size(self.copy)
        with open(self.store + ".sent.json.dropped", encoding="utf-8") as f:
            seen = json.load(f)
        with open(self.store + ".sent.json.dropped", "w", encoding="utf-8") as f:
            json.dump({rel: 0 for rel in seen}, f)
        self.night()
        self.assertLess(self.size(self.copy), held)
        self.sh("verify")

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "root reads and removes everything")
    def test_a_refused_removal_keeps_what_depends_on_it(self):
        self.proven()
        for _ in range(3):
            self.write("Photos/big.jpg", os.urandom(3_000_000))
            self.night()
        self.as_the_script_would()
        full = vbr.store_files(self.copy)
        nights = os.path.join(self.copy, "snapshots")
        os.chmod(nights, 0o500)
        self.addCleanup(os.chmod, nights, 0o700)
        self.assertTrue(self.drop(ask=lambda copy, paths: paths))  # says what it could not remove
        self.assertEqual(vbr.store_files(self.copy), full)  # and nothing those nights need is gone

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "root reads and removes everything")
    def test_a_night_with_an_unreadable_folder_does_not_count_and_costs_no_old_night(self):
        self.proven()
        self.write("Notes/more.md", b"x")
        self.night()
        nights = sorted(n["id"] for n in self.nights_listed())
        locked = os.path.join(self.vault, "Photos")
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        for _ in range(3):  # more than keep
            done = self.sh("run", ok=False)
            self.assertNotEqual(done.returncode, 0, done.stdout)
            self.assertIn("could not be read", done.stderr)
        self.assertEqual(sorted(n["id"] for n in self.nights_listed()), nights)
        self.assertNotEqual(self.sh("verify", ok=False).returncode, 0)  # nor does a check skip over it
        os.chmod(locked, 0o700)
        self.night()
        self.assertTrue(os.path.isfile(os.path.join(self.restored(), "Photos/big.jpg")))

    def test_a_night_cut_short_leaves_the_night_before_restorable(self):
        self.proven()
        old = self.read(self.vault, "Photos/big.jpg")
        self.write("Photos/big.jpg", os.urandom(3_000_000))
        sent = []

        def asleep(source, target):
            if len(sent) == 1:
                with open(target, "wb") as f:
                    f.write(b"half")
                raise OSError("the computer went to sleep")
            sent.append(target)
            shutil.copyfile(source, target)

        self.as_the_script_would()
        vbr.restic(self.store, self.command, "backup", "--host", vbr.HOST, self.vault, capture=True)
        with self.assertRaises(OSError):
            vbr.mirror(self.store, self.copy, self.store + ".sent.json", copy_file=asleep)
        self.assertEqual(self.read(self.restored(), "Photos/big.jpg"), old)
        kept = vbr.store_files(self.copy)
        self.drop(later=8 * 86400, ask=lambda copy, paths: paths)
        self.assertEqual(vbr.store_files(self.copy), kept)  # the store is ahead of the copy: nothing is removed
        self.night()
        self.assertEqual(self.read(self.restored(), "Photos/big.jpg"), self.read(self.vault, "Photos/big.jpg"))

    def test_a_store_that_lost_files_never_takes_them_out_of_the_copy(self):
        self.proven()
        self.write("Notes/more.md", b"x")
        self.night()
        self.as_the_script_would()
        full = vbr.store_files(self.copy)

        def stops_and_costs_nothing():
            done = self.sh("run", ok=False)
            self.assertNotEqual(done.returncode, 0, done.stdout)
            self.assertIn("is missing", done.stderr)
            self.drop(later=8 * 86400, ask=lambda copy, paths: paths)
            self.assertEqual(vbr.store_files(self.copy), full)

        piece = next(r for r in full if r.startswith("data/"))
        os.remove(os.path.join(self.store, piece))
        stops_and_costs_nothing()
        pruning = self.store + ".sent.json.pruning"
        with open(pruning, "w", encoding="utf-8") as f:  # a night was cut while restic was removing,
            json.dump(sorted(full), f)
        shutil.rmtree(self.store)  # then the store is gone, and putting it back stops half way
        self.assertIn("is gone but its copy exists", self.sh("run", ok=False).stderr)
        self.assertFalse(os.path.exists(pruning))
        self.put_back("config", piece, *[r for r in full if r.startswith("keys/")])
        stops_and_costs_nothing()
        shutil.rmtree(self.store)
        self.put_back(*full)  # all of it
        self.night()
        self.sh("verify")

    def test_a_night_stopped_while_restic_was_removing_is_settled_by_the_next(self):
        self.proven()
        self.write("Photos/big.jpg", os.urandom(3_000_000))
        self.night()
        self.as_the_script_would()
        with open(self.store + ".sent.json.pruning", "w", encoding="utf-8") as f:
            json.dump(sorted(vbr.store_files(self.store)), f)
        vbr.restic(self.store, self.command, "forget", "--keep-last", "1", "--prune", capture=True)  # then it died
        self.night()
        self.drop(later=8 * 86400, ask=lambda copy, paths: paths)
        self.assertEqual(vbr.store_files(self.copy), vbr.store_files(self.store))
        self.sh("verify")

    def test_a_damaged_piece_is_reported_and_a_lost_one_is_sent_again(self):
        self.proven()
        piece = max(glob.glob(os.path.join(self.copy, "data", "*", "*")), key=os.path.getsize)
        with open(piece, "r+b") as f:
            f.seek(os.path.getsize(piece) // 2)
            f.write(b"\0" * 64)  # same size, wrong inside
        done = self.sh("verify", ok=False)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        os.remove(piece)
        self.night()
        self.sh("verify")

    def test_the_store_may_not_lie_in_a_synced_folder(self):
        self.sh("use", "trial")
        self.env["VAULT_BACKUP_STORE_DIR"] = os.path.join(self.tmp, "Library", "Mobile Documents", "stores")
        out = self.night()
        self.assertIn("did not pass", out)
        self.assertEqual(len(self.archives()), 1)  # the usual backup still happened
        self.assertFalse(os.path.exists(self.copy))


if __name__ == "__main__":
    unittest.main()
