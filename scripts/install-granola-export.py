#!/usr/bin/env python3
"""Preview, install/update, or explicitly adopt a maintained Granola launchd job.

Opt-in only: no bootstrap/auto-update hook calls this installer. It reads and
preserves the selected job's configuration, which may contain an inline key.
It does not open a separate provider key file or call Granola directly, run an
export itself, enable a disabled job, or edit a custom script. Preserved scheduler
settings can start an existing job when registered.
"""
# exit-contract: NOT-A-CHECKER -- opt-in scheduler installer, no provider call
from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

OWNER = "AI_BRAIN_STARTER_GRANOLA_OWNER"
ENTRYPOINT = "AI_BRAIN_STARTER_GRANOLA_ENTRYPOINT"
VERSION = "1"
LABEL = "com.granola-export"


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, encoding="utf-8", timeout=30)


def checked(*args: str) -> str:
    result = launchctl(*args)
    if result.returncode:
        raise ValueError(f"launchctl {args[0]} failed; no successful registration is claimed")
    return result.stdout


def registered(service: str) -> tuple[str, list[str]] | None:
    result = launchctl("print", service)
    if result.returncode:
        if "Could not find service" in result.stderr:
            return None
        raise ValueError("could not read the registered job; no changes are safe")
    match = re.search(r"(?m)^\s*arguments = \{\s*\n(.*?)^\s*\}", result.stdout, re.S)
    if not match:
        raise ValueError("could not read registered arguments")
    program = re.search(r"(?m)^\s*program = (.+)$", result.stdout)
    if not program:
        raise ValueError("could not read the registered executable")
    executable = program.group(1).strip()
    if executable.startswith('"'):
        executable = json.loads(executable)
    values = []
    for line in match.group(1).splitlines():
        value = line.strip()
        if value:
            values.append(json.loads(value) if value.startswith('"') else value)
    return executable, values


def disabled(domain: str, label: str) -> bool:
    text = checked("print-disabled", domain)
    block = re.fullmatch(r"\s*disabled services\s*=\s*\{(.*?)\}\s*", text, re.S)
    if not block:
        raise ValueError("could not read scheduler opt-outs")
    values = {}
    for line in block.group(1).splitlines():
        if not line.strip():
            continue
        row = re.fullmatch(r'\s*("(?:[^"\\]|\\.)*")\s*=>\s*(true|false|enabled|disabled)\s*,?\s*', line)
        if not row:
            raise ValueError("scheduler opt-out observation is unknown; no changes are safe")
        name = json.loads(row.group(1))
        if name in values:
            raise ValueError("scheduler opt-out observation repeats a label; no changes are safe")
        # macOS 13+ prints enabled/disabled; older releases print false/true.
        values[name] = row.group(2) in ("true", "disabled")
    return values.get(label, False)


def old_options(argv: list[str]) -> argparse.Namespace:
    if len(argv) < 2 or not all(isinstance(value, str) for value in argv):
        raise ValueError("the selected job does not have Python script arguments")
    parser = argparse.ArgumentParser(add_help=False)
    for name in ["vault-root", "meeting-dir", "key-file", "since"]:
        parser.add_argument("--" + name)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--health", action="store_true")
    options, unknown = parser.parse_known_args(argv[2:])
    if unknown:
        raise ValueError("custom job arguments need a manual migration; the job was preserved")
    return options


def write_plist(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".granola-install-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def configure(args: argparse.Namespace) -> None:
    if platform.system() != "Darwin":
        raise ValueError("this opt-in scheduler installer requires macOS/launchd; manual exports remain available")
    skill = args.skill_dir.expanduser().resolve()
    script = skill / "scripts" / "granola_sync.py"
    if not all((skill / "scripts" / name).is_file() for name in
               ["granola_sync.py", "granola_core.py", "ai-brain-auto-update.py"]):
        raise ValueError("choose the maintained AI Brain Starter checkout, not a detached exporter copy")
    target = args.plist.expanduser().absolute()
    if target.is_symlink():
        raise ValueError("a symlinked job file was preserved; select its owned regular file explicitly")
    before = target.read_bytes() if target.exists() else None
    previous = plistlib.loads(before) if before is not None else None
    if previous is not None and not isinstance(previous, dict):
        raise ValueError("the selected plist is not a job")
    if args.adopt and previous is None:
        raise ValueError("--adopt requires an existing job file")
    data = copy.deepcopy(previous) if previous is not None else {
        "Label": LABEL, "StartInterval": 7200, "RunAtLoad": False,
        "ProcessType": "Background", "LowPriorityIO": True,
    }
    env = data.setdefault("EnvironmentVariables", {})
    if not isinstance(env, dict):
        raise ValueError("invalid job environment; the selected job was preserved")
    old_argv = data.get("ProgramArguments", [])
    owned = env.get(OWNER) == VERSION and len(old_argv) >= 2 and env.get(ENTRYPOINT) == old_argv[1]
    if previous is not None and not owned and not args.adopt:
        raise ValueError("this job is not framework-owned; preview explicit --adopt before replacing its command")
    options = old_options(old_argv) if previous is not None else argparse.Namespace(
        vault_root=None, meeting_dir=None, key_file=None, since=None, dry_run=False, health=False)
    if args.vault_root is not None:
        vault = args.vault_root.expanduser().resolve()
    else:
        inherited = options.vault_root or env.get("VAULT_ROOT")
        if not isinstance(inherited, str) or not inherited:
            raise ValueError("an existing --vault-root directory is required")
        vault = Path(inherited)
        if not vault.is_absolute():
            working = data.get("WorkingDirectory")
            if not isinstance(working, str) or not Path(working).is_absolute():
                raise ValueError("inherited relative vault has no runtime directory; choose --vault-root explicitly")
            vault = Path(working) / vault
        # The exporter treats inherited paths literally; do not expand them against this installer's HOME.
        vault = vault.resolve()
    if not vault.is_dir():
        raise ValueError("an existing --vault-root directory is required")
    interpreter = str(args.python) if args.python else old_argv[0] if previous is not None else sys.executable
    if previous is not None and data.get("Program", old_argv[0]) != old_argv[0] and not args.python:
        raise ValueError("the custom Program differs from its arguments; choose --python explicitly to adopt it")
    if not Path(interpreter).is_absolute() or not os.access(interpreter, os.X_OK):
        raise ValueError("choose an absolute executable Python path with --python")
    argv = [interpreter, str(script), "--vault-root", str(vault)]
    for name in ["meeting_dir", "key_file"]:
        value = getattr(args, name) or getattr(options, name)
        if name == "key_file" and args.key_file is not None:
            value = args.key_file.expanduser().resolve()
        if value:
            argv.extend(["--" + name.replace("_", "-"), str(value)])
    if options.since:
        argv.extend(["--since", options.since])
    for name in ["dry_run", "health"]:
        if getattr(options, name):
            argv.append("--" + name.replace("_", "-"))
    if any(any(ord(char) < 32 for char in value) for value in argv):
        raise ValueError("control characters in arguments cannot be verified through launchctl")
    data["ProgramArguments"] = argv
    data["Program"] = interpreter
    env.update({OWNER: VERSION, ENTRYPOINT: str(script)})
    if args.interval is not None:
        if args.interval <= 0:
            raise ValueError("--interval must be a positive number of seconds")
        data.pop("StartCalendarInterval", None)
        data["StartInterval"] = args.interval
    data.setdefault("StandardOutPath", str(vault / ".granola_export.log"))
    data.setdefault("StandardErrorPath", data["StandardOutPath"])
    label = data.get("Label")
    if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", label):
        raise ValueError("invalid job label")
    if data.get("Disabled"):
        raise ValueError("the selected job is disabled; its opt-out was preserved")
    if not args.apply:
        print("Preview only; no files or scheduler state changed.")
        print("ProgramArguments: " + json.dumps(argv))
        print("Apply with --apply; use --adopt only for a job you intend to move to maintained code.")
        return
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{label}"
    if disabled(domain, label):
        raise ValueError("launchd disables this job; its opt-out was preserved")
    running = registered(service)
    old_command = (previous.get("Program", old_argv[0]), old_argv) if previous is not None else None
    if running is not None and running != old_command:
        raise ValueError("a different registered command uses this label; no job was replaced")
    if before is not None:
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = target.with_name(target.name + ".backup-" + stamp)
        write_plist(backup, before)
    write_plist(target, plistlib.dumps(data))
    try:
        if running is not None:
            checked("bootout", service)
        checked("bootstrap", domain, str(target))
        if registered(service) != (interpreter, argv):
            raise ValueError("registered executable/arguments did not match; no successful install is claimed")
    except (ValueError, OSError, subprocess.SubprocessError) as failed:
        # Keep the previous job file recoverable. Never boot out an unexpected registration.
        if before is not None:
            write_plist(target, before)
        else:
            target.unlink(missing_ok=True)
        try:
            current = registered(service)
            if current == (interpreter, argv):
                checked("bootout", service)
                current = None
            if running is not None and current is None:
                checked("bootstrap", domain, str(target))
                if registered(service) != running:
                    raise ValueError("the prior registered command could not be verified")
        except (ValueError, OSError, subprocess.SubprocessError) as recovery:
            raise ValueError(f"{failed}; registration recovery also failed: {recovery}") from failed
        raise
    print("Registered and verified maintained Granola ProgramArguments: " + json.dumps(argv))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write and register the previewed job")
    parser.add_argument("--adopt", action="store_true", help="explicitly move the selected existing job to maintained code")
    parser.add_argument("--skill-dir", type=Path, default=Path.home() / ".claude/skills/ai-brain-starter")
    parser.add_argument("--plist", type=Path, default=Path.home() / "Library/LaunchAgents/com.granola-export.plist")
    parser.add_argument("--vault-root", type=Path)
    parser.add_argument("--meeting-dir")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--interval", type=int, help="explicitly replace the current schedule with this interval")
    parser.add_argument("--python", type=Path, help="explicit Python executable choice; otherwise preserve the existing one")
    args = parser.parse_args(argv)
    try:
        configure(args)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print("Granola schedule unchanged or unverified: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
