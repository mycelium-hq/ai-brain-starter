"""skills_lock.py: tampering fails, upstream drift is listed (and only on the adopted path).

Run: python3 scripts/test_skills_lock.py"""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent / "skills_lock.py"


def run(args, env=None):
    e = {**os.environ, **(env or {})}
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", env=e)


def make_repo(tmp_path):
    skill = tmp_path / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("original body\n", encoding="utf-8")
    lock = tmp_path / "skills-lock.json"
    lock.write_text(json.dumps({"version": 1, "skills": {"demo": {
        "computedHash": "x",
        "upstreams": [{"source": "o/r", "sourceType": "github", "sourcePath": "skills/demo",
                       "commit": "a" * 40, "license": "MIT", "relation": "adapted"}]}}}), encoding="utf-8")
    base = ["--lock", str(lock), "--skills-dir", str(tmp_path / "skills")]
    assert run([*base, "--update"]).returncode == 0
    return skill, base


def test_clean_copy_passes_and_hand_edit_fails(tmp_path):
    skill, base = make_repo(tmp_path)
    assert run(base).returncode == 0
    (skill / "SKILL.md").write_text("original body, hand-edited\n", encoding="utf-8")
    r = run(base)
    assert r.returncode == 1 and "demo: content changed" in r.stdout
    # an added file is a change too
    (skill / "SKILL.md").write_text("original body\n", encoding="utf-8")
    (skill / "extra.md").write_text("new\n", encoding="utf-8")
    assert run(base).returncode == 1


def test_missing_folder_fails(tmp_path):
    skill, base = make_repo(tmp_path)
    (skill / "SKILL.md").unlink()
    skill.rmdir()
    r = run(base)
    assert r.returncode == 1 and "missing" in r.stdout


FAKE_GH = '''#!/usr/bin/env python3
import json, sys
q = sys.argv[2]
if "/commits/" in q:   # the recorded commit
    print(json.dumps({"sha": "a" * 40, "commit": {"committer": {"date": "2026-01-01T00:00:00Z"}}}))
else:                  # commits since, filtered by path like the real API
    touching = {"skills/demo": [("b" * 40, "fix: demo stdin hang")], "": [("b" * 40, "fix: demo stdin hang"), ("c" * 40, "docs: unrelated")]}
    path = q.split("path=")[1] if "path=" in q else ""
    rows = [{"sha": "a" * 40, "commit": {"message": "adopted"}}]
    rows += [{"sha": s, "commit": {"message": m}} for s, m in touching[path]]
    print(json.dumps(rows))
'''


def test_upstream_lists_commits_on_adopted_path_only(tmp_path):
    skill, base = make_repo(tmp_path)
    gh = tmp_path / "fake-gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    r = run([*base, "--upstream"], {"SKILLS_LOCK_GH": str(gh)})
    assert r.returncode == 0  # drift is information, never a failure
    assert "drift" in r.stdout and "1 upstream commit(s) touching that path" in r.stdout
    assert "bbbbbbb fix: demo stdin hang" in r.stdout
    assert "docs: unrelated" not in r.stdout  # unrelated commit in the same repo is not surfaced


def test_upstream_unreachable_says_skipped_not_current(tmp_path):
    skill, base = make_repo(tmp_path)
    gh = tmp_path / "broken-gh"
    gh.write_text("#!/bin/sh\necho 'no network' >&2\nexit 1\n", encoding="utf-8")
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    r = run([*base, "--upstream"], {"SKILLS_LOCK_GH": str(gh)})
    assert r.returncode == 0 and "skipped" in r.stdout and "current" not in r.stdout



if __name__ == "__main__":  # the lint job runs suites with plain python3, no pytest
    import tempfile

    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            with tempfile.TemporaryDirectory() as d:
                try:
                    fn(Path(d))
                    print(f"  ok   {name}")
                except AssertionError as exc:
                    failed += 1
                    print(f"  FAIL {name}: {exc}")
    sys.exit(1 if failed else 0)
