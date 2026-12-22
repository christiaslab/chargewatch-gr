"""End-to-end DuckLake tests for M3 contracts, quarantine tables, and dashboard parity."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, date, datetime, timedelta

import pytest
from _helpers import REPO_ROOT, write_raw, zip_fixture, zip_json

from chargewatch_lake.bronze import LocalRawStore, load_day
from chargewatch_lake.catalog import (
    DYNAMIC_TABLE,
    QUARANTINE_RUNS_TABLE,
    QUARANTINE_UNMATCHED_TABLE,
    QUARANTINE_VIOLATIONS_TABLE,
    STATIC_LOCATIONS_TABLE,
    connect_ducklake,
    init_lake_schemas,
)
from chargewatch_lake.cli import main as cli_main
from chargewatch_lake.contracts import ContractViolationError, DisjointFeedsContractError
from chargewatch_lake.validate import MAX_FAILED_SNAPSHOTS, validate_day
from chargewatch_raw.layout import RawObject


def _load_dashboard_snapshot_module():
    module_name = "_dashboard_snapshot_parity"
    spec = importlib.util.spec_from_file_location(
        module_name, REPO_ROOT / "dashboard" / "snapshot.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def test_real_fixture_m3_parity_with_dashboard_snapshot(tmp_path):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"
    day = date(2026, 12, 6)

    sta_bytes = zip_fixture("static.json")
    dyn_bytes = zip_fixture("dynamic.json")
    write_raw(
        raw_root, RawObject("static", datetime(2026, 12, 6, 3, 0, tzinfo=UTC)).name, sta_bytes
    )
    write_raw(
        raw_root, RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC)).name, dyn_bytes
    )

    dash_snapshot = _load_dashboard_snapshot_module()
    dash_static = dash_snapshot.read_static(sta_bytes)
    dash_snap = dash_snapshot.read_snapshot(dyn_bytes, dash_static)
    dash_points = {(p.location_id, p.evse_uid) for p in dash_snap.points}

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        init_lake_schemas(con)
        load_day(con, store, "static", day)
        load_day(con, store, "dynamic", day)

        res = validate_day(con, day)
        assert res.status == "passed_with_quarantine"
        assert res.static_unpublished_locations == dash_snap.unpublished_locations == 2
        assert res.static_publish_conflicts == 0
        assert res.violation_count == 0
        assert res.static_only_count == 0
        assert res.dynamic_only_count > 0

        # Published matched + dynamic_only quarantined equals dashboard Snapshot.points exactly.
        assert res.dynamic_published_charge_points + res.dynamic_only_count == len(dash_points)

        matched_points = set(
            con.execute(
                f"""
                SELECT DISTINCT d.location_id, d.evse_uid
                FROM {DYNAMIC_TABLE} d
                INNER JOIN {STATIC_LOCATIONS_TABLE} l
                    ON d.location_id = l.location_id AND d.dt = l.dt
                WHERE d.dt = ? AND l.publish IS NOT FALSE
                """,
                [day],
            ).fetchall()
        )
        unmatched_rows = con.execute(
            f"""
            SELECT side, reason, location_id, evse_uid, slot_count
            FROM {QUARANTINE_UNMATCHED_TABLE}
            WHERE dt = ?
            """,
            [day],
        ).fetchall()
        assert all(
            r[0] == "dynamic_only" and r[1] == "dynamic_only_location" for r in unmatched_rows
        )
        assert {r[2] for r in unmatched_rows} == {"GR-LDL-S38393180"}

        quarantined_points = {(r[2], r[3]) for r in unmatched_rows}
        assert matched_points | quarantined_points == dash_points
        assert matched_points.isdisjoint(quarantined_points)

        # Shared uids remain separate at (location_id, evse_uid) grain.
        shared_ppc = {loc for loc, uid in matched_points if uid == "GR-PPC-E0000001996-2"}
        assert len(shared_ppc) >= 2
        shared_974 = {loc for loc, uid in matched_points if uid == "974"}
        assert len(shared_974) >= 2
    finally:
        con.close()


def test_publish_parity_zero_evse_conflicts_and_quarantine_idempotency(tmp_path):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"
    day = date(2026, 12, 10)

    static_payload = {
        "Locations": [
            {
                "id": "LOC-PUB",
                "party_id": "PPC",
                "publish": True,
                "coordinates": {"latitude": 37.98, "longitude": 23.72},
                "evses": [
                    {
                        "uid": "E-OK",
                        "connectors": [{"id": "1", "power_type": "DC", "max_voltage": 400}],
                    },
                    {
                        "uid": "E-STA-ONLY",
                        "connectors": [{"id": "1", "power_type": "BAD_PWR", "max_voltage": -1}],
                    },
                ],
            },
            {
                "id": "LOC-ZERO-UNPUB",
                "party_id": "NRG",
                "publish": False,
                "evses": [],
            },
            {
                "id": "LOC-ZERO-PUB",
                "party_id": "NRG",
                "publish": True,
                "coordinates": {"latitude": 50.0, "longitude": 10.0},
                "evses": [],
            },
            {
                "id": "LOC-CONFLICT",
                "party_id": "HEC",
                "publish": True,
                "evses": [{"uid": "E-C1", "connectors": []}],
            },
            {
                "id": "LOC-CONFLICT",
                "party_id": "HEC",
                "publish": False,
                "evses": [{"uid": "E-C1", "connectors": []}],
            },
        ]
    }
    dynamic_payload = {
        "Locations": [
            {
                "id": "LOC-PUB",
                "party_id": "PPC",
                "evses": [
                    {"uid": "E-OK", "status": "AVAILABLE", "connectors": [{"id": "1"}]},
                    {"uid": "E-DYN-ONLY", "status": "MYSTERY_STATE", "connectors": [{"id": "1"}]},
                ],
            },
            {
                "id": "LOC-ZERO-UNPUB",
                "party_id": "NRG",
                "evses": [{"uid": "E-HIDDEN", "status": "AVAILABLE", "connectors": []}],
            },
            {
                "id": "LOC-CONFLICT",
                "party_id": "HEC",
                "evses": [{"uid": "E-C1", "status": "AVAILABLE", "connectors": []}],
            },
            {
                "id": "LOC-ORPHAN",
                "party_id": "LDL",
                "evses": [{"uid": "E-ORPH", "status": "CHARGING", "connectors": []}],
            },
        ]
    }

    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 10, 3, 0, tzinfo=UTC)).name,
        zip_json(static_payload),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 10, 6, 0, tzinfo=UTC)).name,
        zip_json(dynamic_payload),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 10, 6, 10, tzinfo=UTC)).name,
        zip_json(dynamic_payload),
    )

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        init_lake_schemas(con)
        load_day(con, store, "static", day)
        load_day(con, store, "dynamic", day)

        first = validate_day(con, day)
        second = validate_day(con, day)
        assert first.status == second.status == "passed_with_quarantine"
        assert first.static_locations_total == 4
        assert first.static_unpublished_locations == 2  # LOC-ZERO-UNPUB + LOC-CONFLICT
        assert first.static_publish_conflicts == 1
        assert first.dynamic_published_charge_points == 1  # (LOC-PUB, E-OK)
        assert first.dynamic_only_count == 2  # E-DYN-ONLY + LOC-ORPHAN/E-ORPH
        assert first.static_only_count == 2  # E-STA-ONLY + LOC-ZERO-PUB

        unmatched = con.execute(
            f"""
            SELECT side, reason, location_id, evse_uid, slot_count
            FROM {QUARANTINE_UNMATCHED_TABLE}
            WHERE dt = ?
            ORDER BY side, reason, location_id, evse_uid
            """,
            [day],
        ).fetchall()
        assert unmatched == [
            ("dynamic_only", "dynamic_only_evse", "LOC-PUB", "E-DYN-ONLY", 2),
            ("dynamic_only", "dynamic_only_location", "LOC-ORPHAN", "E-ORPH", 2),
            ("static_only", "static_only_evse", "LOC-PUB", "E-STA-ONLY", 1),
            ("static_only", "static_only_location_no_evses", "LOC-ZERO-PUB", None, 1),
        ]

        violations = con.execute(
            f"""
            SELECT feed, entity_type, rule, location_id, evse_uid, occurrence_count
            FROM {QUARANTINE_VIOLATIONS_TABLE}
            WHERE dt = ?
            ORDER BY feed, rule, location_id
            """,
            [day],
        ).fetchall()
        assert violations == [
            ("dynamic", "evse", "unknown_status", "LOC-PUB", "E-DYN-ONLY", 2),
            ("static", "location", "coords_out_of_greece", "LOC-ZERO-PUB", None, 1),
            ("static", "evse", "invalid_power_type", "LOC-PUB", "E-STA-ONLY", 1),
            ("static", "evse", "negative_connector_rating", "LOC-PUB", "E-STA-ONLY", 1),
            ("static", "location", "publish_conflict", "LOC-CONFLICT", None, 1),
        ]

        # Idempotent: exactly one validation_runs row for the day after two runs.
        assert (
            con.execute(
                f"SELECT COUNT(*) FROM {QUARANTINE_RUNS_TABLE} WHERE dt = ?", [day]
            ).fetchone()[0]
            == 1
        )
    finally:
        con.close()


def test_tier1_fail_closed_missing_static_disjoint_and_empty_day(tmp_path):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"
    day1 = date(2026, 12, 11)
    day2 = date(2026, 12, 12)
    empty_day = date(2026, 12, 13)

    dyn_only = {
        "Locations": [
            {"id": "D-LOC", "evses": [{"uid": "E1", "status": "AVAILABLE", "connectors": []}]}
        ]
    }
    disjoint_static = {
        "Locations": [{"id": "S-LOC", "publish": True, "evses": [{"uid": "E1", "connectors": []}]}]
    }
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 11, 6, 0, tzinfo=UTC)).name,
        zip_json(dyn_only),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 12, 6, 0, tzinfo=UTC)).name,
        zip_json(dyn_only),
    )
    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 12, 3, 0, tzinfo=UTC)).name,
        zip_json(disjoint_static),
    )

    store = LocalRawStore(raw_root)
    con = connect_ducklake(str(catalog), str(lake_dir))
    try:
        init_lake_schemas(con)
        load_day(con, store, "dynamic", day1)
        with pytest.raises(ContractViolationError, match="static_locations has no rows"):
            validate_day(con, day1)
        assert con.execute(f"SELECT COUNT(*) FROM {QUARANTINE_RUNS_TABLE}").fetchone()[0] == 0

        load_day(con, store, "static", day2)
        load_day(con, store, "dynamic", day2)
        with pytest.raises(DisjointFeedsContractError, match="zero location_id"):
            validate_day(con, day2)
        assert con.execute(f"SELECT COUNT(*) FROM {QUARANTINE_RUNS_TABLE}").fetchone()[0] == 0

        empty = validate_day(con, empty_day)
        assert empty.status == "skipped_empty"
        temp_tables = {
            row[0]
            for row in con.execute(
                "SELECT table_name FROM duckdb_tables() WHERE temporary = true"
            ).fetchall()
        }
        assert not (temp_tables & {"_val_dyn_distinct", "_val_static_loc", "_val_static_evse"})
    finally:
        con.close()


def test_cli_validate_passes_and_fails_closed_on_drift(tmp_path, monkeypatch, capsys):
    raw_root = tmp_path / "raw"
    lake_dir = tmp_path / "lake"
    catalog = tmp_path / "catalog.ducklake"

    write_raw(
        raw_root,
        RawObject("static", datetime(2026, 12, 6, 3, 0, tzinfo=UTC)).name,
        zip_fixture("static.json"),
    )
    write_raw(
        raw_root,
        RawObject("dynamic", datetime(2026, 12, 6, 6, 0, tzinfo=UTC)).name,
        zip_fixture("dynamic.json"),
    )

    monkeypatch.setenv("CHARGEWATCH_LOCAL_CATALOG_PATH", str(catalog))
    monkeypatch.setenv("CHARGEWATCH_LAKE_DATA_PATH", str(lake_dir))
    monkeypatch.delenv("CHARGEWATCH_NEON_CATALOG_URL", raising=False)
    monkeypatch.delenv("CHARGEWATCH_NEON_SECRET_RESOURCE", raising=False)

    assert cli_main(["load", "--day", "2026-12-06", "--raw-dir", str(raw_root)]) == 0
    capsys.readouterr()

    assert cli_main(["validate", "--day", "2026-12-06"]) == 0
    out = json.loads(capsys.readouterr().out.strip())
    assert out["event"] == "m3_validate"
    assert out["status"] == "passed_with_quarantine"
    assert out["violation_count"] == 0

    # One snapshot more than the limit breaks the contract, so the CLI exits 1.
    drifted = zip_json({"Locations": [{"id": "L1", "charge_points": []}]})
    for i in range(MAX_FAILED_SNAPSHOTS + 1):
        slot = datetime(2026, 12, 6, 7, 0, tzinfo=UTC) + timedelta(minutes=10 * i)
        write_raw(raw_root, RawObject("dynamic", slot).name, drifted)
    assert cli_main(["load", "--day", "2026-12-06", "--raw-dir", str(raw_root)]) == 0
    loaded = [json.loads(line) for line in capsys.readouterr().out.strip().splitlines()]
    assert [r["failed_objects"] for r in loaded] == [0, MAX_FAILED_SNAPSHOTS + 1]
    assert cli_main(["validate", "--day", "2026-12-06"]) == 1
    err = json.loads(capsys.readouterr().err.strip())
    assert err["event"] == "m3_validate"
    assert err["status"] == "failed_contract"
    assert "'evses' list" in err["error"]
