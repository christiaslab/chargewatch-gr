"""Silver builds only from the Bronze data that was validated, file by file."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from _helpers import write_raw, zip_fixture, zip_json, zip_text

from chargewatch_lake import silver
from chargewatch_lake.bronze import LocalRawStore, load_day
from chargewatch_lake.catalog import (
    MANIFEST_TABLE,
    QUARANTINE_VIOLATIONS_TABLE,
    SILVER_INTERVALS_TABLE,
    SILVER_RUNS_TABLE,
    connect_ducklake,
    init_lake_schemas,
)
from chargewatch_lake.contracts import ContractViolationError
from chargewatch_lake.silver import SilverPrerequisiteError, build_silver_day
from chargewatch_lake.validate import MAX_FAILED_SNAPSHOTS, validate_day
from chargewatch_raw.layout import RawObject

DAY = date(2026, 12, 6)
START = datetime(2026, 12, 6, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    con = connect_ducklake(str(tmp_path / "catalog.ducklake"), str(tmp_path / "lake"))
    init_lake_schemas(con)
    yield con, tmp_path / "raw"
    con.close()


def _static() -> bytes:
    location = {"id": "L1", "party_id": "AAA", "publish": True}
    return zip_json({"Locations": [{**location, "evses": [{"uid": "E1", "connectors": []}]}]})


def _dynamic(status: str, *, evses_key: str = "evses") -> bytes:
    evses = [{"uid": "E1", "status": status, "connectors": []}]
    return zip_json({"Locations": [{"id": "L1", "party_id": "AAA", evses_key: evses}]})


def _write(raw_root, slots: dict[int, bytes], *, static: bytes | None = None) -> LocalRawStore:
    write_raw(raw_root, RawObject("static", START).name, static or _static())
    for minutes, payload in slots.items():
        slot = START + timedelta(minutes=minutes)
        write_raw(raw_root, RawObject("dynamic", slot).name, payload)
    return LocalRawStore(raw_root)


def _load(con, store) -> None:
    load_day(con, store, "static", DAY)
    load_day(con, store, "dynamic", DAY)


def test_silver_refuses_bronze_that_changed_after_validation(lake):
    con, raw_root = lake
    _load(con, _write(raw_root, {0: _dynamic("AVAILABLE")}))
    validate_day(con, DAY)
    _load(con, _write(raw_root, {10: _dynamic("OUTOFORDER")}))

    with pytest.raises(SilverPrerequisiteError, match="changed after it was validated"):
        build_silver_day(con, DAY)
    assert con.execute(f"SELECT COUNT(*) FROM {SILVER_RUNS_TABLE}").fetchall() == [(0,)]

    validate_day(con, DAY)
    assert build_silver_day(con, DAY).archive_slot_count == 2


def test_real_fixture_reload_needs_a_new_validation(lake):
    con, raw_root = lake
    store = _write(raw_root, {360: zip_fixture("dynamic.json")}, static=zip_fixture("static.json"))
    _load(con, store)
    validate_day(con, DAY)
    load_day(con, store, "dynamic", DAY, force=True)
    with pytest.raises(SilverPrerequisiteError, match="changed after it was validated"):
        build_silver_day(con, DAY)


def test_broken_snapshot_between_good_ones_is_counted_and_not_used(lake):
    con, raw_root = lake
    broken = _dynamic("OUTOFORDER", evses_key="EVSES")
    slots = {0: _dynamic("AVAILABLE"), 10: broken, 20: _dynamic("AVAILABLE")}
    _load(con, _write(raw_root, slots))

    assert validate_day(con, DAY).failed_slot_count == 1
    failed = con.execute(
        f"SELECT slot_utc, row_count, contract_error FROM {MANIFEST_TABLE} "
        "WHERE contract_status = 'failed'"
    ).fetchall()
    assert [(row[0], row[1]) for row in failed] == [(START + timedelta(minutes=10), 0)]
    assert "'evses' list" in failed[0][2]
    assert build_silver_day(con, DAY).archive_slot_count == 2


@pytest.mark.parametrize("extra", [0, 1])
def test_a_day_fails_only_above_the_limit_of_broken_snapshots(lake, extra):
    con, raw_root = lake
    slots = {0: _dynamic("AVAILABLE")}
    slots |= {10 * i: b"not a zip" for i in range(1, MAX_FAILED_SNAPSHOTS + 1 + extra)}
    _load(con, _write(raw_root, slots))
    if extra:
        with pytest.raises(ContractViolationError, match="7 dynamic snapshots failed"):
            validate_day(con, DAY)
    else:
        assert validate_day(con, DAY).failed_slot_count == MAX_FAILED_SNAPSHOTS


def test_broken_static_file_fails_the_day(lake):
    con, raw_root = lake
    broken = zip_json({"Locations": [{"id": "L1", "evses": []}]})
    _load(con, _write(raw_root, {0: _dynamic("AVAILABLE")}, static=broken))
    with pytest.raises(ContractViolationError, match="carrying 'publish'"):
        validate_day(con, DAY)


def test_day_loaded_before_the_file_check_is_loaded_again(lake):
    con, raw_root = lake
    store = _write(raw_root, {0: _dynamic("AVAILABLE")})
    _load(con, store)
    con.execute(f"UPDATE {MANIFEST_TABLE} SET contract_status = NULL")
    with pytest.raises(ContractViolationError, match="load it again"):
        validate_day(con, DAY)
    assert load_day(con, store, "dynamic", DAY).status == "loaded"
    assert load_day(con, store, "static", DAY).status == "loaded"
    assert validate_day(con, DAY).failed_slot_count == 0


def test_lower_case_status_is_reported_and_used(lake):
    con, raw_root = lake
    _load(con, _write(raw_root, {0: _dynamic("available")}))
    validate_day(con, DAY)
    build_silver_day(con, DAY)
    rules = con.execute(f"SELECT rule FROM {QUARANTINE_VIOLATIONS_TABLE}").fetchall()
    assert rules == [("status_format",)]
    observed = con.execute(
        f"SELECT status, uptime_bucket FROM {SILVER_INTERVALS_TABLE} "
        "WHERE interval_kind = 'observed'"
    ).fetchall()
    assert observed == [("AVAILABLE", "up")]


@pytest.mark.parametrize(
    "payload",
    [
        zip_json({"Locations": []}),
        _dynamic("\ud800"),
        zip_text('{"Locations": ' + "[" * 200_000 + "]" * 200_000 + "}"),
    ],
    ids=["no charge points", "lone surrogate", "nested too deeply"],
)
def test_unusual_broken_files_cost_only_their_own_slot(lake, payload):
    con, raw_root = lake
    _load(con, _write(raw_root, {0: _dynamic("AVAILABLE"), 10: payload}))
    assert validate_day(con, DAY).failed_slot_count == 1


def test_coordinate_too_large_for_a_float_does_not_stop_the_load(lake):
    con, raw_root = lake
    evses = [{"uid": "E1", "connectors": []}]
    coordinates = {"latitude": 10**400, "longitude": 23.7}
    location = {"id": "L1", "publish": True, "coordinates": coordinates, "evses": evses}
    static = zip_json({"Locations": [location]})
    _load(con, _write(raw_root, {0: _dynamic("AVAILABLE")}, static=static))
    assert validate_day(con, DAY).violation_count == 1  # incomplete_coords


def test_silver_stops_when_bronze_changes_during_the_build(lake, monkeypatch):
    con, raw_root = lake
    _load(con, _write(raw_root, {0: _dynamic("AVAILABLE")}))
    validate_day(con, DAY)
    stage = silver._stage_silver_inputs

    def reload_first(*args, **kwargs):
        _load(con, _write(raw_root, {10: _dynamic("OUTOFORDER")}))
        return stage(*args, **kwargs)

    monkeypatch.setattr(silver, "_stage_silver_inputs", reload_first)
    with pytest.raises(SilverPrerequisiteError, match="changed while"):
        build_silver_day(con, DAY)
    assert con.execute(f"SELECT COUNT(*) FROM {SILVER_RUNS_TABLE}").fetchall() == [(0,)]
