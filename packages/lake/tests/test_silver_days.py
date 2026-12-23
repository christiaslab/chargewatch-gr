"""Silver days agree with their neighbours, whatever order they are built in."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from _helpers import FIXTURES_DIR, write_raw, zip_fixture, zip_json, zip_text

from chargewatch_lake.bronze import LocalRawStore, load_day
from chargewatch_lake.catalog import (
    MANIFEST_TABLE,
    QUARANTINE_VIOLATIONS_TABLE,
    SILVER_DIM_TABLE,
    SILVER_INTERVALS_TABLE,
    SILVER_RUNS_TABLE,
    connect_ducklake,
    init_lake_schemas,
)
from chargewatch_lake.cli import main as cli_main
from chargewatch_lake.silver import SILVER_RULES, build_silver_day, stale_neighbours
from chargewatch_lake.validate import validate_day
from chargewatch_raw.layout import RawObject

DAY1 = date(2026, 12, 16)
DAY2 = date(2026, 12, 17)
DAY3 = date(2026, 12, 18)
MIDNIGHT = datetime(2026, 12, 17, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    con = connect_ducklake(str(tmp_path / "catalog.ducklake"), str(tmp_path / "lake"))
    init_lake_schemas(con)
    yield con, tmp_path / "raw"
    con.close()


def _static(*, publish: bool = True) -> bytes:
    evses = [{"uid": "E1", "connectors": []}]
    other = {"id": "L2", "party_id": "AAA", "publish": True, "evses": evses}
    location = {"id": "L1", "party_id": "AAA", "publish": publish, "evses": evses}
    return zip_json({"Locations": [location, other]})


def _dynamic(status: str, party: str = "AAA") -> bytes:
    evses = [{"uid": "E1", "status": status, "connectors": []}]
    locations = [{"id": loc, "party_id": party, "evses": evses} for loc in ("L1", "L2")]
    return zip_json({"Locations": locations})


def _write(raw_root, slots: dict[int, bytes], *, day1_static: bytes | None = None):
    """Write both static files and the given snapshots, in minutes from midnight."""
    for day_start, payload in (
        (MIDNIGHT - timedelta(days=1), day1_static or _static()),
        (MIDNIGHT, _static()),
    ):
        write_raw(raw_root, RawObject("static", day_start).name, payload)
    for minutes, payload in slots.items():
        slot = MIDNIGHT + timedelta(minutes=minutes)
        write_raw(raw_root, RawObject("dynamic", slot).name, payload)
    return LocalRawStore(raw_root)


def _load_and_validate(con, store, *days: date) -> None:
    for day in days:
        load_day(con, store, "static", day)
        load_day(con, store, "dynamic", day)
        validate_day(con, day)


def _build_with_neighbours(con, day: date) -> None:
    build_silver_day(con, day)
    for neighbour in stale_neighbours(con, day):
        build_silver_day(con, neighbour)


def _intervals(con, day: date | None = None, location: str = "L1") -> list[tuple]:
    return con.execute(
        f"""
        SELECT interval_kind, status, valid_from_utc, duration_sec, is_transition_in, party_id
        FROM {SILVER_INTERVALS_TABLE}
        WHERE location_id = ? AND (dt = ? OR ? IS NULL)
        ORDER BY valid_from_utc
        """,
        [location, day, day],
    ).fetchall()


@pytest.mark.parametrize("order", [(DAY1, DAY2), (DAY2, DAY1)])
def test_build_order_does_not_change_the_result(lake, order):
    con, raw_root = lake
    store = _write(raw_root, {-10: _dynamic("AVAILABLE"), 10: _dynamic("OUTOFORDER")})
    for day in order:
        _load_and_validate(con, store, day)
        _build_with_neighbours(con, day)
    seen = [row for row in _intervals(con) if row[0] == "observed"]
    ten_past = MIDNIGHT + timedelta(minutes=10)
    assert seen == [
        ("observed", "AVAILABLE", MIDNIGHT - timedelta(minutes=10), 600, False, "AAA"),
        ("observed", "AVAILABLE", MIDNIGHT, 600, False, "AAA"),
        ("observed", "OUTOFORDER", ten_past, 600, True, "AAA"),
    ]


def test_reloaded_neighbour_marks_a_day_for_rebuild(lake):
    con, raw_root = lake
    store = _write(raw_root, {-10: _dynamic("AVAILABLE"), 10: _dynamic("AVAILABLE")})
    _load_and_validate(con, store, DAY1, DAY2)
    for day in (DAY1, DAY2):
        build_silver_day(con, day)
    assert stale_neighbours(con, DAY1) == stale_neighbours(con, DAY2) == []

    load_day(con, store, "dynamic", DAY1, force=True)
    assert stale_neighbours(con, DAY2) == []  # DAY1 cannot be built until it is validated
    validate_day(con, DAY1)
    assert stale_neighbours(con, DAY1) == [DAY2]
    assert stale_neighbours(con, DAY2) == [DAY1]


def _finals(con) -> list[tuple]:
    return con.execute(f"SELECT dt, is_final FROM {SILVER_RUNS_TABLE} ORDER BY dt").fetchall()


def _three_days(raw_root) -> LocalRawStore:
    """Snapshots on DAY1, DAY2 and DAY3."""
    write_raw(raw_root, RawObject("static", MIDNIGHT + timedelta(days=1)).name, _static())
    minutes = (-20, 10, 1440)
    return _write(raw_root, {m: _dynamic("AVAILABLE") for m in minutes})


def test_day_is_final_once_it_and_both_neighbours_are_loaded(lake):
    con, raw_root = lake
    store = _three_days(raw_root)
    _load_and_validate(con, store, DAY1, DAY2)
    validate_day(con, DAY3)  # nothing loaded: valid, but it says nothing about DAY2
    assert build_silver_day(con, DAY2).is_final is False
    _load_and_validate(con, store, DAY3)
    _build_with_neighbours(con, DAY3)
    assert _finals(con) == [(DAY2, True), (DAY3, False)]


def test_day_loaded_before_it_ended_is_not_final(lake):
    con, raw_root = lake
    _load_and_validate(con, _three_days(raw_root), DAY1, DAY2)
    con.execute(
        f"UPDATE {MANIFEST_TABLE} SET ingested_at_utc = ? WHERE dt = ?",
        [MIDNIGHT + timedelta(hours=15), DAY2],
    )
    validate_day(con, DAY2)
    _load_and_validate(con, LocalRawStore(raw_root), DAY3)
    assert build_silver_day(con, DAY2).is_final is False


def test_day_that_no_longer_validates_changes_its_neighbour(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw"
    _three_days(raw_root)
    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(tmp_path / "catalog.ducklake"))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(tmp_path / "lake"))

    def run(command: str, day: date) -> int:
        extra = ["--raw-dir", str(raw_root)] if command == "load" else []
        return cli_main([command, "--day", day.isoformat(), *extra])

    for day in (DAY1, DAY2, DAY3):
        assert [run(command, day) for command in ("load", "validate", "silver")] == [0, 0, 0]
    for i in range(1, 8):
        slot = MIDNIGHT + timedelta(days=1, minutes=10 * i)
        write_raw(raw_root, RawObject("dynamic", slot).name, b"not a zip")
    capsys.readouterr()
    assert [run(command, DAY3) for command in ("load", "validate", "silver")] == [0, 1, 1]

    rebuilt = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (rebuilt["event"], rebuilt["day"]) == ("silver_rebuild", DAY2.isoformat())
    con = connect_ducklake(str(tmp_path / "catalog.ducklake"), str(tmp_path / "lake"))
    try:
        assert _finals(con) == [(DAY1, False), (DAY2, False), (DAY3, False)]
    finally:
        con.close()


def test_observation_of_a_day_when_the_point_was_unpublished_does_not_count(lake):
    con, raw_root = lake
    slots = {-10: _dynamic("AVAILABLE"), 10: _dynamic("OUTOFORDER")}
    store = _write(raw_root, slots, day1_static=_static(publish=False))
    _load_and_validate(con, store, DAY1, DAY2)
    build_silver_day(con, DAY2)
    assert _intervals(con, DAY2, "L1")[0][0] == "archive_gap"
    assert _intervals(con, DAY2, "L2")[0][:2] == ("observed", "AVAILABLE")


def test_operator_comes_from_the_static_file_and_a_mismatch_is_recorded(lake):
    con, raw_root = lake
    slots = {0: _dynamic("AVAILABLE"), 10: _dynamic("AVAILABLE", "BBB")}
    _load_and_validate(con, _write(raw_root, slots), DAY2)
    build_silver_day(con, DAY2)
    assert {row[5] for row in _intervals(con, DAY2)} == {"AAA"}
    found = con.execute(
        f"SELECT rule, location_id, party_id, observed_value, occurrence_count "
        f"FROM {QUARANTINE_VIOLATIONS_TABLE} ORDER BY location_id"
    ).fetchall()
    assert found == [
        ("operator_mismatch", "L1", "AAA", "BBB", 1),
        ("operator_mismatch", "L2", "AAA", "BBB", 1),
    ]


def test_real_fixture_covers_every_published_point_when_most_snapshots_miss_it(lake):
    con, raw_root = lake
    write_raw(raw_root, RawObject("static", MIDNIGHT).name, zip_fixture("static.json"))
    write_raw(raw_root, RawObject("dynamic", MIDNIGHT).name, zip_fixture("dynamic.json"))
    _load_and_validate(con, LocalRawStore(raw_root), DAY2)
    result = build_silver_day(con, DAY2)
    totals = con.execute(
        f"SELECT SUM(duration_sec) FROM {SILVER_INTERVALS_TABLE} GROUP BY location_id, evse_uid"
    ).fetchall()
    assert totals == [(86400,)] * result.published_charge_points


# When a figure of Silver changes on purpose, raise SILVER_RULES and set both values here.
SILVER_FINGERPRINT = (1, "2b732f572f9d37ac")


def test_a_changed_figure_needs_a_new_number_for_the_rules(lake):
    con, raw_root = lake
    midnight = datetime(2026, 12, 6, tzinfo=UTC)
    day = midnight.date()
    snapshot = (FIXTURES_DIR / "dynamic.json").read_text(encoding="utf-8")
    changed = snapshot.replace('"AVAILABLE"', '"BLOCKED"')
    days = [day + timedelta(days=offset) for offset in (-1, 0, 1)]
    for offset in (-1, 0, 1):
        slot = midnight + timedelta(days=offset)
        write_raw(raw_root, RawObject("static", slot).name, zip_fixture("static.json"))
    # The first and last ten minutes of the day depend on the days beside it. Between them are
    # changes of status and a gap in the archive.
    slots = {-10: changed, 10: snapshot, 20: changed, 60: snapshot, 1420: snapshot, 1440: changed}
    for minutes, text in slots.items():
        slot = midnight + timedelta(minutes=minutes)
        write_raw(raw_root, RawObject("dynamic", slot).name, zip_text(text))
    _load_and_validate(con, LocalRawStore(raw_root), *days)
    build_silver_day(con, day)
    rows = [
        con.execute(f"SELECT CAST(t AS VARCHAR) FROM {table} t ORDER BY ALL").fetchall()
        for table in (SILVER_INTERVALS_TABLE, SILVER_DIM_TABLE)
    ]
    digest = hashlib.sha256(repr(rows).encode()).hexdigest()[:16]
    assert (SILVER_RULES, digest) == SILVER_FINGERPRINT


def test_cli_rebuilds_the_previous_day(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw"
    _write(raw_root, {-10: _dynamic("AVAILABLE"), 10: _dynamic("AVAILABLE")})
    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(tmp_path / "catalog.ducklake"))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(tmp_path / "lake"))
    for day in (DAY1.isoformat(), DAY2.isoformat()):
        assert cli_main(["load", "--day", day, "--raw-dir", str(raw_root)]) == 0
        assert cli_main(["validate", "--day", day]) == 0
        assert cli_main(["silver", "--day", day]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    built = [(ln["event"], ln["day"]) for ln in lines if ln["event"].startswith("silver")]
    assert built == [
        ("silver_build", DAY1.isoformat()),
        ("silver_build", DAY2.isoformat()),
        ("silver_rebuild", DAY1.isoformat()),
    ]
