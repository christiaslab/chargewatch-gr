"""Offline end-to-end DuckLake tests using a local catalog and real fixture payloads."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from chargewatch_lake.bronze import LocalRawStore, bronze_status, load_day
from chargewatch_lake.catalog import (
    DYNAMIC_TABLE,
    MANIFEST_TABLE,
    STATIC_TABLE,
    connect_ducklake,
    init_bronze_schema,
)
from chargewatch_lake.cli import main as cli_main
from chargewatch_lake.extract import BronzeExtractError
from chargewatch_raw.layout import MalformedObjectNameError, RawObject

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"


def _zip_fixture(name: str) -> bytes:
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode("utf-8-sig"))
    return buf.getvalue()


def _write_raw(raw_root: Path, obj_name: str, payload: bytes) -> None:
    target = raw_root / obj_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


def test_ducklake_end_to_end_idempotency_and_partial_day_reload(tmp_path):
    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"
    day = date(2026, 12, 6)

    dyn_bytes = _zip_fixture("dynamic.json")
    sta_bytes = _zip_fixture("static.json")

    sta_obj = RawObject(feed="static", slot=datetime(2026, 12, 6, 3, 0, tzinfo=UTC))
    dyn_obj_1 = RawObject(feed="dynamic", slot=datetime(2026, 12, 6, 6, 0, tzinfo=UTC))
    _write_raw(raw_root, sta_obj.name, sta_bytes)
    _write_raw(raw_root, dyn_obj_1.name, dyn_bytes)
    # Smoke object must be skipped cleanly.
    _write_raw(raw_root, "raw/smoke/GR.IDRO.dynamic.data.latest.json.zip", b"not-a-slot")

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog_file), str(lake_dir))
    try:
        init_bronze_schema(con)
        init_bronze_schema(con)  # idempotent DDL

        sta_res = load_day(con, store, "static", day)
        dyn_res = load_day(con, store, "dynamic", day)
        assert sta_res.status == "loaded"
        assert sta_res.objects_processed == 1
        assert sta_res.rows_written > 0
        assert dyn_res.status == "loaded"
        assert dyn_res.objects_processed == 1
        assert dyn_res.rows_written > 0

        # Parquet files actually landed in Hive-partitioned directories.
        parquet_files = list(lake_dir.rglob("*.parquet"))
        assert len(parquet_files) >= 3
        assert any("dt=2026-12-06" in str(p) for p in parquet_files)

        # Row counts match ingest_manifest.
        dyn_count = con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0]
        sta_count = con.execute(f"SELECT COUNT(*) FROM {STATIC_TABLE}").fetchone()[0]
        manifest_dyn = con.execute(
            f"SELECT SUM(row_count) FROM {MANIFEST_TABLE} WHERE feed = 'dynamic'"
        ).fetchone()[0]
        assert dyn_count == dyn_res.rows_written == manifest_dyn
        assert sta_count == sta_res.rows_written

        # Re-running without --force skips cleanly with zero duplicate rows.
        dyn_skip = load_day(con, store, "dynamic", day)
        assert dyn_skip.status == "skipped_up_to_date"
        assert dyn_skip.rows_written == 0
        assert con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0] == dyn_count

        # Re-running with force=True atomically replaces the day without duplicating rows.
        dyn_force = load_day(con, store, "dynamic", day, force=True)
        assert dyn_force.status == "loaded"
        assert dyn_force.rows_written == dyn_count
        assert con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0] == dyn_count

        # Partial-day reload: adding a second 10-minute slot reloads automatically.
        dyn_obj_2 = RawObject(feed="dynamic", slot=datetime(2026, 12, 6, 6, 10, tzinfo=UTC))
        _write_raw(raw_root, dyn_obj_2.name, dyn_bytes)
        dyn_reload = load_day(con, store, "dynamic", day)
        assert dyn_reload.status == "loaded"
        assert dyn_reload.objects_processed == 2
        assert dyn_reload.rows_written == dyn_count * 2
        assert con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0] == dyn_count * 2
        distinct_slots = con.execute(
            f"SELECT COUNT(DISTINCT slot_utc) FROM {DYNAMIC_TABLE} WHERE dt = ?", [day]
        ).fetchone()[0]
        assert distinct_slots == 2

        status_rows = bronze_status(con, days=7)
        assert len(status_rows) == 2
        by_feed = {row["feed"]: row for row in status_rows}
        assert by_feed["dynamic"]["object_count"] == 2
        assert by_feed["dynamic"]["total_rows"] == dyn_count * 2
        assert by_feed["static"]["object_count"] == 1
    finally:
        con.close()


def test_multi_day_isolation_and_empty_day_skip(tmp_path):
    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"
    dyn_bytes = _zip_fixture("dynamic.json")

    day1 = date(2026, 12, 6)
    day2 = date(2026, 12, 7)
    obj1 = RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC))
    obj2 = RawObject("dynamic", datetime(2026, 12, 7, 6, 0, tzinfo=UTC))
    _write_raw(raw_root, obj1.name, dyn_bytes)
    _write_raw(raw_root, obj2.name, dyn_bytes)

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog_file), str(lake_dir))
    try:
        init_bronze_schema(con)
        res1 = load_day(con, store, "dynamic", day1)
        res2 = load_day(con, store, "dynamic", day2)
        empty = load_day(con, store, "dynamic", date(2026, 12, 8))
        assert empty.status == "skipped_empty"

        # Force reload day 1 must not alter day 2.
        load_day(con, store, "dynamic", day1, force=True)
        day2_count = con.execute(
            f"SELECT COUNT(*) FROM {DYNAMIC_TABLE} WHERE dt = ?", [day2]
        ).fetchone()[0]
        assert day2_count == res2.rows_written
        total = con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0]
        assert total == res1.rows_written + res2.rows_written
    finally:
        con.close()


def test_malformed_object_and_corrupt_zip_do_not_corrupt_existing_day(tmp_path):
    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"
    day = date(2026, 12, 6)
    dyn_bytes = _zip_fixture("dynamic.json")

    good_obj = RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC))
    _write_raw(raw_root, good_obj.name, dyn_bytes)

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog_file), str(lake_dir))
    try:
        init_bronze_schema(con)
        first = load_day(con, store, "dynamic", day)

        # Malformed name under raw/dynamic/ raises before any catalog mutation.
        bad_name = "raw/dynamic/dt=2026-12-06/not-a-valid-slot.json.zip"
        _write_raw(raw_root, bad_name, b"junk")
        with pytest.raises(MalformedObjectNameError):
            load_day(con, store, "dynamic", day)
        assert (
            con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0] == first.rows_written
        )
        (raw_root / bad_name).unlink()

        # Corrupt zip on a second valid slot aborts before DuckLake transaction commits
        # and cleans up temporary staging tables on the shared connection.
        corrupt_obj = RawObject("dynamic", datetime(2026, 12, 6, 6, 10, tzinfo=UTC))
        _write_raw(raw_root, corrupt_obj.name, b"corrupt zip bytes")
        with pytest.raises(BronzeExtractError):
            load_day(con, store, "dynamic", day)
        assert (
            con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE}").fetchone()[0] == first.rows_written
        )
        temp_tables = {
            row[0]
            for row in con.execute(
                "SELECT table_name FROM duckdb_tables() WHERE temporary = true"
            ).fetchall()
        }
        assert "_stage_rows" not in temp_tables
        assert "_stage_manifest" not in temp_tables
    finally:
        con.close()


def test_load_day_refuses_shrinkage_unless_forced_and_status_respects_distinct_days(tmp_path):
    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"
    dyn_bytes = _zip_fixture("dynamic.json")

    day1 = date(2026, 12, 6)
    day2 = date(2026, 12, 7)
    slot_a = RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC))
    slot_b = RawObject("dynamic", datetime(2026, 12, 6, 6, 10, tzinfo=UTC))
    slot_c = RawObject("dynamic", datetime(2026, 12, 7, 6, 0, tzinfo=UTC))
    _write_raw(raw_root, slot_a.name, dyn_bytes)
    _write_raw(raw_root, slot_b.name, dyn_bytes)
    _write_raw(raw_root, slot_c.name, dyn_bytes)

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog_file), str(lake_dir))
    try:
        init_bronze_schema(con)
        full = load_day(con, store, "dynamic", day1)
        load_day(con, store, "dynamic", day2)
        assert full.objects_processed == 2

        # Removing one slot from raw_store must not silently shrink day1 without --force.
        (raw_root / slot_b.name).unlink()
        with pytest.raises(ValueError, match="Refusing to shrink"):
            load_day(con, store, "dynamic", day1)
        assert (
            con.execute(f"SELECT COUNT(*) FROM {DYNAMIC_TABLE} WHERE dt = ?", [day1]).fetchone()[0]
            == full.rows_written
        )

        # Explicit force=True replaces the partition cleanly.
        forced = load_day(con, store, "dynamic", day1, force=True)
        assert forced.status == "loaded"
        assert forced.objects_processed == 1

        # bronze_status(days=1) returns only 1 distinct date even when each day has 1 feed.
        one_day = bronze_status(con, days=1)
        assert {entry["day"] for entry in one_day} == {"2026-12-07"}
    finally:
        con.close()


def test_cli_init_load_and_status(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"

    _write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 6, 3, 0, tzinfo=UTC)).name,
        _zip_fixture("static.json"),
    )
    _write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC)).name,
        _zip_fixture("dynamic.json"),
    )

    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(catalog_file))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(lake_dir))
    monkeypatch.delenv("CHARGEWATCH_NEON_CATALOG_URL", raising=False)
    monkeypatch.delenv("CHARGEWATCH_NEON_SECRET_RESOURCE", raising=False)

    assert cli_main(["init"]) == 0
    init_out = json.loads(capsys.readouterr().out.strip())
    assert init_out == {"event": "bronze_init", "status": "ok"}

    assert cli_main(["load", "--day", "2026-12-06", "--raw-dir", str(raw_root)]) == 0
    load_lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [line["feed"] for line in load_lines] == ["static", "dynamic"]
    assert all(line["status"] == "loaded" for line in load_lines)

    assert cli_main(["status", "--days", "7"]) == 0
    status_out = json.loads(capsys.readouterr().out.strip())
    assert status_out["event"] == "bronze_status"
    assert len(status_out["entries"]) == 2


def test_cli_accepts_relative_yesterday_and_today(tmp_path, monkeypatch, capsys):
    from datetime import timedelta

    raw_root = tmp_path / "raw_store"
    lake_dir = tmp_path / "lake"
    catalog_file = tmp_path / "catalog.ducklake"

    fixed_now = datetime(2026, 12, 16, 1, 5, tzinfo=UTC)
    expected_yesterday = fixed_now.date() - timedelta(days=1)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_now if tz is None else fixed_now.astimezone(tz)

    _write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 15, 3, 0, tzinfo=UTC)).name,
        _zip_fixture("static.json"),
    )

    monkeypatch.setattr("chargewatch_lake.cli.datetime", FixedDatetime)
    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(catalog_file))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(lake_dir))
    monkeypatch.delenv("CHARGEWATCH_NEON_CATALOG_URL", raising=False)
    monkeypatch.delenv("CHARGEWATCH_NEON_SECRET_RESOURCE", raising=False)

    assert (
        cli_main(["load", "--day", "yesterday", "--feed", "static", "--raw-dir", str(raw_root)])
        == 0
    )
    out = json.loads(capsys.readouterr().out.strip())
    assert out["day"] == expected_yesterday.isoformat()
    assert out["status"] == "loaded"

    assert cli_main(["load", "--day", "today", "--feed", "static", "--raw-dir", str(raw_root)]) == 0
    today_out = json.loads(capsys.readouterr().out.strip())
    assert today_out["day"] == fixed_now.date().isoformat()
    assert today_out["status"] == "skipped_empty"

    with pytest.raises(SystemExit) as exc_info:
        cli_main(["load", "--day", "not-a-date", "--raw-dir", str(raw_root)])
    assert exc_info.value.code == 2
