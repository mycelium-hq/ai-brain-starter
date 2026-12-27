#!/usr/bin/env python3
"""Run the checks around each shell command in one process per step (tickets#1454).

Every Bash call started one Python per check, and starting Python was most of the cost.
Here one Python starts per step and forks once per check, so each check is still its own
process: same input, same files, side by side, and a crash or hang touches only itself.

  run-hooks-together.py switch [--settings F] [--list F] [--dry-run]   move the checks into the list
  run-hooks-together.py restore [--settings F] [--list F]              put them back as they were
  run-hooks-together.py run PreToolUse|PostToolUse [--list F]          what settings.json calls

The list keeps each check's own command line, word for word; that line is the source of truth.
Running `switch` again is safe: it moves any check added since into the list.

Anything this runner cannot do itself stops the command (exit 2), never lets it pass as checked.
Unix only: it forks.
"""
import atexit
import json
import os
import re
import runpy
import selectors
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

EVENTS = ("PreToolUse", "PostToolUse")
NAME = "run-hooks-together.py"
DEFAULT_TIMEOUT = 600  # Claude Code's own default for a command hook
CARRIED = ("command", "timeout", "statusMessage", "_comment")  # what moves with a check; `_comment` is only a note
MARGIN = 30  # the combined entry outlives the longest check, so one hang cannot lose the others' answers
CONFIG = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
SETTINGS = os.path.join(CONFIG, "settings.json")
LIST = os.path.join(CONFIG, "hooks-together.json")

_PY = r"(?P<py>/[\w./-]*python3[\d.]*)"  # a bare `python3` depends on the shell's PATH: not ours to guess
_S = r"(?P<script>[\w~./-]+\.py)"
_J = r"'(?P<fallback>\{[^']*\})'"
_IF = r"if \[ -f (?P=script) \] && \[ -r (?P=script) \]; then "
# The wrapper decides what a failure means, so each known shape is reproduced; anything else runs in a shell.
SHAPES = [
    ("guarded", re.compile(rf"if \[ -f {_S} \] && \[ -r (?P=script) \]; then {_PY} (?P=script); else echo {_J}; fi")),
    ("guarded", re.compile(rf"if \[ -f {_S} \] && \[ -r (?P=script) \]; then {_PY} (?P=script); fi")),
    ("or-true", re.compile(rf"\[ -f {_S} \] && {_PY} (?P=script) \|\| true")),
    ("or-echo", re.compile(rf"{_PY} {_S} (?P<quiet>2>/dev/null )?\|\| echo {_J}")),
    ("plain", re.compile(rf"{_PY} {_S}")),
]


def parse(command):
    """What the shell line does, as a plan this process can carry out; else None."""
    for shape, pattern in SHAPES:
        m = pattern.fullmatch(command.strip())
        if m:
            g = m.groupdict()
            return {"shape": shape, "py": g["py"], "script": os.path.expanduser(g["script"]),
                    "fallback": g.get("fallback"), "quiet": bool(g.get("quiet"))}
    return None


def _starts_as(exe):
    """The program an interpreter path ends up running: /usr/bin/python3 on a Mac is a stub for another one."""
    try:
        return subprocess.run([exe, "-c", "import sys; print(sys.executable)"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _child(plan, fds, held):
    """Inside the fork: become the script, as `python3 script` would."""
    for target, fd in enumerate(fds):
        os.dup2(fd, target)
    for fd in fds:  # the originals too, or a process the check leaves behind keeps its pipes open
        if fd > 2:
            os.close(fd)
    # This check's own parent ends and every earlier check's pipes came along with the fork. Held open, one
    # check never sees the end of another's input until this one exits, and a hang here would take its answer too.
    for fd in held:
        os.close(fd)
    code = 0
    try:
        enc, err = sys.__stdin__.encoding, sys.__stdin__.errors
        sys.stdin = sys.__stdin__ = open(0, "r", encoding=enc, errors=err, closefd=False)
        sys.stdout = sys.__stdout__ = open(1, "w", encoding=enc, errors=sys.__stdout__.errors, closefd=False)
        sys.stderr = sys.__stderr__ = open(2, "w", 1, encoding=enc, errors="backslashreplace", closefd=False)
        script = plan["script"]
        sys.argv = [script]
        sys.path[0] = os.path.dirname(os.path.realpath(script))
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM):
            signal.signal(s, signal.default_int_handler if s == signal.SIGINT else signal.SIG_DFL)
        try:
            runpy.run_path(script, run_name="__main__")
        except SystemExit as stop:
            if stop.code is None:
                code = 0
            elif isinstance(stop.code, int):
                code = stop.code
            else:
                print(stop.code, file=sys.stderr)
                code = 1
        except BaseException:
            traceback.print_exc()
            code = 1
        threading._shutdown()
        atexit._run_exitfuncs()
        sys.stdout.flush()
        sys.stderr.flush()
    except BaseException:
        code = code or 1
    finally:
        os._exit(code & 0xFF)


class Check:
    def __init__(self, entry, payload, started, held=()):
        self.command = entry["command"]
        self.limit = float(entry.get("timeout") or DEFAULT_TIMEOUT)
        self.deadline = started + self.limit
        # Fork only for the Python that `switch` found this line's interpreter to be; anything else keeps its shell.
        self.plan = parse(self.command) if entry.get("python") == sys.executable else None
        self.out, self.err, self.code, self.proc, self.pid = bytearray(), bytearray(), None, None, None
        self.timed_out = False
        self.pending = memoryview(payload)
        if self.plan and not os.access(self.plan["script"], os.R_OK):
            self._missing()
            return
        if self.plan:
            in_r, in_w = os.pipe()
            out_r, out_w = os.pipe()
            err_r, err_w = os.pipe()
            sys.stdout.flush()
            self.pid = os.fork()
            if self.pid == 0:
                _child(self.plan, (in_r, out_w, err_w), (*held, in_w, out_r, err_r))
            for fd in (in_r, out_w, err_w):
                os.close(fd)
            self.stdin, self.stdout, self.stderr = in_w, out_r, err_r
        else:
            self.proc = subprocess.Popen(["/bin/sh", "-c", self.command], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.stdin, self.stdout, self.stderr = (p.fileno() for p in (self.proc.stdin, self.proc.stdout, self.proc.stderr))
        os.set_blocking(self.stdin, False)

    def _missing(self):
        """The script is not there: what each wrapper does about that."""
        self.stdin = self.stdout = self.stderr = None
        shape = self.plan["shape"]
        self.code = 0
        if shape in ("guarded", "or-true"):
            if self.plan["fallback"]:
                self.out += (self.plan["fallback"] + "\n").encode()
        else:  # python3 exits 2 on a file it cannot open
            self.code = 2
            self.err += (f"{sys.executable}: can't open file '{self.plan['script']}': "
                         "[Errno 2] No such file or directory\n").encode()
            self._wrap()

    def _wrap(self):
        """The exit status Claude Code would have seen after the shell wrapper."""
        if not self.plan or self.code == 0:
            return
        if self.plan["shape"] == "or-true":
            self.code = 0
        elif self.plan["shape"] == "or-echo":
            if self.plan["quiet"]:
                self.err.clear()
            self.out += (self.plan["fallback"] + "\n").encode()
            self.code = 0

    def exited(self):
        """True once the check has ended; its exit status is then the one its wrapper would give."""
        if self.proc:
            self.code = self.proc.poll()
            return self.code is not None
        pid, status = os.waitpid(self.pid, os.WNOHANG)
        if not pid:
            return False
        self.code = os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)  # as a shell says it
        if self.plan["quiet"]:
            self.err.clear()
        self._wrap()
        return True

    def kill(self):
        """Out of time: Claude Code cancels such a hook and discards what it said."""
        self.timed_out = True
        try:
            os.kill(self.proc.pid if self.proc else self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if self.proc:
            self.proc.wait()
        else:
            os.waitpid(self.pid, 0)
        self.code = None
        self.out.clear()
        self.err.clear()


def run_all(entries, payload):
    started = time.monotonic()
    checks = []
    for e in entries:
        held = [fd for c in checks for fd in (c.stdin, c.stdout, c.stderr) if fd is not None]
        checks.append(Check(e, payload, started, held))
    sel = selectors.DefaultSelector()
    open_fds = {}
    for c in checks:
        if c.stdin is None:
            continue
        open_fds[c] = {c.stdin, c.stdout, c.stderr}
        sel.register(c.stdin, selectors.EVENT_WRITE, (c, "in"))
        sel.register(c.stdout, selectors.EVENT_READ, (c, "out"))
        sel.register(c.stderr, selectors.EVENT_READ, (c, "err"))

    def shut(c, fd):
        sel.unregister(fd)
        open_fds[c].discard(fd)
        if c.proc:
            next(p for p in (c.proc.stdin, c.proc.stdout, c.proc.stderr) if not p.closed and p.fileno() == fd).close()
        else:
            os.close(fd)

    while open_fds:
        ready = sel.select(timeout=0.05) if any(open_fds.values()) else (time.sleep(0.01) or [])
        for key, _ in ready:
            c, what = key.data
            if key.fd not in open_fds.get(c, ()):
                continue
            if what == "in":
                try:
                    c.pending = c.pending[os.write(key.fd, c.pending[:65536]):]
                except (BrokenPipeError, ConnectionError):
                    c.pending = c.pending[:0]
                if not c.pending:
                    shut(c, key.fd)
            else:
                data = os.read(key.fd, 65536)
                if data:
                    (c.out if what == "out" else c.err).extend(data)
                else:
                    shut(c, key.fd)
        now = time.monotonic()
        for c in list(open_fds):
            over = now > c.deadline
            if not over and (open_fds[c] - {c.stdin} or not c.exited()):
                continue
            for fd in list(open_fds[c]):
                shut(c, fd)
            del open_fds[c]
            if over:
                c.kill()
    return checks


def combine(event, checks):
    """One answer that means what the separate answers meant: (exit status, stdout, stderr)."""
    rank = {"deny": 4, "defer": 3, "ask": 2, "allow": 1}
    said = {k: [] for k in rank}
    context, messages, blocking, stops, post_blocks = [], [], [], [], []
    updated = {}
    for c in checks:
        script = os.path.basename((c.plan or {}).get("script") or c.command.split()[0])
        if c.timed_out:
            messages.append(f"{script} did not finish in {c.limit:.0f} s and was stopped")
            continue
        out, err = c.out.decode("utf-8", "replace"), c.err.decode("utf-8", "replace").strip()
        try:
            data = json.loads(out.strip()) if out.strip().startswith("{") else {}
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        specific = data.get("hookSpecificOutput")
        specific = specific if isinstance(specific, dict) else {}
        for holder in (data, specific):  # texts that are not text would break the joining
            for k in ("reason", "stopReason", "systemMessage", "additionalContext", "permissionDecisionReason", "permissionDecision", "decision"):
                if holder.get(k) is None:
                    holder.pop(k, None)
                elif not isinstance(holder[k], str):
                    holder[k] = json.dumps(holder[k], ensure_ascii=False)
        if c.code == 2:
            blocking.append(err or specific.get("permissionDecisionReason") or data.get("reason") or f"{script} blocked this")
        elif c.code != 0 and not data:
            messages.append(f"{script} failed (exit {c.code}): {err.splitlines()[-1] if err else 'no message'}")
        decision = specific.get("permissionDecision")
        reason = specific.get("permissionDecisionReason") or data.get("reason") or ""
        if event == "PreToolUse":
            decision = decision or {"block": "deny", "approve": "allow"}.get(data.get("decision"))
            if decision in rank:
                said[decision].append(reason)
        elif data.get("decision") == "block":
            post_blocks.append(data.get("reason") or "")
        for k in ("updatedInput", "updatedToolOutput"):
            if k in specific:
                updated[k] = specific[k]
        for text in (specific.get("additionalContext"), data.get("additionalContext")):
            if text:
                context.append(text)
        if data.get("systemMessage"):
            messages.append(data["systemMessage"])
        if data.get("continue") is False:
            stops.append(data.get("stopReason") or "")

    answer, specific = {}, dict(updated)
    decision = max((d for d in rank if said[d]), key=rank.get, default=None)
    if blocking:  # an exit 2 blocks anyway; a reason in JSON would hide the one on stderr, so say both in both
        blocking += said["deny"] + post_blocks
        decision = "deny" if said["deny"] else None
        post_blocks = blocking if post_blocks else []
    if decision:
        specific["permissionDecision"] = decision
        specific["permissionDecisionReason"] = "\n\n".join(r for r in (blocking or said[decision]) if r)
    if context:
        specific["additionalContext"] = "\n\n".join(context)
    if specific:
        answer["hookSpecificOutput"] = dict(hookEventName=event, **specific)
    if post_blocks:
        answer.update(decision="block", reason="\n\n".join(r for r in post_blocks if r))
    if messages:
        answer["systemMessage"] = "\n".join(messages)
    if stops:
        answer.update({"continue": False, "stopReason": "\n".join(r for r in stops if r)})
    out = json.dumps(answer) + "\n" if answer else ""
    return (2, out, "\n\n".join(blocking) + "\n") if blocking else (0, out, "")


def run(event, list_path):
    payload = sys.stdin.buffer.read()
    with open(list_path, encoding="utf-8") as f:
        entries = json.load(f)[event]
    code, out, err = combine(event, run_all(entries, payload))
    sys.stdout.write(out)
    sys.stderr.write(err)
    return code


# ---- switching settings.json -------------------------------------------------

def _is_runner(hook):
    return NAME in hook.get("command", "")


def _names_bash(matcher):
    """A matcher that lists tools, Bash among them. One for all tools, or a pattern, is left alone."""
    return bool(matcher) and re.fullmatch(r"[\w|]+", matcher) is not None and "Bash" in matcher.split("|")


def _key(command):
    """The same script wrapped the same way is the same check, and the newer line wins. The wrapper is part of it:
    a line that blocks and its twin that lets a failure through are two checks."""
    plan = parse(command)
    return (plan["shape"], plan["script"], plan["quiet"]) if plan else (command,)


def installed_runner(list_path):
    """The copy the settings call: beside the list, so moving or updating the kit's folder cannot pull it away."""
    return os.path.join(os.path.dirname(list_path), "hooks-together", NAME)


def install_runner(list_path, source=None):
    target = installed_runner(list_path)
    source = source or os.path.abspath(__file__)
    if os.path.realpath(source) != os.path.realpath(target):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source, f"{target}.new")
        os.replace(f"{target}.new", target)


def _entry_command(event, list_path, commands):
    home = os.path.expanduser("~") + os.sep
    me = installed_runner(list_path)
    me = "~/" + me[len(home):] if me.startswith(home) and " " not in me else f"'{me}'"
    where = "" if os.path.realpath(list_path) == os.path.realpath(LIST) else f" --list '{list_path}'"
    py = next((p["py"] for p in map(parse, commands) if p), None) or sys.executable  # the checks' own Python
    undo = "To undo: restore the newest settings.json.before-hooks-together copy."
    return (f"{py} {me} run {event}{where}; s=$?; [ $s -eq 0 ] || [ $s -eq 2 ] || "
            f"{{ echo 'The checks could not run, so this was stopped. {undo}' >&2; s=2; }}; exit $s")


def switched(settings, listed, list_path, starts_as=_starts_as):
    """(new settings, new list): every Bash check moved into the list, one entry calls them."""
    settings, listed = json.loads(json.dumps(settings)), json.loads(json.dumps(listed))
    for event in EVENTS:
        groups = settings.get("hooks", {}).get(event, [])
        entries = {_key(e["command"]): e for e in listed.get(event, [])}
        kept = []
        for group in groups:
            matcher = group.get("matcher")
            hooks = [h for h in group.get("hooks", []) if not _is_runner(h)]
            if not _names_bash(matcher):
                if hooks:
                    kept.append(dict(group, hooks=hooks))
                continue
            # `if`, `async` and non-command hooks mean something this runner does not do: leave them.
            movable = [h for h in hooks if h.get("type", "command") == "command" and not set(h) - {"type", *CARRIED}]
            for h in movable:
                entries[_key(h["command"])] = dict({k: h[k] for k in CARRIED if k in h},
                                                  matcher=matcher)  # so `restore` can rebuild the same groups
            stay = [h for h in hooks if h not in movable]
            if stay:
                kept.append(dict(group, hooks=stay))
            others = [t for t in matcher.split("|") if t not in ("Bash", "")]
            if movable and others:  # the same checks still cover their other tools
                kept.append(dict(group, matcher="|".join(others), hooks=movable))
        # A second switch after an installer run must not leave the other tools with two of one check.
        seen = set()
        for i, group in enumerate(kept):
            fresh = []
            for h in group["hooks"]:
                if (group.get("matcher"), h.get("command")) not in seen:
                    seen.add((group.get("matcher"), h.get("command")))
                    fresh.append(h)
            kept[i] = dict(group, hooks=fresh)
        kept = [g for g in kept if g["hooks"]]
        if not entries:
            continue
        found = {}
        for e in entries.values():
            plan = parse(e["command"])
            if plan:
                found.setdefault(plan["py"], starts_as(plan["py"]))
                e["python"] = found[plan["py"]]
        listed[event] = list(entries.values())
        limit = max(int(e.get("timeout") or DEFAULT_TIMEOUT) for e in listed[event]) + MARGIN
        kept.insert(0, {"matcher": "Bash", "hooks": [{"type": "command", "command": _entry_command(event, list_path, [e["command"] for e in listed[event]]),
                                                     "timeout": limit, "statusMessage": "Running checks"}]})
        settings["hooks"][event] = kept
    return settings, listed


def restored(settings, listed):
    """The settings as they were before `switch`: each check back under the tools it covered."""
    settings = json.loads(json.dumps(settings))
    for event in EVENTS:
        groups = settings.get("hooks", {}).get(event, [])
        kept = [dict(g, hooks=[h for h in g.get("hooks", []) if not _is_runner(h)]) for g in groups]
        if not listed.get(event) and any(_is_runner(h) for g in groups for h in g.get("hooks", [])):
            raise ValueError(f"the settings are switched but the list of {event} checks is missing or empty. Nothing was "
                             "changed: restore the newest settings.json.before-hooks-together copy by hand.")
        for entry in listed.get(event, []):
            matcher = entry.get("matcher") or "Bash"
            others = "|".join(t for t in matcher.split("|") if t != "Bash")
            for group in kept:
                if others and group.get("matcher") == others:
                    group["hooks"] = [h for h in group["hooks"] if h.get("command") != entry["command"]]
            group = next((g for g in kept if g.get("matcher") == matcher), None)
            if group is None:
                group = {"matcher": matcher, "hooks": []}
                kept.append(group)
            if all(h.get("command") != entry["command"] for h in group["hooks"]):
                group["hooks"].append(dict({k: v for k, v in entry.items() if k not in ("python", "matcher")}, type="command"))
        kept = [g for g in kept if g["hooks"]]
        if kept or groups:
            settings["hooks"][event] = kept
    return settings


def is_switched(settings):
    return any(_is_runner(h) for e in EVENTS for g in (settings.get("hooks") or {}).get(e, []) for h in g.get("hooks", []))


def read_list(path):
    return _read(path, {})


def write_json(path, data):
    _write(path, data)


def _read(path, default=None):
    if default is not None and not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _write(path, data):
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if os.path.exists(path):
        shutil.copymode(path, tmp)
    os.replace(tmp, os.path.realpath(path) if os.path.exists(path) else path)


def main(argv):
    action = argv[0] if argv else ""
    args = argv[1:]
    dry = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    paths = {"--settings": SETTINGS, "--list": LIST}
    for flag in paths:
        if flag in args:
            i = args.index(flag)
            paths[flag] = os.path.abspath(args[i + 1])
            del args[i:i + 2]
    if action == "run" and args and args[0] in EVENTS:
        return run(args[0], paths["--list"])
    if action not in ("switch", "restore") or not hasattr(os, "fork"):
        print(__doc__, file=sys.stderr)
        return 1
    settings = _read(paths["--settings"])
    was_switched = is_switched(settings)
    # A list left over from before a `restore` is history: only a switched install's list counts.
    listed = _read(paths["--list"], {}) if was_switched else {}
    try:
        view = restored(settings, listed) if was_switched else settings  # refuses a switched install with no list
    except ValueError as problem:
        print(f"{action}: {problem}", file=sys.stderr)
        return 1
    new, listed = switched(view, {}, paths["--list"]) if action == "switch" else (view, listed)
    if dry:
        print(json.dumps({"hooks": {e: new.get("hooks", {}).get(e, []) for e in EVENTS}, "list": listed}, indent=2))
        return 0
    # "before" copies always hold settings that were not switched, so restoring the newest one undoes it.
    label = "hooks-together-update" if was_switched else "before-hooks-together"
    shutil.copy2(paths["--settings"], f"{paths['--settings']}.{label}-{time.strftime('%Y%m%d-%H%M%S')}")
    if action == "switch":  # first: the new entry must never point at a missing list or runner
        _write(paths["--list"], listed)
        install_runner(paths["--list"])
    _write(paths["--settings"], new)  # the list stays after `restore`: a session still on the old line needs it
    print(f"{action}: done. " + ", ".join(f"{e}: {len(listed.get(e, []))} checks" for e in EVENTS))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
