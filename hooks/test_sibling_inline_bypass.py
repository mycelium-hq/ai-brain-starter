"""Inline-bypass controls for check-cd-outside-worktree.py and
block-skip-prefix-in-vault-write.py (tickets#152).

A bypass token counts only on the command it prefixes. The same token in a
heredoc body, a comment, bare text, or on an unrelated command is data.

Stdlib only. Exit 0 = all pass.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAIL = 0


def check(cond, msg):
    global FAIL
    print(("PASS  " if cond else "FAIL  ") + msg)
    FAIL += 0 if cond else 1


def rc(hook, command, cwd, drop):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command},
                          "cwd": cwd})
    env = dict(os.environ)
    env.pop(drop, None)
    p = subprocess.run([sys.executable, os.path.join(HERE, hook)], input=payload,
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    return p.returncode


def main():
    tmp = tempfile.mkdtemp()

    # --- cd guard: a session rooted in a worktree must not cd into the main tree
    main_root = os.path.join(tmp, "main")
    wt = os.path.join(main_root, ".claude", "worktrees", "x")
    os.makedirs(wt)
    v = "WORKTREE_CD_BYPASS"
    cd = lambda c: rc("check-cd-outside-worktree.py", c, wt, v)  # noqa: E731
    check(cd(f"cd {main_root}") == 2, "cd: plain cd into main blocks")
    check(cd(f"{v}=1 cd {main_root}") == 0, "cd: real prefix bypasses")
    check(cd(f"ls && {v}=1 cd {main_root}") == 0, "cd: real prefix on a later segment bypasses")
    fakes = [f"{v}=1 true; cd {main_root}",
             f"cd {main_root} # ; {v}=1 true",
             f"cat <<EOF\n{v}=1 cd {main_root}\nEOF\ncd {main_root}",
             f"cd {main_root}\n{v}=1"]
    check(all(cd(c) == 2 for c in fakes), "cd: token on another command or in data does not bypass")

    # --- skip-prefix guard: a `__SKIP` line written into a journal path
    v = "SKIP_PREFIX_BYPASS"
    j = "'Journals/May 2026/x.md'"
    sp = lambda c: rc("block-skip-prefix-in-vault-write.py", c, tmp, v)  # noqa: E731
    write = f"cat > {j} <<EOF\n__SKIP\nEOF"
    check(sp(write) == 2, "skip: a __SKIP journal write blocks")
    check(sp(f"{v}=1 {write}") == 0, "skip: real prefix on the write bypasses")
    check(sp(f"{v}=1 cat > {j} <<'EOF'\n__SKIP\nEOF") == 0, "skip: quoted heredoc delimiter still bypasses")
    check(sp(f"{v}=1 printf '__SKIP\\n' >> {j}") == 0, "skip: real prefix on a printf append bypasses")
    fakes = [f"{v}=1 true; {write}",
             f"{v}=1 echo a > /dev/null; {write}",
             f"{v}=1 echo a > /dev/null & {write}",
             f"{v}=1 echo a > /dev/null\n{write}",
             f"cat <<EOF\n{v}=1 x\nEOF\n{write}",
             f"{v}=1 cat 'Journals/May 2026/a.md' > /dev/null; {write}",
             f"{v}=1 echo 'Journals/May 2026/a.md' > /dev/null && {write}",
             f"{v}=1 cat > 'Journals/May 2026/a.md' <<EOF\nok\nEOF\n{write}",
             f"{v}=1 cat >> 'Journals/May 2026/a.md' <<<EOF\n{write}\nEOF",
             f"{v}=1 echo '<<EOF' > 'Journals/May 2026/a.md'\n{write}\nEOF",
             f"{v}=1 echo \"<<EOF\" 'Journals/May 2026/a.md' > /dev/null\n{write}\nEOF",
             f"{v}=1 cat 'Journals/May 2026/a.md' > /dev/null # <<EOF\n{write}\nEOF",
             f"{v}=1 cat 'Journals/May 2026/a.md' > /dev/null #<<EOF\n{write}\nEOF",
             f"{v}=1 echo $(printf '__SKIP x' > {j}) 'Journals/May 2026/a.md' > /dev/null",
             f"{v}=1 echo `printf '__SKIP x' > {j}` 'Journals/May 2026/a.md' > /dev/null",
             f"{v}=1 cat 'Journals/May 2026/a.md' > /dev/null < <(printf '__SKIP x' > {j})",
             f"{v}=1 echo ${{u:-<<EOF}} > 'Journals/May 2026/a.md'\n{write}\nEOF"]
    check(all(sp(c) == 2 for c in fakes), "skip: token on another command or in data does not bypass")

    subprocess.run(["rm", "-rf", tmp], capture_output=True)
    print("\n%d failed" % FAIL)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
