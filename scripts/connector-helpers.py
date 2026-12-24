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
cost little, so they stay exactly where they are. So does any connector whose settings hold a key (checked by the name of
the setting, by how well-known keys start and by how a long random run of characters looks, and when in doubt it stays): a
helper file is a plain file that gets shared and committed. So does a connector whose name differs from another's only by
capital letters (a Mac keeps one file for both). Claude Code does NOT expand ${VARIABLE} inside a helper's connector
settings (measured on 2.1.337 and 2.1.353: the program receives the literal text), but a program started by a helper
does inherit the environment Claude Code runs in. So a setting that is only `NAME: "${NAME}"` is left out of the helper
file (the program gets NAME from the environment, exactly as before), and a connector with any other ${...} reference
stays.

SAFETY. Reads ~/.claude.json, never writes it: every change goes through Claude Code's own command
(`claude mcp remove` / `claude mcp add-json`), and what happened is decided by reading the list again, never by the
command's exit code. Before a connector moves, its entry is saved in ~/.claude/connector-helpers-backup/ (readable only by
you, never overwritten) and the move is written in ~/.claude/connector-helpers.json; `restore` puts the connector back.
A connector moves only after its program was started once here and answered with its tools in time (see ANSWER_SECONDS).
A damaged record of moves is never written over. An entry you added, a helper file you wrote and a connector that does
not qualify are never touched. Nothing is moved without `apply`.

KNOWN LIMITS (Claude Code, measured): a helper's connector has 30 seconds to start (MCP_TIMEOUT changes it). One that is
late leaves the helper without tools for the rest of that conversation. Helpers do not start their connector when Claude Code runs in strict MCP mode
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
# exit-contract: NOT-A-CHECKER -- moves connector entries into helper files and back; exit 0 means it did what was asked,
#   1 or 2 means it refused or failed
import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import shutil
import threading
import time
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
SECRET_WORDS = "KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|CREDENTIAL|COOKIE|AUTH|SESSION|BEARER|PRIVATE"
SECRET_NAME = re.compile("(" + SECRET_WORDS + ")", re.I)
# A word like that, then ':' or '=', inside a longer text ('?apikey=...', 'X-Api-Key:...', 'token=...', '{"token":"..."}'): what
# follows is the value.
KEYED = re.compile("(" + SECRET_WORDS + r")[A-Za-z0-9_-]*[\"']?\s*[:=]\s*[\"']?([^\s\"',}]+)", re.I)
# Where a key is usually joined to something else in a longer text: a web address (its path, its query, its fragment), a
# header, an id and a token, a value inside a JSON text.
JOINS = re.compile(r"[\s:=?&@,;/#\"'{}\[\]]+")
# How well-known keys start: Slack (every xox kind), Anthropic and OpenAI, Stripe, GitHub, GitLab, AWS, Google, a JWT, an
# Authorization value, a password inside a web address. A kind of key not listed here is caught by looks_random().
SECRET_VALUE = re.compile(
    r"((?<![A-Za-z0-9])(xox[a-z][.-]|xapp-|sk-[A-Za-z0-9][A-Za-z0-9_-]{15}|[sr]k_(live|test)_|gh[pousr]_|github_pat_|"
    r"glpat-|AKIA[0-9A-Z]{8}|ASIA[0-9A-Z]{8}|AIza[0-9A-Za-z_-]{20}|ya29\.)|eyJ[A-Za-z0-9_-]{10,}\.|(Bearer|Basic)\s+\S|"
    r"://[^/\s:@]+:[^/\s@]+@)"
)
KEY_CHARS = re.compile(r"^[A-Za-z0-9_+=%/-]+$")
WORD = re.compile(r"^[A-Za-z][a-z]{2,}$")
STAMP = re.compile(r"^[0-9]{1,14}$")  # a number, a date or a time of day: no part of a key looks like that by chance
# The characters YAML and JavaScript both end a line at, which JSON leaves as they are. Built from numbers, so this file
# never holds one itself.
LINE_ENDS = {0x2028: "\\" + "u2028", 0x2029: "\\" + "u2029", 0x85: "\\" + "u0085"}

# Claude Code gives a helper's connector 30 seconds to start (measured on 2.1.355: one that needs 35 leaves the helper with no
# tools, and asking again in the same conversation does not start it again). A program that needs more than half of that
# today would miss it on a busier day, so it stays. The variable is for the test.
ANSWER_SECONDS = float(os.environ.get("CONNECTOR_HELPERS_ANSWER_SECONDS") or 15)
ANSWER_BYTES = 8 * 1024 * 1024  # more than any list of tools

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
        "studio": "Mycelium Studio on this computer starts its connectors from the same list, and it would lose this one, so it "
                  "stays. To move it anyway: apply --only {name}",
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
        "checking": "Starting {name} once to see that it answers...",
        "try": "Try it: in a new conversation ask for a health check with each helper. If one says its tools are missing, undo it "
               "with the command above.",
        "why_answer": "started once, it did not list its tools within {seconds} seconds: it is not working, or this computer is "
                      "too busy right now. Check that it works, or try again later",
        "why_remove": "Claude Code did not take it out of its list",
        "why_write": "the helper file could not be written",
        "why_add": "Claude Code did not put it back in its list",
        "restored": "Restored {name}: back in Claude Code's list, helper file removed.",
        "restored_kept": "Restored {name}: back in Claude Code's list. If that helper file still starts it, it will run twice: "
                         "delete the file if you do not want that.",
        "restore_exists": "{name} is already in Claude Code's list, so there is nothing to put back.",
        "restore_none": "{name} was not moved by this script, or its backup is missing.",
        "restore_failed": "Could not put {name} back ({why}). The backup is at {backup}.",
        "restored_already": "{name} is already back in Claude Code's list. Its helper file was removed so it does not run twice.",
        "twin": "another connector has the same name apart from capital letters, and this computer keeps one helper file for "
                "both, so it stays",
        "both": "it is in Claude Code's list and its helper file is still there, so it would run twice. To finish putting it "
                "back: python3 connector-helpers.py restore {name}",
        "orphan": "a helper file this script made for {name} is already there and the record of that move is gone, so this "
                  "one stays and the file is not overwritten. To bring the first one back, rename or remove this one in "
                  "Claude Code's list first, then run: python3 connector-helpers.py restore {name}",
        "restore_orphan": "{name} is in Claude Code's list, and the helper file {path} was made by this script for an earlier "
                          "connector with the same name, so nothing was changed. To bring the earlier one back, rename or "
                          "remove the one in Claude Code's list first, then run: python3 connector-helpers.py restore {name}",
        "lost": "moved earlier, but its helper file is gone (or was changed by hand) and it is not in Claude Code's list, so "
                "nothing this script made starts it. To bring it back: python3 connector-helpers.py restore {name}",
        "unsure": "Could not tell whether {name} was taken out of Claude Code's list, because the list could not be read. "
                  "Nothing was deleted. Backup: {backup}. To put it back: python3 \"{script}\" restore {name}",
        "state_damaged": "The record of earlier moves ({path}) cannot be read, so nothing was changed and the file was left "
                         "as it is. Fix or delete it. `restore` still works from the backups.",
        "list_unreadable": "Claude Code's list ({path}) cannot be read right now, so nothing was changed.",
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
        "studio": "Mycelium Studio en este computador inicia sus conectores desde la misma lista y perdería este, así que se "
                  "queda. Para moverlo de todos modos: apply --only {name}",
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
        "checking": "Iniciando {name} una vez para ver que responde...",
        "try": "Pruébalo: en una conversación nueva pide una revisión de estado con cada ayudante. Si uno dice que le faltan sus "
               "herramientas, deshazlo con el comando de arriba.",
        "why_answer": "al iniciarlo una vez, no mostró sus herramientas en {seconds} segundos: no está funcionando, o este "
                      "computador está muy ocupado ahora. Revisa que funcione o inténtalo más tarde",
        "why_remove": "Claude Code no lo quitó de su lista",
        "why_write": "no se pudo escribir el archivo de ayudante",
        "why_add": "Claude Code no lo devolvió a su lista",
        "restored": "Se restauró {name}: de vuelta en la lista de Claude Code, archivo de ayudante eliminado.",
        "restored_kept": "Se restauró {name}: de vuelta en la lista de Claude Code. Si ese archivo de ayudante todavía lo inicia, "
                         "correrá dos veces: borra el archivo si no quieres eso.",
        "restore_exists": "{name} ya está en la lista de Claude Code, así que no hay nada que devolver.",
        "restore_none": "{name} no lo movió este script, o falta su copia de seguridad.",
        "restore_failed": "No se pudo devolver {name} ({why}). La copia está en {backup}.",
        "restored_already": "{name} ya está de vuelta en la lista de Claude Code. Se quitó su archivo de ayudante para que no "
                            "corra dos veces.",
        "twin": "otro conector tiene el mismo nombre salvo por las mayúsculas, y este computador guarda un solo archivo de "
                "ayudante para los dos, así que se queda",
        "both": "está en la lista de Claude Code y su archivo de ayudante sigue ahí, así que correría dos veces. Para "
                "terminar de devolverlo: python3 connector-helpers.py restore {name}",
        "orphan": "ya hay un archivo de ayudante que este script hizo para {name} y el registro de ese movimiento ya no está, "
                  "así que este se queda y el archivo no se sobrescribe. Para devolver el primero, cambia primero el nombre "
                  "de este en la lista de Claude Code o quítalo, y luego ejecuta: python3 connector-helpers.py restore {name}",
        "restore_orphan": "{name} está en la lista de Claude Code, y el archivo de ayudante {path} lo hizo este script para un "
                          "conector anterior con el mismo nombre, así que no se cambió nada. Para devolver el anterior, cambia "
                          "primero el nombre del que está en la lista de Claude Code o quítalo, y luego ejecuta: python3 "
                          "connector-helpers.py restore {name}",
        "lost": "se movió antes, pero su archivo de ayudante ya no está (o se cambió a mano) y no está en la lista de Claude "
                "Code, así que nada de lo que hizo este script lo inicia. Para devolverlo: python3 connector-helpers.py restore {name}",
        "unsure": "No se pudo saber si {name} salió de la lista de Claude Code, porque la lista no se pudo leer. No se "
                  "borró nada. Copia: {backup}. Para devolverlo: python3 \"{script}\" restore {name}",
        "state_damaged": "No se puede leer el registro de movimientos anteriores ({path}), así que no se cambió nada y el "
                         "archivo se dejó como estaba. Arréglalo o bórralo. `restore` sigue funcionando con las copias.",
        "list_unreadable": "La lista de Claude Code ({path}) no se puede leer ahora, así que no se cambió nada.",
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
        # Mycelium Studio starts connectors from the same list, by name and only when a chat needs one. It does not read helper
        # files, so a connector that leaves the list is gone from Studio.
        self.studio = (home / "Library" / "Application Support" / "Mycelium Studio").is_dir()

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


def read_list(place):
    """Claude Code's list of user connectors as a dict ({} when there is none yet), or None when it cannot be read. What
    happened to a connector is decided by reading this again after each command, never by the command's exit code."""
    try:
        text = place.claude_json.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    servers = data.get("mcpServers")
    return servers if isinstance(servers, dict) else {}


def user_servers(place):
    return read_list(place) or {}


def read_state(place):
    """(state, damaged): the record of moves, and whether the file is there but cannot be read as one. A damaged record is
    never written over."""
    try:
        text = place.state.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}, False
    except (OSError, ValueError):
        return {}, True
    try:
        data = json.loads(text)
    except ValueError:
        return {}, True
    if not isinstance(data, dict) or not isinstance(data.get("moved", {}), dict):
        return {}, True
    return data, False


def made_for(text):
    """The connector name a helper file of ours carries in its own `name:` line, or None when it is not there or cannot be
    read. A Mac keeps one file for two names that differ only by capitals, so the file's own name is what says whose it is."""
    for line in text.splitlines()[:5]:
        if line.startswith("name: "):
            try:
                value = json.loads(line[len("name: "):])
            except ValueError:
                return None
            return value if isinstance(value, str) else None
    return None


def helper_status(path, name=None):
    """'none' (no such file), 'ours' (made by this script, and for `name` exactly, capitals included, when one is given) or
    'other' (anything else there, or what cannot be read)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "none"
    except OSError:
        return "other"
    if MARK not in text:
        return "other"
    return "ours" if name is None or made_for(text) == name else "other"


def helper_names(place):
    """The names of the helper files in the agents folder that this script made."""
    try:
        files = sorted(place.agents.glob("*.md"))
    except OSError:
        return []
    return [path.stem for path in files if NAME_OK.match(path.stem) and helper_status(path) == "ours"]


def forget(path):
    """Delete a file this script made; one that is already gone is fine."""
    if path is None:
        return
    try:
        path.unlink()
    except OSError:
        pass


def write_new(directory, stem, text):
    """Create a new file only its owner can read, never replacing one: a name already taken gets a number."""
    directory.mkdir(parents=True, exist_ok=True)
    for n in range(1000):
        path = directory / "{0}{1}.json".format(stem, "" if n == 0 else "-" + str(n))
        try:
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
        except (OSError, UnicodeError):
            forget(path)
            raise
        return path
    raise OSError("no free backup name")


def env_of(entry):
    env = entry.get("env")
    return env if isinstance(env, dict) else {}


def args_of(entry):
    args = entry.get("args")
    return args if isinstance(args, list) else []


def strings_in(entry):
    """Every text the entry would pass to the program, with where it sits (never the value)."""
    found = [("command", entry.get("command"))]
    for value in args_of(entry):
        found.append(("an argument", value))
    for setting, value in env_of(entry).items():
        found.append((setting, value))
    return [(where, text) for where, text in found if isinstance(text, str)]


def looks_random(text):
    """A long run of letters and digits that is not made of words: how a key looks. A package name made of words
    ('slack-mcp-server-for-teams-v2') and a folder path made of words are not. A text that starts with '/' is judged like
    any other: a key can start with one."""
    if len(text) < 32 or not KEY_CHARS.match(text):
        return False
    if not (re.search(r"[A-Za-z]", text) and re.search(r"[0-9]", text)):
        return False
    pieces = [piece for piece in re.split(r"[-_/]", text) if piece]
    if len(pieces) < 2:
        return True
    words = sum(len(piece) for piece in pieces if WORD.match(piece) or STAMP.match(piece))
    return words * 10 < sum(len(piece) for piece in pieces) * 6


def is_path(text):
    """A folder or file location: not a key, whatever the setting that holds it is called."""
    return text == "~" or text.startswith(("/", "./", "../", "~/"))


def chunks(text):
    """The text, and the pieces a key can hide in inside it: what is left when it is split where a key is joined to something
    else, and each of those with its dots taken out (a token written as three dotted parts)."""
    found = [text]
    for piece in JOINS.split(text):
        if piece:
            found.append(piece)
            if "." in piece:
                found.append(piece.replace(".", ""))
    return found


def looks_like_a_key(entry):
    """The place of the first value that looks like a key, or None. Values themselves are never printed. A doubtful
    setting keeps the connector where it is, because a helper file is a plain file."""
    for setting, value in env_of(entry).items():
        if isinstance(value, str) and value and SECRET_NAME.search(str(setting)) and not value.startswith("${") and not is_path(value):
            return setting
    args = args_of(entry)
    for i, text in enumerate(args):  # `--token VALUE` and `--api-key=VALUE`: what such a flag holds is never copied
        if isinstance(text, str) and text.startswith("-") and SECRET_NAME.search(text):
            value = text.split("=", 1)[1] if "=" in text else (args[i + 1] if i + 1 < len(args) else None)
            # A flag with no value after it is a switch, and a location is not a key.
            if isinstance(value, str) and value and not value.startswith(("-", "${")) and not is_path(value):
                return "an argument"
    for where, text in strings_in(entry):
        if where == "command":
            continue
        if SECRET_VALUE.search(text) or any(not is_path(m.group(2)) for m in KEYED.finditer(text)):
            return where
        if any(looks_random(piece) for piece in chunks(text)):
            return where
    return None


def without_passthrough(entry):
    """The entry minus its `NAME: "${NAME}"` settings. Claude Code expands that reference from its own environment, and a
    helper's program inherits that same environment, so the line adds nothing. Written into a helper file it would do
    harm: the helper does not expand it, so the program would receive the literal text instead of the value."""
    clean = dict(entry)
    env = {k: v for k, v in env_of(entry).items() if v != "${" + str(k) + "}"}
    if env:
        clean["env"] = env
    else:
        clean.pop("env", None)
    return clean


def classify(name, entry, place, moved, picked, names):
    """(action, reason key, extra) for one connector in the user's list. `names` is every name in the list, in the record of
    moves or on a helper file: two that differ only by capitals share one file on a Mac."""
    if sum(1 for other in names if other.lower() == name.lower()) > 1:  # first: the helper file of the other spelling is not this one's
        return "stay", "twin", {}
    helper = helper_status(place.helper(name), name)
    if helper == "ours":
        if name in moved:  # back in the list while its helper file is still there: it would run twice
            return "stay", "both", {"name": name}
        # A helper file this script made is there and the record of its move is gone: taking this entry over would
        # overwrite the first connector's definition, which only the backup would still hold.
        return "stay", "orphan", {"name": name}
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
    if helper == "other":
        return "stay", "clash", {"name": name}
    if place.studio and name not in picked:
        return "stay", "studio", {"name": name}
    if name.lower() not in KNOWN and name not in picked:
        return "stay", "unknown", {"name": name}
    return "move", "move", {}


def plan_rows(place, picked=()):
    moved = read_state(place)[0].get("moved") or {}
    servers = user_servers(place)
    names = list(servers) + [name for name in moved if name not in servers]
    names += [name for name in helper_names(place) if name not in names]  # a capitals twin of a helper file is a twin too
    rows = []
    for name, entry in servers.items():
        action, why, extra = classify(name, entry, place, moved, picked, names)
        rows.append({"name": name, "action": action, "why": why, "extra": extra})
    for name in moved:  # moved earlier: no longer in the list, still worth one line
        if name in servers:
            continue
        if helper_status(place.helper(name), name) == "ours":
            rows.append({"name": name, "action": "done", "why": "done", "extra": {}})
        else:  # the record says it was moved, and its helper file is not there any more: it runs nowhere until it is restored
            rows.append({"name": name, "action": "lost", "why": "lost", "extra": {"name": name}})
    return rows


# --- the helper file -------------------------------------------------------------------------------------------------


def q(value):
    """A YAML double-quoted scalar (JSON strings are valid YAML), so no value ever needs escaping by hand."""
    return json.dumps(value, ensure_ascii=False).translate(LINE_ENDS)


def key(text):
    return text if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", text) else q(text)


def emit(value, indent):
    """A YAML block for one value of the connector's settings: text and lists as JSON, maps as readable blocks."""
    pad = " " * indent
    if isinstance(value, dict) and value and all(not isinstance(v, (dict, list)) for v in value.values()):
        return "".join("\n{0}{1}: {2}".format(pad, key(k), q(v)) for k, v in value.items())
    return " " + q(value)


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
        return subprocess.run([exe] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return None


def answers(entry):
    """Whether the connector's program, started the way a helper starts it, says what tools it has within ANSWER_SECONDS. It
    only opens and lists: no tool is called, and nothing it prints is shown."""
    env = dict(os.environ)
    env.update((str(k), str(v)) for k, v in env_of(without_passthrough(entry)).items())
    try:
        program = subprocess.Popen([entry["command"]] + [str(a) for a in args_of(entry)], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
    except (OSError, ValueError):
        return False
    has_tools, over = threading.Event(), threading.Event()

    def send(message):
        program.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        program.stdin.flush()

    def talk():
        try:
            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "connector-helpers", "version": "1"}}})
            read = 0
            while read < ANSWER_BYTES:  # a program that floods its output is not a connector that answers
                line = program.stdout.readline(ANSWER_BYTES - read)
                if not line:
                    return
                read += len(line)
                try:
                    reply = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue  # some programs print other lines first
                if not isinstance(reply, dict) or not ("result" in reply or "error" in reply):
                    continue
                if reply.get("id") == 1 and "result" in reply:
                    send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
                    continue
                result = reply.get("result")
                if reply.get("id") == 2 and isinstance(result, dict) and result.get("tools"):
                    has_tools.set()
                return
        except (OSError, ValueError):
            pass
        finally:
            over.set()

    try:
        threading.Thread(target=talk, daemon=True).start()
        over.wait(ANSWER_SECONDS)
        ok = has_tools.is_set()
        try:
            program.stdin.close()  # how Claude Code ends one: most programs stop by themselves here
            program.wait(3)
        except (OSError, subprocess.TimeoutExpired):
            pass
    finally:  # also when the person stops this script: whatever the program started ends with it, and nothing else does
        for stop in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(program.pid, stop)  # its own group, made for this check
                program.wait(1)
                time.sleep(0.2)
            except (OSError, subprocess.TimeoutExpired):
                pass
    return ok


# --- the steps ----------------------------------------------------------------------------------------------------------


def save_state(place, state):
    write_private(place.state, json.dumps(state, indent=2, ensure_ascii=False) + "\n")


def keep_state(place, state):
    """Save the record of moves. A failure here never undoes a step that already worked."""
    try:
        save_state(place, state)
    except OSError:
        pass


def find_backup(place, name, record):
    """(path, saved entry file) of the backup to restore `name` from: the one its record names, else the newest one saved
    for that name (a record that is gone, or a file that is). None when there is no usable backup."""
    def usable(candidate):
        saved = read_json(candidate, {})
        if isinstance(saved, dict) and saved.get("name") == name and isinstance(saved.get("entry"), dict) and saved["entry"]:
            return str(saved.get("saved_at", "")), str(candidate), candidate, saved
        return None

    named = record.get("backup")
    if isinstance(named, str):
        found = usable(Path(named))
        if found is not None:
            return found[2], found[3]
    try:
        candidates = sorted(place.backups.glob("*.json"))
    except OSError:
        candidates = []
    found = [item for item in (usable(candidate) for candidate in candidates) if item is not None]
    if not found:
        return None
    best = max(found)
    return best[2], best[3]


def cmd_plan(place, lang, as_json):
    rows = plan_rows(place)
    if as_json:
        print(json.dumps([{"name": r["name"], "action": r["action"], "why": say(lang, r["why"], **r["extra"])} for r in rows],
                         indent=2, ensure_ascii=False))
        return 0
    if read_state(place)[1]:
        print(say(lang, "state_damaged", path=place.state))
    if not rows:
        print(say(lang, "none"))
        return 0
    print(say(lang, "head"))
    for row in rows:
        print("  {0}: {1}".format(row["name"], say(lang, row["why"], **row["extra"])))
    return 0


def cmd_apply(place, lang, only, dry_run):
    script = Path(__file__).resolve()
    todo = [r["name"] for r in plan_rows(place, only) if r["action"] == "move" and (not only or r["name"] in only)]
    if not todo:
        print(say(lang, "nothing_to_move"))
        return 0
    if dry_run:
        for name in todo:
            print(say(lang, "dry", name=name, path=place.helper(name)))
        return 0
    state, damaged = read_state(place)
    if damaged:  # the record of earlier moves is never written over
        print(say(lang, "state_damaged", path=place.state))
        return 1
    servers = read_list(place)
    if servers is None:
        print(say(lang, "list_unreadable", path=place.claude_json))
        return 1
    if shutil.which("claude") is None:
        print(say(lang, "claude_missing"))
        return 2
    moved = state.setdefault("moved", {})
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d%H%M%S")
    code, any_moved = 0, False
    for name in todo:
        entry, helper, backup = servers[name], place.helper(name), None
        print(say(lang, "checking", name=name), flush=True)
        if not answers(entry):  # before anything is written or taken out of the list
            print(say(lang, "failed", name=name, why=say(lang, "why_answer", seconds=int(ANSWER_SECONDS))))
            code = 1
            continue
        try:
            backup = write_new(place.backups, "{0}-{1}".format(name, stamp), json.dumps(
                {"name": name, "scope": "user", "saved_at": now(), "entry": entry}, indent=2, ensure_ascii=False) + "\n")
            write_private(helper, render_helper(name, entry, script))
            moved[name] = {"helper": str(helper), "backup": str(backup), "moved_at": now()}
            save_state(place, state)  # before the entry leaves the list: there is always a record to undo from
        except (OSError, UnicodeError):
            moved.pop(name, None)
            forget(helper)
            forget(backup)
            print(say(lang, "failed", name=name, why=say(lang, "why_write")))
            code = 1
            continue
        claude("mcp", "remove", "--scope", "user", name)  # what happened is read from the list, never from the exit code
        listed = read_list(place)
        if listed is None:  # cannot tell: keep the helper, the record and the backup, which can undo it
            print(say(lang, "unsure", name=name, backup=backup, script=script))
            return 1
        if name in listed:  # it did not move: undo what this attempt made
            moved.pop(name, None)
            forget(helper)
            forget(backup)
            keep_state(place, state)
            print(say(lang, "failed", name=name, why=say(lang, "why_remove")))
            code = 1
            continue
        print(say(lang, "moved", name=name, backup=backup, script=script))
        any_moved = True
    if any_moved:
        print(say(lang, "try"))
    return code


def cmd_restore(place, lang, names, everything):
    state, damaged = read_state(place)
    moved = state.setdefault("moved", {})
    targets = (list(moved) + [name for name in helper_names(place) if name not in moved]) if everything else list(names)
    if not targets:
        print(say(lang, "nothing_to_move"))
        return 0
    if shutil.which("claude") is None:
        print(say(lang, "claude_missing"))
        return 2
    if damaged:  # the unreadable file stays beside the new record, never replaced by it
        try:
            os.replace(str(place.state), str(place.state) + ".damaged")
        except OSError:
            pass
    code = 0
    for name in targets:
        listed = read_list(place)
        if listed is None:
            print(say(lang, "list_unreadable", path=place.claude_json))
            return 1
        if not NAME_OK.match(name):
            print(say(lang, "restore_none", name=name))
            code = 1
            continue
        helper = place.helper(name)
        mine = helper_status(helper, name)  # ours for this name exactly: a file made for the same name in other capitals is not
        record = moved.get(name) if isinstance(moved.get(name), dict) else {}
        if name not in moved and mine != "ours":  # never moved by this script (a record that is gone leaves its helper file)
            print(say(lang, "restore_none", name=name))
            code = 1
            continue
        if name in listed:  # back already: by hand, or a move that stopped before it took the entry out
            if mine == "ours" and name not in moved:
                # No record of a move, and this name is in the list: that is another connector with the name of the one the
                # helper file was made for. The helper file is all that is left of the first, so it stays and nothing runs twice
                # by this script's doing. Taking the one in the list out (or renaming it) first lets restore bring the first back.
                print(say(lang, "restore_orphan", name=name, path=helper))
                code = 1
                continue
            if mine == "ours":
                forget(helper)
                print(say(lang, "restored_already", name=name))
            else:
                print(say(lang, "restore_exists", name=name))
            moved.pop(name, None)
            keep_state(place, state)
            continue
        found = find_backup(place, name, record)
        if found is None:
            print(say(lang, "restore_none", name=name))
            code = 1
            continue
        backup, saved = found
        claude("mcp", "add-json", "--scope", "user", name, json.dumps(saved["entry"], ensure_ascii=False))
        listed = read_list(place)
        if listed is None or name not in listed:
            print(say(lang, "restore_failed", name=name, why=say(lang, "why_add"), backup=backup))
            code = 1
            continue
        if mine == "ours":
            forget(helper)
        moved.pop(name, None)
        keep_state(place, state)
        if mine == "other":  # a file this script did not make stays where it is, and it may still start the connector
            print(say(lang, "kept_file", path=helper))
            print(say(lang, "restored_kept", name=name))
        else:
            print(say(lang, "restored", name=name))
    return code


def cmd_offer(place, lang):
    state, damaged = read_state(place)
    if damaged or state.get("offered_at"):
        return 0
    names = sorted(r["name"] for r in plan_rows(place) if r["action"] == "move")
    if not names:
        return 0
    print(say(lang, "offer", names=", ".join(names), script=Path(__file__).resolve()))
    state["offered_at"] = now()
    keep_state(place, state)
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
