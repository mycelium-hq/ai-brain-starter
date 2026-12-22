"""A note's frontmatter as a dict, with or without PyYAML (a new computer has none).

Without PyYAML this reads what notes use: values, quoted text, and lists on one
line or one item per line. Anything else raises ValueError, because a note left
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


def _value(raw):
    raw = raw.strip()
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
        inside, at, items = raw[1:-1], 0, []
        while at < len(inside):
            item = _IN_A_LIST.match(inside, at)
            if not item:
                raise ValueError(f"cannot read {raw!r}")
            if item.group(1).strip():
                items.append(_value(item.group(1)))
            at = item.end()
        return items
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
        pair = re.fullmatch(r"([^\s:][^:]*):(?:\s+(.*))?", line)
        if not pair or item:
            raise ValueError(f"cannot read {line!r}")
        key = pair.group(1).strip().strip("'\"")
        out[key] = _value(pair.group(2) or "")
    return out
