#!/usr/bin/env python3
"""Focused regression test for Drift Audit table parsing."""

from __future__ import annotations

import importlib.util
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
