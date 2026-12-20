#!/usr/bin/env python3
"""connector-helpers.py - connectors that run a program on your computer start only when a task needs them.

WHY. A connector that runs a program here (WhatsApp, iMessage, Slack, ...) is started by EVERY Claude Code
conversation, used or not. Measured on one Mac over 14 days: 88% of conversations used no connector at all, and
twelve open conversations were running 75 connector programs (about 660 MB). Claude Code can give a helper (a
sub-agent) its own connector: the program starts when the helper starts and stops when the helper finishes, and the
main conversation carries neither the program nor its tools. This script moves each such connector into a helper file
under ~/.claude/agents/ and takes it out of the list every conversation starts (tickets#938).

WHAT MOVES. Only the connectors this has been checked with (WhatsApp, iMessage, Slack), each with a description that
tells Claude when to hand it a task. Any other connector that runs a program stays until you name it with
`apply --only NAME`: a connector you want in every conversation (a notes bridge, a browser) should not become a helper.

WHAT STAYS. Cloud connectors (Granola, Gmail, Google, anything with a web address) run nothing on this computer and
cost little, so they stay exactly where they are. So does any connector whose settings hold a key: a helper file is a
plain file that gets shared and committed. Claude Code does NOT expand ${VARIABLE} inside a helper's connector
settings (measured on 2.1.337 and 2.1.353: the program receives the literal text), but a program started by a helper
does inherit the environment Claude Code runs in. So a setting that is only `NAME: "${NAME}"` is left out of the helper
file (the program gets NAME from the environment, exactly as before), and a connector with any other ${...} reference
stays.

SAFETY. Reads ~/.claude.json, never writes it: every change goes through Claude Code's own command
(`claude mcp remove` / `claude mcp add-json`). Before a connector moves, its entry is saved in
~/.claude/connector-helpers-backup/ (readable only by you); `restore` puts it back exactly. An entry you added, a helper
file you wrote and a connector that does not qualify are never touched. Nothing is moved without `apply`.

KNOWN LIMITS (Claude Code, measured): helpers do not start their connector when Claude Code runs in strict MCP mode
(some apps and scripts start it that way), for helpers that come from a plugin, or when the connector is denied by
managed settings. Connectors in a project's own .mcp.json stay as they are.

Usage:
  connector-helpers.py plan [--json]            what would move and what stays, in plain words (changes nothing)
  connector-helpers.py apply [--only a,b] [--dry-run]
  connector-helpers.py restore NAME | --all     put a moved connector back exactly as it was
  connector-helpers.py offer                    the one-time offer (prints nothing when there is nothing to move
                                                or it was already offered)
  --lang en|es                                  language of the messages (default: from LANG)

Exit codes: 0 done / nothing to do, 1 a step failed or was refused, 2 usage or Claude Code's command is missing.
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import shutil
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")  # Python 3.7+
    except (AttributeError, ValueError):
        pass

MARK = "ai-brain-starter:connector-helper"
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
# Names Claude Code already uses for its own helpers: a file with one of them would shadow or be shadowed.
RESERVED = {"claude", "explore", "plan", "general-purpose", "statusline-setup", "web-fetch"}
SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|CREDENTIAL|COOKIE|AUTH|SESSION|BEARER|PRIVATE)", re.I)
SECRET_VALUE = re.compile(
    r"(xox[abprs]-|xapp-|sk-[A-Za-z0-9]|ghp_|gho_|github_pat_|AKIA[0-9A-Z]{8}|AIza[0-9A-Za-z_-]{20}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.|Bearer\s+\S)"
)
# A long mixed-case-and-digits run in an argument: how a key looks, unlike a package or folder name.
LONG_RANDOM = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[A-Za-z0-9_+=/-]{32,}$")

# What the model reads when it decides whether to hand a task to the helper.
KNOWN = {
    "whatsapp": ("WhatsApp", "reading and searching the person's WhatsApp chats and messages, who wrote what and when, "
                             "and sending a message when they ask for one"),
    "imessage": ("iMessage", "reading and searching the person's iMessage and SMS conversations on this Mac, "
                             "and sending a message when they ask for one"),
    "slack": ("Slack", "reading and searching Slack channels, threads and direct messages, "
                       "and posting a message when they ask for one"),
}

TEXT = {
    "en": {
        "cloud": "cloud connector: it runs nothing on this computer, so it stays",
        "secret": "its settings hold a value that looks like a key ({where}). A helper file is a plain file, so it stays. "
                  "Keep the key in an environment variable the program reads, remove it from the connector's settings, "
                  "and run this again",
        "refs": "its settings use ${{...}} references, which a helper file does not expand, so it stays",
        "clash": "a helper file named {name} already exists and was not made by this script, so it stays",
        "name": "its name cannot be used for a helper file, so it stays",
        "reserved": "that name is one Claude Code already uses for its own helpers, so it stays",
        "nocommand": "it has no program to start, so it stays",
        "unknown": "not one of the connectors this has been checked with (WhatsApp, iMessage, Slack), so it stays. "
                   "To move it anyway: python3 connector-helpers.py apply --only {name}",
        "windows": "Not on Windows yet: it has only been measured on macOS and Linux. Nothing was changed.",
        "move": "moves to a helper: it starts only when a task needs it",
        "done": "already a helper: it starts only when a task needs it",
        "none": "No connector on this computer needs moving.",
        "head": "Connectors Claude Code starts with every conversation:",
        "nothing_to_move": "Nothing to move.",
        "claude_missing": "Claude Code's own command (claude) is not installed here, and it is the only safe way to take a "
                          "connector out of its list. Nothing was changed.",
        "dry": "Would move {name}: helper file {path}, entry kept in a backup.",
        "moved": "Moved {name}: it now starts only when a task needs it. Backup: {backup}. Undo: python3 \"{script}\" restore {name}",
        "failed": "Could not move {name} ({why}). It is exactly where it was.",
        "why_remove": "Claude Code refused to take it out of its list",
        "why_write": "the helper file could not be written",
        "why_check": "it was still in the list after the change",
        "restored": "Restored {name}: back in Claude Code's list, helper file removed.",
        "restore_exists": "{name} is already in Claude Code's list; its helper file was left as it is.",
        "restore_none": "{name} was not moved by this script, or its backup is missing.",
        "restore_failed": "Could not put {name} back ({why}). The backup is at {backup}.",
        "kept_file": "The helper file {path} was not made by this script and was left as it is.",
        "offer": "Some of your connectors run a program on your computer in every Claude Code conversation, used or not: "
                 "{names}. That adds up when you keep several conversations open. Claude can start each one only when a "
                 "task needs it, and stop it when the task ends. Nothing is deleted: a backup is kept and one command "
                 "puts everything back. An app that starts Claude Code itself may not see a moved connector: if you use one, "
                 "check it first.\n"
                 "  See the plan:  python3 \"{script}\" plan\n"
                 "  Move them:     python3 \"{script}\" apply\n"
                 "  Undo later:    python3 \"{script}\" restore --all",
    },
    "es": {
        "cloud": "conector en la nube: no corre nada en este computador, así que se queda",
        "secret": "su configuración guarda un valor que parece una clave ({where}). Un archivo de ayudante es un archivo "
                  "común, así que se queda. Guarda la clave en una variable de entorno que el programa lea, quítala de la "
                  "configuración del conector y ejecuta esto de nuevo",
        "refs": "su configuración usa referencias ${{...}}, que un archivo de ayudante no expande, así que se queda",
        "clash": "ya existe un archivo de ayudante llamado {name} que no hizo este script, así que se queda",
        "name": "su nombre no sirve para un archivo de ayudante, así que se queda",
        "reserved": "ese nombre ya lo usa Claude Code para sus propios ayudantes, así que se queda",
        "nocommand": "no tiene un programa que iniciar, así que se queda",
        "unknown": "no es uno de los conectores con los que se ha probado esto (WhatsApp, iMessage, Slack), así que se queda. "
                   "Para moverlo de todos modos: python3 connector-helpers.py apply --only {name}",
        "windows": "Todavía no en Windows: solo se ha medido en macOS y Linux. No se cambió nada.",
        "move": "pasa a un ayudante: se inicia solo cuando una tarea lo necesita",
        "done": "ya es un ayudante: se inicia solo cuando una tarea lo necesita",
        "none": "Ningún conector de este computador necesita moverse.",
        "head": "Conectores que Claude Code inicia con cada conversación:",
        "nothing_to_move": "No hay nada que mover.",
        "claude_missing": "El comando de Claude Code (claude) no está instalado aquí, y es la única forma segura de quitar un "
                          "conector de su lista. No se cambió nada.",
        "dry": "Movería {name}: archivo de ayudante {path}, entrada guardada en una copia de seguridad.",
        "moved": "Se movió {name}: ahora se inicia solo cuando una tarea lo necesita. Copia: {backup}. Deshacer: python3 \"{script}\" restore {name}",
        "failed": "No se pudo mover {name} ({why}). Está exactamente donde estaba.",
        "why_remove": "Claude Code se negó a quitarlo de su lista",
        "why_write": "no se pudo escribir el archivo de ayudante",
        "why_check": "seguía en la lista después del cambio",
        "restored": "Se restauró {name}: de vuelta en la lista de Claude Code, archivo de ayudante eliminado.",
        "restore_exists": "{name} ya está en la lista de Claude Code; su archivo de ayudante se dejó como estaba.",
        "restore_none": "{name} no lo movió este script, o falta su copia de seguridad.",
        "restore_failed": "No se pudo devolver {name} ({why}). La copia está en {backup}.",
        "kept_file": "El archivo de ayudante {path} no lo hizo este script y se dejó como estaba.",
        "offer": "Algunos de tus conectores corren un programa en tu computador en cada conversación de Claude Code, se usen "
                 "o no: {names}. Eso suma cuando mantienes varias conversaciones abiertas. Claude puede iniciar cada uno "
                 "solo cuando una tarea lo necesita y detenerlo cuando la tarea termina. No se borra nada: queda una copia "
                 "de seguridad y un comando lo devuelve todo. Una app que inicia Claude Code por su cuenta puede no ver un conector "
                 "movido: si usas una, revísala primero.\n"
                 "  Ver el plan:      python3 \"{script}\" plan\n"
                 "  Moverlos:         python3 \"{script}\" apply\n"
                 "  Deshacer después: python3 \"{script}\" restore --all",
    },
}


class Place(object):
    """Where everything lives. CLAUDE_CONFIG_DIR moves Claude Code's whole config folder, its list included."""

    def __init__(self):
        home = Path(os.path.expanduser("~"))
        custom = os.environ.get("CLAUDE_CONFIG_DIR")
        self.config = Path(custom) if custom else home / ".claude"
        self.claude_json = (Path(custom) / ".claude.json") if custom else home / ".claude.json"
        self.agents = self.config / "agents"
        self.state = self.config / "connector-helpers.json"
        self.backups = self.config / "connector-helpers-backup"

    def helper(self, name):
        return self.agents / (name + ".md")


def say(lang, key, **values):
    return TEXT[lang][key].format(**values)


def pick_language(arg):
    if arg in ("en", "es"):
        return arg
    return "es" if (os.environ.get("LC_ALL") or os.environ.get("LANG") or "").lower().startswith("es") else "en"


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_json(path, default):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def write_private(path, text):
    """Write a file only its owner can read, through a temporary file so a stop halfway leaves the old one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(str(tmp), str(path))


def user_servers(place):
    servers = read_json(place.claude_json, {}).get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def strings_in(entry):
    """Every text the entry would pass to the program, with where it sits (never the value)."""
    found = [("command", entry.get("command"))]
    for value in entry.get("args") or []:
        found.append(("an argument", value))
    for key, value in (entry.get("env") or {}).items():
        found.append((key, value))
    return [(where, text) for where, text in found if isinstance(text, str)]


def looks_like_a_key(entry):
    """The place of the first value that looks like a key, or None. Values themselves are never printed."""
    for key, value in (entry.get("env") or {}).items():
        if isinstance(value, str) and value and SECRET_NAME.search(key) and not value.startswith("${"):
            return key
    for where, text in strings_in(entry):
        if where == "command":
            continue
        if SECRET_VALUE.search(text) or LONG_RANDOM.match(text):
            return where
    return None


def without_passthrough(entry):
    """The entry minus its `NAME: "${NAME}"` settings. Claude Code expands that reference from its own environment, and a
    helper's program inherits that same environment, so the line adds nothing. Written into a helper file it would do
    harm: the helper does not expand it, so the program would receive the literal text instead of the value."""
    clean = dict(entry)
    env = {k: v for k, v in (entry.get("env") or {}).items() if v != "${" + str(k) + "}"}
    if env:
        clean["env"] = env
    else:
        clean.pop("env", None)
    return clean


def classify(name, entry, place, moved, picked):
    """(action, reason key, extra) for one connector in the user's list."""
    if name in moved and place.helper(name).exists():
        return "done", "done", {}
    if not isinstance(entry, dict):
        return "stay", "nocommand", {}
    if entry.get("type") in ("http", "sse") or entry.get("url"):
        return "stay", "cloud", {}
    if not isinstance(entry.get("command"), str) or not entry.get("command"):
        return "stay", "nocommand", {}
    if not NAME_OK.match(name):
        return "stay", "name", {}
    if name.lower() in RESERVED:
        return "stay", "reserved", {}
    clean = without_passthrough(entry)
    if any("${" in text for _, text in strings_in(clean)):
        return "stay", "refs", {}
    where = looks_like_a_key(clean)
    if where is not None:
        return "stay", "secret", {"where": where}
    helper = place.helper(name)
    if helper.exists() and MARK not in helper.read_text(encoding="utf-8", errors="replace"):
        return "stay", "clash", {"name": name}
    if name.lower() not in KNOWN and name not in picked:
        return "stay", "unknown", {"name": name}
    return "move", "move", {}


def plan_rows(place, picked=()):
    state = read_json(place.state, {})
    moved = state.get("moved") if isinstance(state.get("moved"), dict) else {}
    rows = []
    for name, entry in user_servers(place).items():
        action, why, extra = classify(name, entry, place, moved, picked)
        rows.append({"name": name, "action": action, "why": why, "extra": extra})
    for name in moved:  # moved earlier: no longer in the list, still worth one line
        if place.helper(name).exists() and all(r["name"] != name for r in rows):
            rows.append({"name": name, "action": "done", "why": "done", "extra": {}})
    return rows


# --- the helper file -------------------------------------------------------------------------------------------------


def q(value):
    """A YAML double-quoted scalar (JSON strings are valid YAML), so no value ever needs escaping by hand."""
    return json.dumps(value, ensure_ascii=False)


def key(text):
    return text if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", text) else q(text)


def emit(value, indent):
    """A YAML block for one value of the connector's settings: text and lists as JSON, maps as readable blocks."""
    pad = " " * indent
    if isinstance(value, dict) and value and all(not isinstance(v, (dict, list)) for v in value.values()):
        return "".join("\n{0}{1}: {2}".format(pad, key(k), q(v)) for k, v in value.items())
    return " " + q(value) if not isinstance(value, dict) else " " + json.dumps(value, ensure_ascii=False)


def render_helper(name, entry, script):
    label, what = KNOWN.get(name.lower(), (name, "anything that needs the {0} connector".format(name)))
    description = (
        "Use proactively for anything that needs the person's {0}: {1}. Hand it the whole question: it starts the {0} "
        "connector, answers with the facts that were asked for (names, numbers, dates, times, exact wording) and the "
        "connector stops when it finishes."
    ).format(label, what)
    lines = ["---", "name: " + q(name), "description: " + q(description), "tools: " + q("mcp__" + name), "mcpServers:", "  - {0}:".format(key(name))]
    for field, value in without_passthrough(entry).items():
        lines.append("      {0}:{1}".format(key(field), emit(value, 8)))
    lines += [
        "---",
        "<!-- {0} - made by connector-helpers.py. Undo: python3 \"{1}\" restore {2} -->".format(MARK, script, name),
        "You are the {0} helper. The {0} connector starts when you start and stops when you finish.".format(label),
        "",
        "- Use your {0} tools to answer the question you were handed. Hand back the facts that were asked for "
        "(names, numbers, dates, times, wording), not how you found them.".format(label),
        "- Read first. Send, reply, post, react, delete or mark as read only when the question clearly asks for it, "
        "and follow the connector's own confirmation step before anything goes out.",
        "- If a tool is missing or fails, say so in one line with the reason. Do not guess.",
        "",
    ]
    return "\n".join(lines)


# --- Claude Code's own command ----------------------------------------------------------------------------------------


def claude(*args):
    exe = shutil.which("claude")
    if exe is None:
        return None
    try:
        return subprocess.run([exe] + list(args), capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return None


# --- the steps ----------------------------------------------------------------------------------------------------------


def save_state(place, state):
    write_private(place.state, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def cmd_plan(place, lang, as_json):
    rows = plan_rows(place)
    if as_json:
        print(json.dumps([{"name": r["name"], "action": r["action"], "why": say(lang, r["why"], **r["extra"])} for r in rows],
                         indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print(say(lang, "none"))
        return 0
    print(say(lang, "head"))
    for row in rows:
        print("  {0}: {1}".format(row["name"], say(lang, row["why"], **row["extra"])))
    return 0


def cmd_apply(place, lang, only, dry_run):
    script = Path(__file__).resolve()
    state = read_json(place.state, {})
    moved = state.get("moved") if isinstance(state.get("moved"), dict) else {}
    servers = user_servers(place)
    todo = [r["name"] for r in plan_rows(place, only) if r["action"] == "move" and (not only or r["name"] in only)]
    if not todo:
        print(say(lang, "nothing_to_move"))
        return 0
    if dry_run:
        for name in todo:
            print(say(lang, "dry", name=name, path=place.helper(name)))
        return 0
    if shutil.which("claude") is None:
        print(say(lang, "claude_missing"))
        return 2
    code = 0
    for name in todo:
        entry = servers[name]
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
        backup = place.backups / "{0}-{1}.json".format(name, stamp)
        helper = place.helper(name)
        try:
            write_private(backup, json.dumps({"name": name, "scope": "user", "saved_at": now(), "entry": entry},
                                             indent=2, ensure_ascii=False) + "\n")
            write_private(helper, render_helper(name, entry, script))
        except OSError:
            print(say(lang, "failed", name=name, why=say(lang, "why_write")))
            code = 1
            continue
        result = claude("mcp", "remove", "--scope", "user", name)
        if result is None or result.returncode != 0:
            helper.unlink()
            print(say(lang, "failed", name=name, why=say(lang, "why_remove")))
            code = 1
            continue
        if name in user_servers(place):  # confirmed by the list itself, not by the command's say-so
            helper.unlink()
            print(say(lang, "failed", name=name, why=say(lang, "why_check")))
            code = 1
            continue
        moved[name] = {"helper": str(helper), "backup": str(backup), "moved_at": now()}
        state["moved"] = moved
        save_state(place, state)
        print(say(lang, "moved", name=name, backup=backup, script=script))
    return code


def cmd_restore(place, lang, names, everything):
    state = read_json(place.state, {})
    moved = state.get("moved") if isinstance(state.get("moved"), dict) else {}
    targets = list(moved) if everything else names
    if not targets:
        print(say(lang, "nothing_to_move"))
        return 0
    if shutil.which("claude") is None:
        print(say(lang, "claude_missing"))
        return 2
    code = 0
    for name in targets:
        record = moved.get(name)
        saved = read_json(Path(record["backup"]), {}) if record else {}
        if not saved.get("entry"):
            print(say(lang, "restore_none", name=name))
            code = 1
            continue
        if name in user_servers(place):
            print(say(lang, "restore_exists", name=name))
            continue
        result = claude("mcp", "add-json", "--scope", "user", name, json.dumps(saved["entry"], ensure_ascii=False))
        if result is None or result.returncode != 0 or name not in user_servers(place):
            print(say(lang, "restore_failed", name=name, why=say(lang, "why_remove"), backup=record["backup"]))
            code = 1
            continue
        helper = place.helper(name)
        if helper.exists() and MARK in helper.read_text(encoding="utf-8", errors="replace"):
            helper.unlink()
        elif helper.exists():
            print(say(lang, "kept_file", path=helper))
        del moved[name]
        state["moved"] = moved
        save_state(place, state)
        print(say(lang, "restored", name=name))
    return code


def cmd_offer(place, lang):
    state = read_json(place.state, {})
    if state.get("offered_at"):
        return 0
    names = sorted(r["name"] for r in plan_rows(place) if r["action"] == "move")
    if not names:
        return 0
    print(say(lang, "offer", names=", ".join(names), script=Path(__file__).resolve()))
    state["offered_at"] = now()
    save_state(place, state)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Connectors that run a program here start only when a task needs them.")
    parser.add_argument("--lang", choices=["en", "es"])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_plan = sub.add_parser("plan")
    p_plan.add_argument("--json", action="store_true")
    p_apply = sub.add_parser("apply")
    p_apply.add_argument("--only")
    p_apply.add_argument("--dry-run", action="store_true")
    p_restore = sub.add_parser("restore")
    p_restore.add_argument("names", nargs="*")
    p_restore.add_argument("--all", action="store_true")
    sub.add_parser("offer")
    args = parser.parse_args(argv)
    lang = pick_language(args.lang)
    if sys.platform.startswith("win"):  # measured on macOS and Linux only: change nothing elsewhere
        if args.cmd != "offer":
            print(say(lang, "windows"))
        return 0 if args.cmd == "offer" else 2
    place = Place()
    if args.cmd == "plan":
        return cmd_plan(place, lang, args.json)
    if args.cmd == "apply":
        only = set(filter(None, (args.only or "").split(",")))
        return cmd_apply(place, lang, only, args.dry_run)
    if args.cmd == "restore":
        if not args.all and not args.names:
            parser.error("restore needs a name or --all")
        return cmd_restore(place, lang, args.names, args.all)
    return cmd_offer(place, lang)


if __name__ == "__main__":
    sys.exit(main())
