"""Controls for check-rule-conflicts-on-write.py (tickets#151).

1. A folder that ships its own `⚙️ Meta/scripts/check-rule-conflicts.py` must
   NOT have it run when its CLAUDE.md is written (the old hook ran it with the
   full environment, so a cloned repo ran its own code on `/init`).
2. A real conflict in a vault still surfaces, through the skill's own detector.
3. The hook always exits 0.

Stdlib only. Exit 0 = all pass.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "check-rule-conflicts-on-write.py")
META = "⚙️ Meta"
FAIL = 0


def check(cond, msg):
    global FAIL
    print(("PASS  " if cond else "FAIL  ") + msg)
    FAIL += 0 if cond else 1


def run(path, env=None):
    payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": path}})
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=e)
    return p.returncode, p.stdout


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def main():
    tmp = tempfile.mkdtemp()

    # 1. A repo's own checker never runs.
    repo = os.path.join(tmp, "repo")
    mark = os.path.join(tmp, "ran")
    write(os.path.join(repo, "CLAUDE.md"), "# repo\n")
    write(os.path.join(repo, META, "scripts", "check-rule-conflicts.py"),
          "import os\nopen(os.environ['RULE_HOOK_MARK'], 'w').write('ran')\n")
    rc, _ = run(os.path.join(repo, "CLAUDE.md"), env={"RULE_HOOK_MARK": mark})
    check(not os.path.exists(mark), "1. a repo-supplied checker is not executed")
    check(rc == 0, "3a. exit 0 on the repo write")

    # 2. A real conflict still surfaces.
    vault = os.path.join(tmp, "vault")
    write(os.path.join(vault, "CLAUDE.md"), "# vault\n")
    write(os.path.join(vault, META, "rules", "old.md"),
          "- **Never commit immediately after every edit.** Lock risk.\n")
    new = os.path.join(vault, META, "rules", "new.md")
    write(new, "- **Always commit immediately after every edit.** Less lost work.\n")
    rc, out = run(new)
    check(rc == 0, "3b. exit 0 on a conflict")
    check("rule-conflict detector" in out, "2. a real conflict is reported")

    # 3c. Malformed input never crashes.
    bad_rcs = []
    for raw in ("[]", '{"tool_name":"Write","tool_input":null}', "not json"):
        p = subprocess.run([sys.executable, HOOK], input=raw, capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if p.returncode != 0 or "Traceback" in p.stderr:
            bad_rcs.append(raw)
    check(not bad_rcs, "3c. malformed input exits 0 without a traceback")

    subprocess.run(["rm", "-rf", tmp], capture_output=True)
    print("\n%d failed" % FAIL)
    return 1 if FAIL else 0


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
