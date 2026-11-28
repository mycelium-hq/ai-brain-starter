"""HRV and resting heart rate from an Oura night reach the journal.

Two failures this pins, both of which left the daily journal with no HRV:

1. Oura's v2 `/sleep` document carries the night's mean HRV in the top-level
   `average_hrv` field. Its `hrv` field is the 5-minute series
   ({interval, items, timestamp}) and has no "average" key. The old lookup read
   `hrv.average` whenever `hrv` was a dict, which it always is, so no HRV record
   was ever written for an Oura night.
2. `journal_context` looked for HRV/RHR between 00:00 and 24:00 of the target
   day. Both are stamped at bedtime, so a night that started at 23:30 belongs to
   the day before and the next morning's journal found nothing. Sleep itself
   already uses the "night that produced today" window (_sleep_for_date).

No network: `oura_client._get` is replaced with canned responses.
"""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

if "HEALTH_MCP_DB" not in os.environ:
    os.environ["HEALTH_MCP_DB"] = os.path.join(
        tempfile.mkdtemp(prefix="health-mcp-test-"), "test.duckdb")

import db  # noqa: E402
import oura_client  # noqa: E402
import vault_aware  # noqa: E402

HRV = "HKQuantityTypeIdentifierHeartRateVariabilitySDNN"
RHR = "HKQuantityTypeIdentifierRestingHeartRate"


def _sleep_doc(**extra):
    doc = {
        "bedtime_start": "2026-05-08T23:30:00-05:00",
        "bedtime_end": "2026-05-09T07:00:00-05:00",
        "deep_sleep_duration": 3600,
        "time_in_bed": 27000,
        "lowest_heart_rate": 52,
        # The v2 series: no "average" key.
        "hrv": {"interval": 300.0, "items": [38.0, 44.0, 46.0],
                "timestamp": "2026-05-08T23:30:00.000-05:00"},
    }
    doc.update(extra)
    return doc


def _hrv_records(monkeypatch, sleep_doc):
    def fake_get(path, params=None):
        return {"data": [sleep_doc]} if path == "/sleep" else {"data": []}
    monkeypatch.setattr(oura_client, "_get", fake_get)
    items = list(oura_client.fetch_range(date(2026, 5, 8), date(2026, 5, 9)))
    return [i for i in items if i.get("_kind") == "record" and i.get("type") == HRV]


def test_oura_v2_sleep_document_yields_hrv(monkeypatch):
    recs = _hrv_records(monkeypatch, _sleep_doc(average_hrv=43))
    assert [r["value"] for r in recs] == [43.0]


def test_oura_hrv_dict_with_average_still_read(monkeypatch):
    # An older/alternate shape that does carry hrv.average keeps working.
    recs = _hrv_records(monkeypatch, _sleep_doc(hrv={"average": 51}))
    assert [r["value"] for r in recs] == [51.0]


def test_oura_night_without_hrv_yields_no_record(monkeypatch):
    assert _hrv_records(monkeypatch, _sleep_doc()) == []


@pytest.fixture()
def empty_db():
    with db.connect() as con:
        for table in ("records", "workouts", "sleep", "imports"):
            con.execute(f"DELETE FROM {table}")
    yield


def _insert(con, typ, unit, ts, value):
    con.execute(
        "INSERT INTO records (type, source_name, unit, start_date, end_date, value, value_str) "
        "VALUES (?, 'Oura', ?, ?, ?, ?, NULL)",
        (typ, unit, ts, ts, value),
    )


def test_journal_context_reads_hrv_of_a_night_that_began_before_midnight(empty_db):
    with db.connect() as con:
        _insert(con, HRV, "ms", datetime(2026, 5, 8, 23, 30), 42.0)
        _insert(con, RHR, "count/min", datetime(2026, 5, 8, 23, 30), 53.0)
        # Tonight's bedtime belongs to tomorrow's entry, not today's.
        _insert(con, HRV, "ms", datetime(2026, 5, 9, 23, 10), 90.0)
    with db.connect(read_only=True) as con:
        ctx = vault_aware.journal_context(con, date(2026, 5, 9))
    assert ctx["hrv_ms"] == 42.0
    assert ctx["rhr_bpm"] == 53.0


def test_journal_context_reads_hrv_of_a_night_that_began_after_midnight(empty_db):
    with db.connect() as con:
        _insert(con, HRV, "ms", datetime(2026, 5, 9, 0, 45), 47.0)
    with db.connect(read_only=True) as con:
        ctx = vault_aware.journal_context(con, date(2026, 5, 9))
    assert ctx["hrv_ms"] == 47.0
