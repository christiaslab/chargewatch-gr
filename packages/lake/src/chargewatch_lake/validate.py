"""M3 contract validation, static/dynamic outer join, and DuckLake quarantine writer."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

import duckdb
import pyarrow as pa

from chargewatch_lake.bronze import bronze_revision
from chargewatch_lake.catalog import BRONZE_SCHEMA, CATALOG_ALIAS, QUARANTINE_SCHEMA
from chargewatch_lake.contracts import (
    ContractViolationError,
    DisjointFeedsContractError,
    ViolationRecord,
    check_dynamic_evse,
    check_static_evse,
    check_static_location,
)

ValidationStatus = Literal["passed", "passed_with_quarantine", "skipped_empty"]

MAX_FAILED_SNAPSHOTS = 6  # one hour of the 10-minute feed

__all__ = [
    "DayValidationResult",
    "MAX_FAILED_SNAPSHOTS",
    "ValidationStatus",
    "validate_day",
]

_UNMATCHED_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("side", pa.string(), nullable=False),
        pa.field("reason", pa.string(), nullable=False),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("evse_uid", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("first_slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("last_slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("slot_count", pa.int32(), nullable=False),
        pa.field("recorded_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)

_VIOLATIONS_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("feed", pa.string(), nullable=False),
        pa.field("entity_type", pa.string(), nullable=False),
        pa.field("rule", pa.string(), nullable=False),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("evse_uid", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("observed_value", pa.string(), nullable=True),
        pa.field("detail", pa.string(), nullable=False),
        pa.field("occurrence_count", pa.int32(), nullable=False),
        pa.field("recorded_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)

_RUNS_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("status", pa.string(), nullable=False),
        pa.field("static_locations_total", pa.int64(), nullable=False),
        pa.field("static_unpublished_locations", pa.int64(), nullable=False),
        pa.field("static_publish_conflicts", pa.int64(), nullable=False),
        pa.field("dynamic_published_charge_points", pa.int64(), nullable=False),
        pa.field("dynamic_only_count", pa.int64(), nullable=False),
        pa.field("static_only_count", pa.int64(), nullable=False),
        pa.field("violation_count", pa.int64(), nullable=False),
        pa.field("bronze_duplicate_evse_count", pa.int64(), nullable=False),
        pa.field("bronze_dropped_key_count", pa.int64(), nullable=False),
        pa.field("validated_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("bronze_revision", pa.string(), nullable=False),
        pa.field("failed_slot_count", pa.int64(), nullable=False),
    ]
)


@dataclass(frozen=True)
class DayValidationResult:
    """Structured summary for one UTC day M3 contract validation run."""

    day: date
    status: ValidationStatus
    static_locations_total: int
    static_unpublished_locations: int
    static_publish_conflicts: int
    dynamic_published_charge_points: int
    dynamic_only_count: int
    static_only_count: int
    violation_count: int
    bronze_duplicate_evse_count: int
    bronze_dropped_key_count: int
    bronze_revision: str
    failed_slot_count: int
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "status": self.status,
            "static_locations_total": self.static_locations_total,
            "static_unpublished_locations": self.static_unpublished_locations,
            "static_publish_conflicts": self.static_publish_conflicts,
            "dynamic_published_charge_points": self.dynamic_published_charge_points,
            "dynamic_only_count": self.dynamic_only_count,
            "static_only_count": self.static_only_count,
            "violation_count": self.violation_count,
            "bronze_duplicate_evse_count": self.bronze_duplicate_evse_count,
            "bronze_dropped_key_count": self.bronze_dropped_key_count,
            "bronze_revision": self.bronze_revision,
            "failed_slot_count": self.failed_slot_count,
            "duration_ms": self.duration_ms,
        }


def _check_snapshot_contracts(
    con: duckdb.DuckDBPyConnection, day: date, *, manifest_ref: str
) -> int:
    """Return the day's failed dynamic snapshots, or raise when the day is unusable."""
    rows = con.execute(
        f"""
        SELECT feed, slot_utc, contract_status, contract_error
        FROM {manifest_ref}
        WHERE dt = ?
        ORDER BY feed, slot_utc
        """,
        [day],
    ).fetchall()
    if any(row[2] is None for row in rows):
        raise ContractViolationError(
            f"Bronze for {day.isoformat()} was loaded before every file was checked; load it again"
        )
    static = [row for row in rows if row[0] == "static"]
    if static and all(row[2] == "failed" for row in static):
        raise ContractViolationError(static[-1][3])
    failed = [row for row in rows if row[0] == "dynamic" and row[2] == "failed"]
    if len(failed) > MAX_FAILED_SNAPSHOTS:
        raise ContractViolationError(
            f"{len(failed)} dynamic snapshots failed the raw contract on {day.isoformat()}, "
            f"more than {MAX_FAILED_SNAPSHOTS}; first error: {failed[0][3]}"
        )
    return len(failed)


def _unmatched_to_arrow(
    day: date,
    rows: Sequence[tuple[Any, ...]],
    recorded_at: datetime,
) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [day] * len(rows),
            "side": [r[0] for r in rows],
            "reason": [r[1] for r in rows],
            "location_id": [r[2] for r in rows],
            "evse_uid": [r[3] for r in rows],
            "party_id": [r[4] for r in rows],
            "first_slot_utc": [r[5] for r in rows],
            "last_slot_utc": [r[6] for r in rows],
            "slot_count": [int(r[7]) for r in rows],
            "recorded_at_utc": [recorded_at] * len(rows),
        },
        schema=_UNMATCHED_ARROW_SCHEMA,
    )


def _violations_to_arrow(
    day: date,
    violations: Sequence[ViolationRecord],
    recorded_at: datetime,
) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [day] * len(violations),
            "feed": [v.feed for v in violations],
            "entity_type": [v.entity_type for v in violations],
            "rule": [v.rule for v in violations],
            "location_id": [v.location_id for v in violations],
            "evse_uid": [v.evse_uid for v in violations],
            "party_id": [v.party_id for v in violations],
            "observed_value": [v.observed_value for v in violations],
            "detail": [v.detail for v in violations],
            "occurrence_count": [v.occurrence_count for v in violations],
            "recorded_at_utc": [recorded_at] * len(violations),
        },
        schema=_VIOLATIONS_ARROW_SCHEMA,
    )


def _run_to_arrow(result: DayValidationResult, validated_at: datetime) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [result.day],
            "status": [result.status],
            "static_locations_total": [result.static_locations_total],
            "static_unpublished_locations": [result.static_unpublished_locations],
            "static_publish_conflicts": [result.static_publish_conflicts],
            "dynamic_published_charge_points": [result.dynamic_published_charge_points],
            "dynamic_only_count": [result.dynamic_only_count],
            "static_only_count": [result.static_only_count],
            "violation_count": [result.violation_count],
            "bronze_duplicate_evse_count": [result.bronze_duplicate_evse_count],
            "bronze_dropped_key_count": [result.bronze_dropped_key_count],
            "validated_at_utc": [validated_at],
            "bronze_revision": [result.bronze_revision],
            "failed_slot_count": [result.failed_slot_count],
        },
        schema=_RUNS_ARROW_SCHEMA,
    )


def _deduplicate_violations(violations: Sequence[ViolationRecord]) -> list[ViolationRecord]:
    merged: dict[tuple[Any, ...], ViolationRecord] = {}
    for v in violations:
        key = (v.feed, v.entity_type, v.rule, v.location_id, v.evse_uid, v.observed_value)
        existing = merged.get(key)
        if existing is None:
            merged[key] = v
        else:
            merged[key] = ViolationRecord(
                feed=existing.feed,
                entity_type=existing.entity_type,
                rule=existing.rule,
                location_id=existing.location_id,
                evse_uid=existing.evse_uid,
                party_id=existing.party_id or v.party_id,
                observed_value=existing.observed_value,
                detail=existing.detail,
                occurrence_count=existing.occurrence_count + v.occurrence_count,
            )
    return list(merged.values())


def _write_quarantine_partition(
    con: duckdb.DuckDBPyConnection,
    *,
    day: date,
    unmatched_arrow: pa.Table,
    violations_arrow: pa.Table,
    run_arrow: pa.Table,
    alias: str,
) -> None:
    q_schema = f"{alias}.{QUARANTINE_SCHEMA}"
    unmatched_ref = f"{q_schema}.unmatched_charge_points"
    violations_ref = f"{q_schema}.contract_violations"
    runs_ref = f"{q_schema}.validation_runs"

    con.register("_m3_unmatched", unmatched_arrow)
    con.register("_m3_violations", violations_arrow)
    con.register("_m3_run", run_arrow)
    try:
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(f"DELETE FROM {unmatched_ref} WHERE dt = ?", [day])
            if unmatched_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {unmatched_ref} BY NAME SELECT * FROM _m3_unmatched")
            con.execute(f"DELETE FROM {violations_ref} WHERE dt = ?", [day])
            if violations_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {violations_ref} BY NAME SELECT * FROM _m3_violations")
            con.execute(f"DELETE FROM {runs_ref} WHERE dt = ?", [day])
            con.execute(f"INSERT INTO {runs_ref} BY NAME SELECT * FROM _m3_run")
            con.execute("COMMIT")
        except Exception:
            try:
                con.execute("ROLLBACK")
            except duckdb.Error:
                pass
            raise
    finally:
        for view in ("_m3_unmatched", "_m3_violations", "_m3_run"):
            try:
                con.unregister(view)
            except duckdb.Error:
                pass


def _fetch_one(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: Sequence[Any],
) -> tuple[Any, ...]:
    rows = con.execute(sql, list(params)).fetchall()
    return rows[0]


def validate_day(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str = CATALOG_ALIAS,
) -> DayValidationResult:
    """Run two-tier M3 contract validation for ``day`` and persist quarantine tables."""
    started = time.monotonic()
    b_schema = f"{alias}.{BRONZE_SCHEMA}"
    dyn_ref = f"{b_schema}.dynamic_evse_snapshots"
    sta_evse_ref = f"{b_schema}.static_evse_snapshots"
    sta_loc_ref = f"{b_schema}.static_locations"
    manifest_ref = f"{b_schema}.ingest_manifest"

    # Read before any table, so a reload during validation leaves a stale revision behind.
    revision = bronze_revision(con, day, alias=alias)
    failed_slot_count = _check_snapshot_contracts(con, day, manifest_ref=manifest_ref)

    static_slot = _fetch_one(
        con,
        f"SELECT MAX(slot_utc) FROM {sta_loc_ref} WHERE dt = ?",
        [day],
    )[0]

    validated_at = datetime.now(UTC)

    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _val_dyn_distinct AS
        SELECT
            location_id,
            evse_uid,
            party_id,
            status,
            connector_count,
            has_tariff,
            tariffs_json,
            MIN(slot_utc) AS first_slot_utc,
            MAX(slot_utc) AS last_slot_utc,
            CAST(COUNT(*) AS INTEGER) AS occurrence_count,
            CAST(COUNT(DISTINCT slot_utc) AS INTEGER) AS slot_count
        FROM {dyn_ref}
        WHERE dt = ?
        GROUP BY
            location_id,
            evse_uid,
            party_id,
            status,
            connector_count,
            has_tariff,
            tariffs_json
        """,
        [day],
    )
    try:
        dynamic_row_count = int(
            _fetch_one(con, "SELECT COALESCE(SUM(occurrence_count), 0) FROM _val_dyn_distinct", ())[
                0
            ]
        )

        if static_slot is None and dynamic_row_count == 0 and failed_slot_count == 0:
            empty_result = DayValidationResult(
                day=day,
                status="skipped_empty",
                static_locations_total=0,
                static_unpublished_locations=0,
                static_publish_conflicts=0,
                dynamic_published_charge_points=0,
                dynamic_only_count=0,
                static_only_count=0,
                violation_count=0,
                bronze_duplicate_evse_count=0,
                bronze_dropped_key_count=0,
                bronze_revision=revision,
                failed_slot_count=0,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            _write_quarantine_partition(
                con,
                day=day,
                unmatched_arrow=_unmatched_to_arrow(day, (), validated_at),
                violations_arrow=_violations_to_arrow(day, (), validated_at),
                run_arrow=_run_to_arrow(empty_result, validated_at),
                alias=alias,
            )
            return empty_result

        if static_slot is None:
            raise ContractViolationError(
                f"bronze.static_locations has no rows for {day.isoformat()} while "
                f"{dynamic_row_count} dynamic rows exist; load static first"
            )

        con.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE _val_static_loc AS
            SELECT
                location_id,
                party_id,
                publish,
                publish_conflict,
                evse_count,
                slot_utc,
                latitude,
                longitude
            FROM {sta_loc_ref}
            WHERE dt = ? AND slot_utc = ?
            """,
            [day, static_slot],
        )
        con.execute(
            f"""
            CREATE OR REPLACE TEMP TABLE _val_static_evse AS
            SELECT
                location_id,
                evse_uid,
                party_id,
                slot_utc,
                connector_count,
                connectors_json
            FROM {sta_evse_ref}
            WHERE dt = ? AND slot_utc = ?
            """,
            [day, static_slot],
        )

        if dynamic_row_count > 0:
            overlap = int(
                _fetch_one(
                    con,
                    """
                    SELECT COUNT(DISTINCT d.location_id)
                    FROM _val_dyn_distinct d
                    INNER JOIN _val_static_loc s
                        ON d.location_id = s.location_id
                    """,
                    (),
                )[0]
            )
            if overlap == 0:
                raise DisjointFeedsContractError(
                    f"dynamic and static feeds share zero location_id values for {day.isoformat()}"
                )

        loc_totals = _fetch_one(
            con,
            """
            SELECT
                COUNT(*),
                COALESCE(SUM(CASE WHEN publish IS FALSE THEN 1 ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN publish_conflict THEN 1 ELSE 0 END), 0)
            FROM _val_static_loc
            """,
            (),
        )
        static_locations_total = int(loc_totals[0])
        static_unpublished_locations = int(loc_totals[1])
        static_publish_conflicts = int(loc_totals[2])

        dynamic_published_charge_points = int(
            _fetch_one(
                con,
                """
                WITH latest_evse AS (
                    SELECT e.location_id, e.evse_uid
                    FROM _val_static_evse e
                    INNER JOIN _val_static_loc l ON e.location_id = l.location_id
                    WHERE l.publish IS NOT FALSE
                ),
                dyn_points AS (
                    SELECT DISTINCT location_id, evse_uid
                    FROM _val_dyn_distinct
                )
                SELECT COUNT(*)
                FROM dyn_points d
                INNER JOIN latest_evse s
                    ON d.location_id = s.location_id AND d.evse_uid = s.evse_uid
                """,
                (),
            )[0]
        )

        unmatched_rows = con.execute(
            """
            WITH latest_evse AS (
                SELECT e.location_id, e.evse_uid, e.party_id, e.slot_utc
                FROM _val_static_evse e
                INNER JOIN _val_static_loc l ON e.location_id = l.location_id
                WHERE l.publish IS NOT FALSE
            ),
            dyn_agg AS (
                SELECT
                    location_id,
                    evse_uid,
                    ANY_VALUE(party_id) AS party_id,
                    MIN(first_slot_utc) AS first_slot_utc,
                    MAX(last_slot_utc) AS last_slot_utc,
                    CAST(SUM(slot_count) AS INTEGER) AS slot_count
                FROM _val_dyn_distinct
                GROUP BY location_id, evse_uid
            ),
            dyn_locs AS (
                SELECT DISTINCT location_id FROM dyn_agg
            )
            SELECT
                'dynamic_only' AS side,
                CASE
                    WHEN l.location_id IS NULL THEN 'dynamic_only_location'
                    ELSE 'dynamic_only_evse'
                END AS reason,
                d.location_id,
                d.evse_uid,
                d.party_id,
                d.first_slot_utc,
                d.last_slot_utc,
                d.slot_count
            FROM dyn_agg d
            LEFT JOIN _val_static_loc l ON d.location_id = l.location_id
            LEFT JOIN latest_evse s
                ON d.location_id = s.location_id AND d.evse_uid = s.evse_uid
            WHERE COALESCE(l.publish, TRUE) IS NOT FALSE
              AND s.evse_uid IS NULL

            UNION ALL

            SELECT
                'static_only' AS side,
                'static_only_evse' AS reason,
                s.location_id,
                s.evse_uid,
                s.party_id,
                s.slot_utc AS first_slot_utc,
                s.slot_utc AS last_slot_utc,
                1 AS slot_count
            FROM latest_evse s
            LEFT JOIN dyn_agg d
                ON s.location_id = d.location_id AND s.evse_uid = d.evse_uid
            WHERE d.evse_uid IS NULL

            UNION ALL

            SELECT
                'static_only' AS side,
                'static_only_location_no_evses' AS reason,
                l.location_id,
                NULL AS evse_uid,
                l.party_id,
                l.slot_utc AS first_slot_utc,
                l.slot_utc AS last_slot_utc,
                1 AS slot_count
            FROM _val_static_loc l
            LEFT JOIN dyn_locs dl ON l.location_id = dl.location_id
            WHERE l.publish IS NOT FALSE
              AND l.evse_count = 0
              AND dl.location_id IS NULL

            ORDER BY side, reason, location_id, evse_uid
            """
        ).fetchall()

        violations: list[ViolationRecord] = []

        static_loc_rows = con.execute(
            """
            SELECT location_id, party_id, publish, publish_conflict, latitude, longitude
            FROM _val_static_loc
            """
        ).fetchall()
        for row in static_loc_rows:
            violations.extend(
                check_static_location(
                    {
                        "location_id": row[0],
                        "party_id": row[1],
                        "publish": row[2],
                        "publish_conflict": row[3],
                        "latitude": row[4],
                        "longitude": row[5],
                    }
                )
            )

        static_evse_rows = con.execute(
            """
            SELECT location_id, evse_uid, party_id, connector_count, connectors_json
            FROM _val_static_evse
            """
        ).fetchall()
        for row in static_evse_rows:
            violations.extend(
                check_static_evse(
                    {
                        "location_id": row[0],
                        "evse_uid": row[1],
                        "party_id": row[2],
                        "connector_count": row[3],
                        "connectors_json": row[4],
                    }
                )
            )

        distinct_dyn_rows = con.execute(
            """
            SELECT
                location_id,
                evse_uid,
                party_id,
                status,
                connector_count,
                has_tariff,
                tariffs_json,
                occurrence_count
            FROM _val_dyn_distinct
            """
        ).fetchall()
        for row in distinct_dyn_rows:
            violations.extend(
                check_dynamic_evse(
                    {
                        "location_id": row[0],
                        "evse_uid": row[1],
                        "party_id": row[2],
                        "status": row[3],
                        "connector_count": row[4],
                        "has_tariff": row[5],
                        "tariffs_json": row[6],
                    },
                    occurrence_count=int(row[7]),
                )
            )

        operator_rows = con.execute(
            """
            SELECT
                d.location_id,
                d.evse_uid,
                s.party_id,
                d.party_id,
                CAST(SUM(d.occurrence_count) AS INTEGER)
            FROM _val_dyn_distinct d
            JOIN _val_static_evse s
                ON d.location_id = s.location_id AND d.evse_uid = s.evse_uid
            JOIN _val_static_loc l ON l.location_id = s.location_id
            WHERE l.publish IS NOT FALSE
              AND d.party_id <> s.party_id
            GROUP BY ALL
            """
        ).fetchall()
        violations.extend(
            ViolationRecord(
                feed="dynamic",
                entity_type="evse",
                rule="operator_mismatch",
                location_id=row[0],
                evse_uid=row[1],
                party_id=row[2],
                observed_value=row[3],
                detail="dynamic feed names another operator than the static file",
                occurrence_count=int(row[4]),
            )
            for row in operator_rows
        )
    finally:
        con.execute("DROP TABLE IF EXISTS _val_dyn_distinct")
        con.execute("DROP TABLE IF EXISTS _val_static_loc")
        con.execute("DROP TABLE IF EXISTS _val_static_evse")

    dedup_violations = _deduplicate_violations(violations)

    manifest_totals = _fetch_one(
        con,
        f"""
        SELECT
            COALESCE(SUM(duplicate_evse_count), 0),
            COALESCE(SUM(dropped_invalid_key_count), 0)
        FROM {manifest_ref}
        WHERE dt = ?
        """,
        [day],
    )
    bronze_dup_count = int(manifest_totals[0])
    bronze_dropped_count = int(manifest_totals[1])

    dynamic_only_count = sum(1 for row in unmatched_rows if row[0] == "dynamic_only")
    static_only_count = sum(1 for row in unmatched_rows if row[0] == "static_only")
    violation_count = len(dedup_violations)
    status: ValidationStatus = (
        "passed_with_quarantine"
        if (dynamic_only_count + static_only_count + violation_count) > 0
        else "passed"
    )

    result = DayValidationResult(
        day=day,
        status=status,
        static_locations_total=static_locations_total,
        static_unpublished_locations=static_unpublished_locations,
        static_publish_conflicts=static_publish_conflicts,
        dynamic_published_charge_points=dynamic_published_charge_points,
        dynamic_only_count=dynamic_only_count,
        static_only_count=static_only_count,
        violation_count=violation_count,
        bronze_duplicate_evse_count=bronze_dup_count,
        bronze_dropped_key_count=bronze_dropped_count,
        bronze_revision=revision,
        failed_slot_count=failed_slot_count,
        duration_ms=int((time.monotonic() - started) * 1000),
    )

    _write_quarantine_partition(
        con,
        day=day,
        unmatched_arrow=_unmatched_to_arrow(day, unmatched_rows, validated_at),
        violations_arrow=_violations_to_arrow(day, dedup_violations, validated_at),
        run_arrow=_run_to_arrow(result, validated_at),
        alias=alias,
    )
    return result
