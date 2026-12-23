"""The daily run repairs what an earlier run missed, and touches nothing that is up to date."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta

import pytest
from _helpers import write_raw, zip_json

from chargewatch_lake import cli, daily, silver
from chargewatch_lake.catalog import (
    MANIFEST_TABLE,
    QUARANTINE_RUNS_TABLE,
    SILVER_RUNS_TABLE,
    attach_gold,
    connect_ducklake,
)
from chargewatch_raw.layout import RawObject

DAYS = [date(2026, 12, day) for day in (7, 8, 9, 10, 11)]
DAY7, DAY8, DAY9, DAY10, DAY11 = DAYS
GOLD_DAYS = "gold_db.gold.days"


class Lake:
    """A local lake with raw files, on which each run is a separate command."""

    def __init__(self, tmp_path, monkeypatch, capsys):
        self.root, self.monkeypatch, self.capsys = tmp_path, monkeypatch, capsys
        self.catalog = str(tmp_path / "catalog.ducklake")
        evse = {"uid": "E1", "status": "AVAILABLE", "connectors": []}
        location = {"id": "L1", "party_id": "AAA", "publish": True, "evses": [evse]}
        self.payload = zip_json({"Locations": [location]})
        monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", self.catalog)
        monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(tmp_path / "lake"))

    def write_late_file(self, day: date) -> None:
        """A dynamic file at noon that arrives after the day was built."""
        slot = datetime.combine(day, time(12), UTC)
        write_raw(self.root / "raw", RawObject("dynamic", slot).name, self.payload)

    def write_raw_day(self, day: date) -> None:
        """One charge point, seen in the first and in the last slot of the day."""
        midnight = datetime.combine(day, time(), UTC)
        write_raw(self.root / "raw", RawObject("static", midnight).name, self.payload)
        for minutes in (0, 1430):
            slot = midnight + timedelta(minutes=minutes)
            write_raw(self.root / "raw", RawObject("dynamic", slot).name, self.payload)

    def run(self, last_day: date, *, days: int = 3) -> tuple[int, list[dict], dict]:
        """Run the command on the day after ``last_day``: exit code, step lines and last line."""
        self.monkeypatch.setattr(cli, "_today", lambda: last_day + timedelta(days=1))
        raw_dir = str(self.root / "raw")
        code = cli.main(["daily", "--days", str(days), "--raw-dir", raw_dir])
        shown = self.capsys.readouterr()
        *steps, last = [json.loads(line) for line in shown.out.splitlines()]
        assert last["event"] == "daily_run"
        return code, steps + [json.loads(line) for line in shown.err.splitlines()], last

    def query(self, sql: str) -> list[tuple]:
        con = connect_ducklake(self.catalog, str(self.root / "lake"))
        try:
            attach_gold(con, self.catalog)
            return con.execute(sql).fetchall()
        finally:
            con.close()

    def gold(self) -> dict[date, bool]:
        """The days in Gold with their final mark, after checking that Gold equals Silver."""
        columns = "dt, status, is_final, archive_slot_count"
        in_gold = self.query(f"SELECT {columns} FROM {GOLD_DAYS} ORDER BY dt")
        assert in_gold == self.query(f"SELECT {columns} FROM {SILVER_RUNS_TABLE} ORDER BY dt")
        rows = self.query("SELECT dt, is_final FROM gold_db.gold.daily_evse_uptime ORDER BY dt")
        assert rows == [(row[0], row[2]) for row in in_gold if row[1] == "built"]
        return dict(rows)


@pytest.fixture
def lake(tmp_path, monkeypatch, capsys):
    made = Lake(tmp_path, monkeypatch, capsys)
    for day in DAYS:
        made.write_raw_day(day)
    return made


def _done(steps: list[dict], event: str) -> list[str]:
    return [step["day"][-2:] for step in steps if step["event"] == event]


def _fail_on(monkeypatch, name: str, *days: date) -> None:
    """Make one step fail on the given days."""
    real = getattr(daily, name)

    def failing(*args, **kwargs):
        if set(days) & set(args):
            raise RuntimeError("lost connection")
        return real(*args, **kwargs)

    monkeypatch.setattr(daily, name, failing)


def test_a_day_that_gold_missed_is_written_by_the_next_run(lake, monkeypatch):
    lake.run(DAY8)
    with monkeypatch.context() as patch:
        _fail_on(patch, "build_gold", *DAYS)
        code, _, last = lake.run(DAY9)
    assert (code, last["missing"]) == (1, ["2026-12-09"])
    code, _, last = lake.run(DAY10)
    # The day before the first and the day after the last were never loaded.
    assert (code, last["failed"]) == (0, {})
    assert lake.gold() == {DAY7: False, DAY8: True, DAY9: True, DAY10: False}


def test_a_missed_run_is_made_up_by_the_next_one(lake):
    lake.run(DAY8)
    code, _, last = lake.run(DAY10)
    assert (code, last["missing"]) == (0, [])
    assert last["provisional"] == ["2026-12-07", "2026-12-10"]
    lake.run(DAY11)
    assert lake.gold() == {DAY7: False, DAY8: True, DAY9: True, DAY10: True, DAY11: False}


def test_a_second_run_writes_nothing(lake):
    tables = (MANIFEST_TABLE, QUARANTINE_RUNS_TABLE, SILVER_RUNS_TABLE, GOLD_DAYS)
    _, steps, last = lake.run(DAY10)
    assert _done(steps, "bronze_load") == ["08", "08", "09", "09", "10", "10"]
    for event in ("m3_validate", "silver_build", "gold_build"):
        assert _done(steps, event) == ["08", "09", "10"]
    before = [lake.query(f"SELECT * FROM {table} ORDER BY ALL") for table in tables]
    assert lake.run(DAY10) == (0, [], last)
    assert [lake.query(f"SELECT * FROM {table} ORDER BY ALL") for table in tables] == before


def test_a_normal_run_builds_the_new_day_and_the_one_before(lake):
    lake.run(DAY10)
    _, steps, _ = lake.run(DAY11, days=1)
    assert _done(steps, "bronze_load") == ["11", "11"]
    assert _done(steps, "m3_validate") == ["11"]
    assert _done(steps, "silver_build") == _done(steps, "gold_build") == ["10", "11"]


@pytest.mark.parametrize(
    ("name", "event"),
    [
        ("load_day", "bronze_load"),
        ("validate_day", "m3_validate"),
        ("build_silver_day", "silver_build"),
        ("build_gold", "gold_build"),
    ],
)
def test_a_failed_day_does_not_stop_the_others(lake, monkeypatch, name, event):
    with monkeypatch.context() as patch:
        _fail_on(patch, name, DAY9)
        code, steps, last = lake.run(DAY10)
    assert (code, last["missing"], last["failed"]) == (1, ["2026-12-09"], {"2026-12-09": event})
    assert [step["error"] for step in steps if step["day"] == "2026-12-09" and "error" in step] == [
        "RuntimeError: lost connection"
    ]
    assert _done(steps, "gold_build")[:2] == ["08", "10"]
    assert lake.run(DAY10)[0] == 0
    assert lake.gold() == {DAY8: False, DAY9: True, DAY10: False}


def test_a_failed_load_leaves_a_finished_day_as_it_is(lake, monkeypatch):
    lake.run(DAY10)
    _fail_on(monkeypatch, "load_day", DAY9)
    code, _, last = lake.run(DAY10)
    assert (code, last["missing"], last["failed"]) == (1, [], {"2026-12-09": "bronze_load"})
    assert lake.gold()[DAY9] is True


@pytest.mark.parametrize("days", [1, 5])
def test_a_finished_day_that_is_not_built_again_loses_its_final_mark(lake, monkeypatch, days):
    lake.run(DAY10, days=4)
    assert lake.gold()[DAY9] is True
    lake.write_late_file(DAY9)
    with monkeypatch.context() as patch:
        _fail_on(patch, "build_silver_day", DAY9)
        code, _, last = lake.run(DAY11, days=5)
    assert (code, last["failed"]) == (1, {"2026-12-09": "silver_build"})
    assert lake.gold()[DAY9] is False
    # With a window of one day it is never built again, and every run says so.
    code, _, last = lake.run(DAY11, days=days)
    assert (code, "2026-12-09" in last["provisional"]) == (0, days == 1)


def test_a_late_file_on_the_first_day_of_the_window_rebuilds_the_day_before(lake):
    lake.run(DAY11, days=5)
    lake.write_late_file(DAY10)
    _, steps, _ = lake.run(DAY11, days=2)
    assert _done(steps, "silver_build") == ["09", "10", "11"]


def test_days_that_left_the_window_are_still_reported(lake):
    lake.run(DAY7, days=1)
    code, _, last = lake.run(DAY11, days=2)
    assert (code, last["missing"]) == (0, ["2026-12-08", "2026-12-09"])
    assert last["provisional"] == ["2026-12-07", "2026-12-10", "2026-12-11"]


def test_a_run_without_the_newest_day_fails(lake):
    empty = DAY11 + timedelta(days=1)
    code, steps, last = lake.run(empty)
    assert (code, last["missing"], last["failed"]) == (1, ["2026-12-12"], {})
    assert "12" not in _done(steps, "bronze_load")
    lake.write_raw_day(empty)
    code, _, last = lake.run(empty)
    assert (code, last["missing"]) == (0, [])


def test_a_day_loaded_too_early_is_loaded_again_and_becomes_final(lake):
    lake.run(DAY10)
    con = connect_ducklake(lake.catalog, str(lake.root / "lake"))
    con.execute(
        f"UPDATE {MANIFEST_TABLE} SET ingested_at_utc = ? WHERE dt = ? AND feed = 'dynamic'",
        [datetime(2026, 12, 10, 0, 19, tzinfo=UTC), DAY9],
    )
    con.close()
    for command in ("validate", "silver", "gold"):
        assert cli.main([command, "--day", DAY9.isoformat()]) == 0
    lake.capsys.readouterr()
    assert lake.query(f"SELECT is_final FROM {GOLD_DAYS} WHERE dt = '2026-12-09'") == [(False,)]

    _, steps, _ = lake.run(DAY10)
    loaded = [(step["day"], step["feed"]) for step in steps if step["event"] == "bronze_load"]
    assert loaded == [("2026-12-09", "dynamic")]
    assert lake.gold()[DAY9] is True


def test_a_day_is_not_loaded_again_before_its_last_slots_are_safe(lake):
    today = datetime.now(UTC).date()
    lake.write_raw_day(today)
    assert _done(lake.run(today, days=1)[1], "bronze_load") == [f"{today:%d}"] * 2
    assert lake.run(today, days=1)[1] == []


def test_new_silver_rules_rebuild_the_window(lake, monkeypatch):
    lake.run(DAY10)
    newer = silver.SILVER_RULES + 1
    for module in (silver, daily):
        monkeypatch.setattr(module, "SILVER_RULES", newer)
    _, steps, last = lake.run(DAY10, days=1)
    assert {step["event"] for step in steps} == {"silver_build", "gold_build"}
    assert _done(steps, "silver_build") == _done(steps, "gold_build") == ["09", "10"]
    assert last["older_rules"] == ["2026-12-08"]
    assert lake.run(DAY10)[2]["older_rules"] == []


def test_a_day_that_no_longer_validates_is_not_final_in_gold(lake):
    lake.run(DAY11, days=5)
    assert lake.gold()[DAY9] is True
    for minutes in range(10, 80, 10):
        slot = datetime.combine(DAY9, time(), UTC) + timedelta(minutes=minutes)
        write_raw(lake.root / "raw", RawObject("dynamic", slot).name, b"not a zip")
    code, _, last = lake.run(DAY11, days=5)
    assert (code, last["failed"]) == (1, {"2026-12-09": "m3_validate"})
    # Its rows stay. The days beside it were built again without it.
    assert lake.gold() == dict.fromkeys(DAYS, False)


def test_silver_is_built_when_gold_cannot_be_reached(lake, monkeypatch):
    def lost(*_args):
        raise RuntimeError("Failed to attach the Gold database")

    with monkeypatch.context() as patch:
        patch.setattr(cli, "attach_gold", lost)
        with pytest.raises(RuntimeError, match="Failed to attach the Gold database"):
            lake.run(DAY10)
    lake.capsys.readouterr()
    assert len(lake.query(f"SELECT dt FROM {SILVER_RUNS_TABLE}")) == 3
    assert {step["event"] for step in lake.run(DAY10)[1]} == {"gold_build"}


def test_the_window_needs_at_least_one_day(lake):
    with pytest.raises(ValueError, match="days must be at least 1"):
        lake.run(DAY10, days=0)
