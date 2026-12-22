"""End-to-end DuckLake tests for Silver SCD-2 builds, M3 gate, real fixture, and CLI."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from _helpers import write_raw, zip_fixture, zip_json

from chargewatch_lake.bronze import LocalRawStore, load_day
from chargewatch_lake.catalog import (
    SILVER_DIM_TABLE,
    SILVER_INTERVALS_TABLE,
    SILVER_RUNS_TABLE,
    connect_ducklake,
    init_lake_schemas,
)
from chargewatch_lake.cli import main as cli_main
from chargewatch_lake.intervals import DAY_SECONDS
from chargewatch_lake.silver import SilverPrerequisiteError, build_silver_day
from chargewatch_lake.validate import validate_day
from chargewatch_raw.layout import RawObject


def test_silver_fails_closed_when_m3_validation_has_not_run(tmp_path):
    catalog = tmp_path / "catalog.ducklake"
    lake_dir = tmp_path / "lake"
    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        init_lake_schemas(con)
        with pytest.raises(SilverPrerequisiteError, match="M3 validation has not run"):
            build_silver_day(con, date(2026, 12, 17))
        assert con.execute(f"SELECT COUNT(*) FROM {SILVER_RUNS_TABLE}").fetchall()[0][0] == 0
    finally:
        con.close()


def test_real_fixture_end_to_end_silver_and_idempotency(tmp_path):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"
    day = date(2026, 12, 6)

    sta_bytes = zip_fixture("static.json")
    dyn_bytes = zip_fixture("dynamic.json")
    write_raw(
        raw_root, RawObject("static", datetime(2026, 12, 6, 3, 0, tzinfo=UTC)).name, sta_bytes
    )
    for minute_offset in (0, 10, 20):
        slot = datetime(2026, 12, 6, 6, 0, tzinfo=UTC) + timedelta(minutes=minute_offset)
        write_raw(raw_root, RawObject("dynamic", slot).name, dyn_bytes)

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        init_lake_schemas(con)
        load_day(con, store, "static", day)
        load_day(con, store, "dynamic", day)
        val_res = validate_day(con, day)

        first = build_silver_day(con, day)
        assert first.status == "built"
        assert first.archive_slot_count == 3
        assert first.active_charge_points == val_res.dynamic_published_charge_points
        assert first.published_charge_points == val_res.dynamic_published_charge_points
        assert first.bronze_matched_rows == 3 * val_res.dynamic_published_charge_points

        # Unpublished locations and dynamic-only orphan must never appear in Silver.
        silver_locs = {
            r[0]
            for r in con.execute(f"SELECT DISTINCT location_id FROM {SILVER_DIM_TABLE}").fetchall()
        }
        assert "GR-PPC-Scs32624-L" not in silver_locs
        assert "GR-NRG-S16" not in silver_locs
        assert "GR-LDL-S38393180" not in silver_locs

        # Shared uid across two published locations must remain two rows at grain (loc, uid).
        shared_count = con.execute(
            f"""
            SELECT COUNT(*) FROM {SILVER_DIM_TABLE}
            WHERE dt = ? AND evse_uid = 'GR-PPC-E0000001996-2'
            """,
            [day],
        ).fetchall()[0][0]
        assert shared_count == 2

        # The trimmed static fixture names no operator, so it comes from the dynamic feed.
        for table in (SILVER_DIM_TABLE, SILVER_INTERVALS_TABLE):
            parties = con.execute(f"SELECT DISTINCT party_id FROM {table}").fetchall()
            assert {row[0] for row in parties} == {"PPC", "NRG", "LDL", "JLT", "WAV"}

        # Every active charge point sums to exactly 86,400 seconds.
        bad_sums = con.execute(
            f"""
            SELECT location_id, evse_uid, SUM(duration_sec) AS total_sec
            FROM {SILVER_INTERVALS_TABLE}
            WHERE dt = ?
            GROUP BY location_id, evse_uid
            HAVING SUM(duration_sec) != {DAY_SECONDS}
            """,
            [day],
        ).fetchall()
        assert bad_sums == []

        # Repeat run is strictly idempotent with zero duplicate rows.
        second = build_silver_day(con, day)
        assert second.interval_rows == first.interval_rows
        assert second.published_charge_points == first.published_charge_points
        assert (
            con.execute(
                f"SELECT COUNT(*) FROM {SILVER_INTERVALS_TABLE} WHERE dt = ?", [day]
            ).fetchall()[0][0]
            == first.interval_rows
        )
        assert (
            con.execute(f"SELECT COUNT(*) FROM {SILVER_RUNS_TABLE} WHERE dt = ?", [day]).fetchall()[
                0
            ][0]
            == 1
        )
    finally:
        con.close()


def test_multi_day_carry_over_bulk_stamp_and_cli(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"
    day1 = date(2026, 12, 16)
    day2 = date(2026, 12, 17)

    static_payload = {
        "status": "ok",
        "Locations": [
            {
                "id": "LOC1",
                "country_code": "GR",
                "party_id": "LDL",
                "publish": True,
                "city": "Αθήνα",
                "coordinates": {"latitude": "37.9838", "longitude": "23.7275"},
                "energy_mix": {"is_green_energy": True},
                "evses": [
                    {
                        "uid": "E1",
                        "evse_id": "GR*LDL*E1",
                        "connectors": [
                            {"id": "1", "power_type": "DC", "max_electric_power": 50000}
                        ],
                    },
                    {
                        "uid": "E_STATIC_ONLY",
                        "evse_id": "GR*LDL*E2",
                        "connectors": [
                            {"id": "1", "power_type": "AC_3_PHASE", "max_electric_power": 22000}
                        ],
                    },
                ],
            }
        ],
    }

    def _dyn(status: str, last_updated: str) -> bytes:
        return zip_json(
            {
                "status": "ok",
                "Locations": [
                    {
                        "id": "LOC1",
                        "country_code": "GR",
                        "party_id": "LDL",
                        "evses": [
                            {
                                "uid": "E1",
                                "status": status,
                                "last_updated": last_updated,
                                "connectors": [{"id": "1"}],
                            }
                        ],
                    }
                ],
            }
        )

    # Day 1 ends at 23:50Z with AVAILABLE.
    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 16, 3, 0, tzinfo=UTC)).name,
        zip_json(static_payload),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 16, 23, 50, tzinfo=UTC)).name,
        _dyn("AVAILABLE", "2026-12-10T00:00:00Z"),
    )

    # Day 2 starts at 00:00Z AVAILABLE (carried in), flips to CHARGING at 00:10Z while
    # last_updated stays frozen (proving diffing ignores last_updated).
    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 17, 3, 0, tzinfo=UTC)).name,
        zip_json(static_payload),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 17, 0, 0, tzinfo=UTC)).name,
        _dyn("AVAILABLE", "2026-12-10T00:00:00Z"),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 17, 0, 10, tzinfo=UTC)).name,
        _dyn("CHARGING", "2026-12-10T00:00:00Z"),
    )

    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(catalog))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(lake_dir))

    # CLI silver fails closed before validate.
    assert cli_main(["silver", "--day", "2026-12-16"]) == 1
    err_payload = json.loads(capsys.readouterr().err)
    assert err_payload["status"] == "failed_prerequisite"

    for d_str in ("2026-12-16", "2026-12-17"):
        assert cli_main(["load", "--day", d_str, "--raw-dir", str(raw_root)]) == 0
        assert cli_main(["validate", "--day", d_str]) == 0
        assert cli_main(["silver", "--day", d_str]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    silver_day2 = [
        ln for ln in lines if ln["event"] == "silver_build" and ln["day"] == "2026-12-17"
    ]
    assert len(silver_day2) == 1
    assert silver_day2[0]["transition_count"] == 1

    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        day2_intervals = con.execute(
            f"""
            SELECT interval_kind, status, carried_in_from_prev_day, is_transition_in, prev_status
            FROM {SILVER_INTERVALS_TABLE}
            WHERE dt = ? AND evse_uid = 'E1'
            ORDER BY valid_from_utc
            """,
            [day2],
        ).fetchall()
        assert day2_intervals == [
            ("observed", "AVAILABLE", True, False, None),
            ("observed", "CHARGING", False, True, "AVAILABLE"),
            ("archive_gap", None, False, False, None),
        ]

        dim_rows = con.execute(
            f"""
            SELECT evse_uid, city_latin, elstat_region_code, power_class, max_power_kw,
                   power_band, has_renewable_energy_mix, in_dynamic_on_dt, stale_slot_share
            FROM {SILVER_DIM_TABLE}
            WHERE dt = ?
            ORDER BY evse_uid
            """,
            [day2],
        ).fetchall()
        assert dim_rows == [
            ("E1", "Athens", "EL30", "DC", 50.0, "22-50kW", True, True, 1.0),
            ("E_STATIC_ONLY", "Athens", "EL30", "AC", 22.0, "7.4-22kW", True, False, None),
        ]
        # day1 also exists cleanly.
        assert (
            con.execute(
                f"SELECT COUNT(*) FROM {SILVER_RUNS_TABLE} WHERE dt = ?", [day1]
            ).fetchall()[0][0]
            == 1
        )
    finally:
        con.close()
