#!/usr/bin/env python3
"""Focused regression test for Drift Audit table parsing."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path


SCRIPT = Path(__file__).with_name("compress-vault-doc.py")


def _load_script():
    spec = importlib.util.spec_from_file_location("compress_vault_doc_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_auto_from_drift_reads_table_rows_and_deduplicates(tmp_path, monkeypatch):
    meta = tmp_path / "⚙️ Meta"
    meta.mkdir()
    large = tmp_path / "System" / "large.md"
    small = tmp_path / "System" / "small.md"
    large.parent.mkdir()
    large.write_text("large", encoding="utf-8")
    small.write_text("small", encoding="utf-8")
    (meta / "Drift Audit.md").write_text(
        "\n".join(
            [
                "| File | Path | Edits | Size |",
                "|---|---|---|---|",
                "| [[large]] | `System/large.md` | 8 | 31.5 KB |",
                "| [[small]] | `System/small.md` | 9 | 29.9 KB |",
                "| [[large]] | `System/large.md` | 8 | 31.5 KB |",
            ]
        ),
        encoding="utf-8",
    )

    module = _load_script()
    monkeypatch.setattr(module, "VAULT_ROOT", tmp_path)

    assert module.auto_from_drift() == [large]


class _MonkeyPatch:
    """Minimal stand-in for pytest's monkeypatch so the suite also runs as a plain script."""

    def __init__(self):
        self._undo = []

    def setattr(self, target, name, value):
        old = getattr(target, name)
        self._undo.append(lambda: setattr(target, name, old))
        setattr(target, name, value)

    def setenv(self, name, value):
        old = os.environ.get(name)
        self._undo.append(lambda: os.environ.__setitem__(name, old) if old is not None else os.environ.pop(name, None))
        os.environ[name] = value

    def delenv(self, name, raising=True):
        if name not in os.environ:
            if raising:
                raise KeyError(name)
            return
        old = os.environ.pop(name)
        self._undo.append(lambda: os.environ.__setitem__(name, old))

    def undo(self):
        while self._undo:
            self._undo.pop()()


if __name__ == "__main__":
    # Windows cp1252-console safety (#313): force UTF-8 so a non-ASCII print can't crash.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")  # Python 3.7+
        except (AttributeError, ValueError):
            pass
    import tempfile

    monkeypatch = _MonkeyPatch()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            test_auto_from_drift_reads_table_rows_and_deduplicates(Path(tmp), monkeypatch)
    finally:
        monkeypatch.undo()
    print("ok   test_auto_from_drift_reads_table_rows_and_deduplicates")
