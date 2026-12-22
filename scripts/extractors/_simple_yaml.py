"""A note's frontmatter as a dict, with or without PyYAML (a new computer has none).

Without PyYAML this reads what notes use: values, quoted text, lists on one
line or one item per line, and `{a: x, b: y}`. Anything else raises ValueError, because a note left
alone can be read later and a wrong value written into it stays.
"""
import json
import re
from datetime import date

try:
    import yaml
except ImportError:
    yaml = None

_WORDS = {"": None, "~": None, "null": None, "true": True, "yes": True, "on": True,
          "false": False, "no": False, "off": False}
_NUMBER = re.compile(r"[-+]?(?:0|[1-9]\d*)(\.\d*(?:[eE][-+]\d+)?)?|[-+]?(\.\d+)")
_QUOTED = re.compile(r"""(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)')\s*(?:\s#.*)?""")
_IN_A_LIST = re.compile(r"""\s*("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|\[\[.*?\]\]|[^,]*)\s*(?:,|$)""")
_PAIR = re.compile(r"([^\s:][^:]*):(?:\s+(.*))?")


def _items(raw):
    """What is between the brackets of `raw`, cut at its commas."""
    inside, at, items = raw[1:-1], 0, []
    while at < len(inside):
        item = _IN_A_LIST.match(inside, at)
        if not item:
            raise ValueError(f"cannot read {raw!r}")
        if item.group(1).strip():
            items.append(item.group(1).strip())
        at = item.end()
    return items


def _pair(text):
    pair = _PAIR.fullmatch(text)
    if not pair:
        raise ValueError(f"cannot read {text!r}")
    return pair.group(1).strip().strip("'\""), _value(pair.group(2) or "")


def _value(raw):
    raw = raw.strip()
    if raw.startswith("#"):  # `author: # who wrote it` has no author yet
        return None
    if raw[:1] in ("'", '"'):
        quoted = _QUOTED.fullmatch(raw)
        if not quoted:
            raise ValueError(f"cannot read {raw!r}")
        if raw[0] == "'":
            return quoted.group(2).replace("''", "'")
        return json.loads(f'"{quoted.group(1)}"')
    raw = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    if raw.startswith("[["):  # a bare wikilink: one value
        return raw
    if raw.startswith("[") and raw.endswith("]"):
        return [_value(item) for item in _items(raw)]
    if raw.startswith("{") and raw.endswith("}") and "{" not in raw[1:] and "[" not in raw:
        return dict(_pair(item) for item in _items(raw))
    if raw.lower() in _WORDS:
        return _WORDS[raw.lower()]
    if raw[0] in "|>[]{}&*!%@`,?" or ": " in raw or raw.endswith(":") or raw.startswith("- "):
        raise ValueError(f"cannot read {raw!r}")
    number = _NUMBER.fullmatch(raw)
    if number:
        return float(raw) if number.group(1) or number.group(2) else int(raw)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return date.fromisoformat(raw)
    return raw


def load_yaml(text):
    if yaml is not None:
        return yaml.safe_load(text)
    out, key = {}, None
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = re.fullmatch(r"\s*-(?:\s+(.*))?", line)
        if item and key and (out[key] is None or isinstance(out[key], list)):
            out[key] = [*(out[key] or []), _value(item.group(1) or "")]
            continue
        if item:
            raise ValueError(f"cannot read {line!r}")
        key, value = _pair(line)
        out[key] = value
    return out
