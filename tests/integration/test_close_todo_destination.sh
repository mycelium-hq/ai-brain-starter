#!/usr/bin/env bash
# A goodbye files new to-dos in the person's own list, wherever /meeting-todos and the
# to-do template put it, and not in their priorities note (tickets#9284).
# Runs the real resolve_todo_files() on made-up vaults. Writes only its tmpdir.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
python3 - "${HOOK_UNDER_TEST:-$HERE/../../hooks/detect-closing-signal.py}" "$TMP" <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("close", sys.argv[1])
close = importlib.util.module_from_spec(spec); spec.loader.exec_module(close)
fails = 0
def check(name, files, want, config=None):
    global fails
    vault = Path(sys.argv[2]) / name.replace(" ", "-"); meta = vault / "⚙️ Meta"; meta.mkdir(parents=True)
    for f in files:
        (vault / f).parent.mkdir(parents=True, exist_ok=True); (vault / f).write_text("x", encoding="utf-8")
    if config:
        (meta / "rise-config.md").write_text(f"todo_files:\n  - {config}\n", encoding="utf-8")
    got = [p.relative_to(vault).as_posix() for p in close.resolve_todo_files(vault, meta)]
    ok = got == want; fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got}, want {want}"))
P = "⚙️ Meta/Current Priorities.md"
check("English home", ["🏠 Home/✅ Get to-do.md", P], ["🏠 Home/✅ Get to-do.md"])
check("Spanish home", ["🏠 Casa/✅ Get to-do.md", P], ["🏠 Casa/✅ Get to-do.md"])
check("to-do folder", ["✅ To-dos/Get to-do.md", P], ["✅ To-dos/Get to-do.md"])
check("vault root", ["To do.md", P], ["To do.md"])
check("two lists, filed once", ["🏠 Home/✅ Get to-do.md", "✅ To-dos/Get to-do.md"], ["🏠 Home/✅ Get to-do.md"])
check("a plain TODO in Home", ["Home/TODO.md", P], ["Home/TODO.md"])
check("a team list stays next to theirs", ["🏠 Home/✅ Get to-do.md", "Team to-do.md"], ["🏠 Home/✅ Get to-do.md", "Team to-do.md"])
check("no list at all", [P], [P])
check("another folder's list is not theirs", ["🚀 Client/Get to-do.md", P], [P])
check("their own setting wins", ["🏠 Home/✅ Get to-do.md", "Tasks/Hoy.md"], ["Tasks/Hoy.md"], "Tasks/Hoy.md")
sys.exit(bool(fails))
PY
rc=$?
[ "$rc" -eq 0 ] && echo "PASS: test_close_todo_destination" || echo "FAIL: test_close_todo_destination"
exit "$rc"
