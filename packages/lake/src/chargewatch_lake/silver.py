"""Silver SCD-2 state-transition engine (Polars) and cleaned charge-point dimensions."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import duckdb
import polars as pl
import pyarrow as pa

from chargewatch_lake.bronze import bronze_revision
from chargewatch_lake.catalog import (
    BRONZE_SCHEMA,
    CATALOG_ALIAS,
    QUARANTINE_SCHEMA,
    SILVER_SCHEMA,
    transaction,
)
from chargewatch_lake.geo import assign_elstat_region, normalize_city_latin
from chargewatch_lake.intervals import (
    LOOKAHEAD,
    LOOKBACK,
    build_day_intervals,
    day_bounds,
    empty_intervals_df,
    ensure_utc_datetime,
)
from chargewatch_lake.power import classify_power

SilverStatus = Literal["built", "skipped_empty"]

# Raise this when a change to regions, power, intervals or the publish filter alters a
# figure. It is part of `input_revision`, so days built by older rules are built again.
SILVER_RULES = 1

STALE_THRESHOLD_SEC = 86400  # 24 hours, matching dashboard/measures.py

# The slots that close a day reach 00:10, and the logger retries a slot for about 6 minutes.
_SETTLE_TIME = LOOKAHEAD + timedelta(minutes=10)


class SilverPrerequisiteError(RuntimeError):
    """Silver was requested for a day without a current, passing validation run."""


@dataclass(frozen=True)
class DaySilverResult:
    """Structured summary for one UTC day Silver build."""

    day: date
    status: SilverStatus
    archive_slot_count: int
    published_charge_points: int
    active_charge_points: int
    interval_rows: int
    transition_count: int
    archive_gap_intervals: int
    evse_absent_intervals: int
    bronze_matched_rows: int
    compression_ratio: float | None
    input_revision: str
    is_final: bool
    duration_ms: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "status": self.status,
            "archive_slot_count": self.archive_slot_count,
            "published_charge_points": self.published_charge_points,
            "active_charge_points": self.active_charge_points,
            "interval_rows": self.interval_rows,
            "transition_count": self.transition_count,
            "archive_gap_intervals": self.archive_gap_intervals,
            "evse_absent_intervals": self.evse_absent_intervals,
            "bronze_matched_rows": self.bronze_matched_rows,
            "compression_ratio": self.compression_ratio,
            "is_final": self.is_final,
            "duration_ms": self.duration_ms,
        }


_DIM_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("evse_uid", pa.string(), nullable=False),
        pa.field("evse_id", pa.string(), nullable=True),
        pa.field("country_code", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("city_raw", pa.string(), nullable=True),
        pa.field("city_latin", pa.string(), nullable=True),
        pa.field("elstat_region_code", pa.string(), nullable=False),
        pa.field("elstat_region_name", pa.string(), nullable=False),
        pa.field("latitude", pa.float64(), nullable=True),
        pa.field("longitude", pa.float64(), nullable=True),
        pa.field("parking_type", pa.string(), nullable=True),
        pa.field("power_class", pa.string(), nullable=False),
        pa.field("max_power_kw", pa.float64(), nullable=True),
        pa.field("power_band", pa.string(), nullable=False),
        pa.field("connector_count", pa.int32(), nullable=False),
        pa.field("has_renewable_energy_mix", pa.bool_(), nullable=True),
        pa.field("in_dynamic_on_dt", pa.bool_(), nullable=False),
        pa.field("stale_slot_share", pa.float64(), nullable=True),
        pa.field("has_tariff_on_dt", pa.bool_(), nullable=True),
    ]
)

_RUNS_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("status", pa.string(), nullable=False),
        pa.field("archive_slot_count", pa.int32(), nullable=False),
        pa.field("published_charge_points", pa.int64(), nullable=False),
        pa.field("active_charge_points", pa.int64(), nullable=False),
        pa.field("interval_rows", pa.int64(), nullable=False),
        pa.field("transition_count", pa.int64(), nullable=False),
        pa.field("archive_gap_intervals", pa.int64(), nullable=False),
        pa.field("evse_absent_intervals", pa.int64(), nullable=False),
        pa.field("bronze_matched_rows", pa.int64(), nullable=False),
        pa.field("compression_ratio", pa.float64(), nullable=True),
        pa.field("built_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("input_revision", pa.string(), nullable=False),
        pa.field("is_final", pa.bool_(), nullable=False),
    ]
)


def _fetch_one(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: Sequence[Any] = (),
) -> tuple[Any, ...] | None:
    """Materialise a single-row lookup via fetchall() to avoid DuckDB 2.0 streaming cursor locks."""
    rows = con.execute(sql, list(params)).fetchall()
    return rows[0] if rows else None


def _parse_renewable_energy_mix(energy_mix_json: str | None) -> bool | None:
    if not energy_mix_json:
        return None
    try:
        parsed = json.loads(energy_mix_json)
    except ValueError:
        return None
    if isinstance(parsed, dict) and isinstance(parsed.get("is_green_energy"), bool):
        return bool(parsed["is_green_energy"])
    return None


def current_revision(
    con: duckdb.DuckDBPyConnection, day: date, *, alias: str = CATALOG_ALIAS
) -> str | None:
    """Return the Bronze revision of ``day`` when its validation still covers it."""
    row = _fetch_one(
        con,
        f"SELECT bronze_revision FROM {alias}.{QUARANTINE_SCHEMA}.validation_runs WHERE dt = ?",
        [day],
    )
    revision = bronze_revision(con, day, alias=alias)
    return revision if row is not None and row[0] == revision else None


def _input_revision(
    con: duckdb.DuckDBPyConnection, day: date, *, alias: str
) -> tuple[str, set[date]]:
    """Describe what a Silver day is built from, and name the days with a current validation."""
    days = [day + timedelta(days=offset) for offset in (-1, 0, 1)]
    revisions = {d: current_revision(con, d, alias=alias) for d in days}
    bronze = {d.isoformat(): revision for d, revision in revisions.items()}
    text = json.dumps({"rules": SILVER_RULES, **bronze})
    return text, {d for d, revision in revisions.items() if revision is not None}


def _loaded_at(con: duckdb.DuckDBPyConnection, day: date, *, alias: str) -> datetime | None:
    """Return when the dynamic files of ``day`` were loaded, taking the oldest."""
    row = _fetch_one(
        con,
        f"SELECT MIN(ingested_at_utc) FROM {alias}.{BRONZE_SCHEMA}.ingest_manifest "
        "WHERE dt = ? AND feed = 'dynamic'",
        [day],
    )
    return row[0] if row is not None else None


def loaded_too_early(
    con: duckdb.DuckDBPyConnection, day: date, *, alias: str = CATALOG_ALIAS
) -> bool:
    """True when ``day`` was loaded before its last slots were safe, and they are now."""
    loaded_at = _loaded_at(con, day, alias=alias)
    settled = day_bounds(day)[1] + _SETTLE_TIME
    return loaded_at is not None and loaded_at < settled <= datetime.now(UTC)


def _is_final(
    con: duckdb.DuckDBPyConnection, day: date, validated: set[date], *, alias: str
) -> bool:
    """True when nothing that is still to be loaded can change the day.

    The day and both neighbours need a current validation and dynamic files that were loaded
    late enough to include every slot this day depends on.
    """
    _, day_end = day_bounds(day)
    for needed in (day - timedelta(days=1), day, day + timedelta(days=1)):
        if needed not in validated:
            return False
        loaded_at = _loaded_at(con, needed, alias=alias)
        if loaded_at is None or loaded_at < min(day_bounds(needed)[1], day_end) + _SETTLE_TIME:
            return False
    return True


def withdraw_final(
    con: duckdb.DuckDBPyConnection, day: date, *, alias: str = CATALOG_ALIAS
) -> None:
    """Take the final mark from an earlier build of ``day``, whose Bronze is no longer valid."""
    con.execute(
        f"UPDATE {alias}.{SILVER_SCHEMA}.silver_runs SET is_final = FALSE "
        "WHERE dt = ? AND is_final",
        [day],
    )


def _refuse(
    con: duckdb.DuckDBPyConnection, day: date, reason: str, *, alias: str
) -> SilverPrerequisiteError:
    """Withdraw the final mark of ``day`` and return the error to raise."""
    withdraw_final(con, day, alias=alias)
    return SilverPrerequisiteError(reason)


def _published_evses_sql(alias: str) -> str:
    """Published EVSEs of one day, from its latest static file. Takes the day twice."""
    bronze_ref = f"{alias}.{BRONZE_SCHEMA}"
    return f"""
        SELECT e.*
        FROM {bronze_ref}.static_evse_snapshots e
        JOIN {bronze_ref}.static_locations l
          ON e.dt = l.dt AND e.slot_utc = l.slot_utc AND e.location_id = l.location_id
        WHERE e.dt = ?
          AND l.publish IS NOT FALSE
          AND l.slot_utc = (SELECT MAX(slot_utc) FROM {bronze_ref}.static_locations WHERE dt = ?)
    """


def _neighbour_observations(
    con: duckdb.DuckDBPyConnection, day: date, first: datetime, last: datetime, *, alias: str
) -> pl.DataFrame:
    """Read a neighbouring day's observations in ``[first, last]`` for its published EVSEs."""
    frame = pl.from_arrow(
        con.sql(
            f"""
            SELECT d.location_id, d.evse_uid, d.slot_utc, d.status
            FROM {alias}.{BRONZE_SCHEMA}.dynamic_evse_snapshots d
            JOIN ({_published_evses_sql(alias)}) s
              ON d.location_id = s.location_id AND d.evse_uid = s.evse_uid
            WHERE d.dt = ? AND d.slot_utc BETWEEN ? AND ?
            """,
            params=[day, day, day, first, last],
        ).to_arrow_table()
    )
    assert isinstance(frame, pl.DataFrame)
    return frame


def _stage_silver_inputs(
    con: duckdb.DuckDBPyConnection,
    day: date,
    validated: set[date],
    *,
    alias: str,
) -> tuple[list[datetime], pl.DataFrame, pl.DataFrame]:
    """Return the day's archive slots, enriched charge points and observations.

    Observations include the edges of the neighbouring days in ``validated``.
    """
    bronze_ref = f"{alias}.{BRONZE_SCHEMA}"

    archive_rows = con.execute(
        f"""
        SELECT DISTINCT slot_utc
        FROM {bronze_ref}.ingest_manifest
        WHERE dt = ? AND feed = 'dynamic' AND contract_status = 'passed'
        ORDER BY slot_utc
        """,
        [day],
    ).fetchall()
    archive_slots = [ensure_utc_datetime(r[0]) for r in archive_rows]

    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _sil_static_pub AS {_published_evses_sql(alias)}",
        [day, day],
    )

    # Read the day's remote Parquet once; both queries below use the local copy.
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _sil_dyn_matched AS
        SELECT
            d.location_id,
            d.evse_uid,
            d.party_id,
            d.slot_utc,
            d.status,
            d.evse_last_updated_utc,
            d.has_tariff
        FROM {bronze_ref}.dynamic_evse_snapshots d
        JOIN _sil_static_pub s
          ON d.location_id = s.location_id AND d.evse_uid = s.evse_uid
        WHERE d.dt = ?
        """,
        [day],
    )
    observations = pl.from_arrow(
        con.sql(
            "SELECT location_id, evse_uid, slot_utc, status FROM _sil_dyn_matched"
        ).to_arrow_table()
    )
    assert isinstance(observations, pl.DataFrame)

    # Per-charge-point daily dynamic quality stats (in_dynamic, stale_slot_share, has_tariff).
    charge_points = pl.from_arrow(
        con.sql(
            f"""
            WITH stats AS (
                SELECT
                    location_id,
                    evse_uid,
                    ARG_MAX(party_id, slot_utc) AS party_id,
                    BOOL_OR(has_tariff) AS has_tariff_on_dt,
                    AVG(
                        CASE
                            WHEN evse_last_updated_utc IS NULL THEN NULL
                            WHEN EPOCH(slot_utc - evse_last_updated_utc) > {STALE_THRESHOLD_SEC}
                            THEN 1.0
                            ELSE 0.0
                        END
                    ) AS stale_slot_share
                FROM _sil_dyn_matched
                GROUP BY location_id, evse_uid
            )
            SELECT
                s.* REPLACE (COALESCE(s.party_id, t.party_id) AS party_id),
                t.location_id IS NOT NULL AS in_dynamic_on_dt,
                t.stale_slot_share,
                t.has_tariff_on_dt
            FROM _sil_static_pub s
            LEFT JOIN stats t ON s.location_id = t.location_id AND s.evse_uid = t.evse_uid
            """
        ).to_arrow_table()
    )
    assert isinstance(charge_points, pl.DataFrame)

    day_start, day_end = day_bounds(day)
    edges = [
        (day - timedelta(days=1), day_start - LOOKBACK, day_start),
        (day + timedelta(days=1), day_end, day_end + LOOKAHEAD),
    ]
    frames = [observations] + [
        _neighbour_observations(con, neighbour, first, last, alias=alias)
        for neighbour, first, last in edges
        if neighbour in validated
    ]
    return archive_slots, charge_points, pl.concat(frames)


def _build_dim_charge_points_arrow(day: date, static_enriched: pl.DataFrame) -> pa.Table:
    if static_enriched.is_empty():
        return pa.Table.from_pydict(
            {field.name: [] for field in _DIM_ARROW_SCHEMA},
            schema=_DIM_ARROW_SCHEMA,
        )

    rows = static_enriched.to_dicts()
    n = len(rows)
    city_latin_col: list[str | None] = []
    reg_code_col: list[str] = []
    reg_name_col: list[str] = []
    power_class_col: list[str] = []
    max_kw_col: list[float | None] = []
    power_band_col: list[str] = []
    renewable_col: list[bool | None] = []

    # Cache city & coordinate lookups across charge points sharing a location.
    city_cache: dict[str | None, str | None] = {}
    coord_cache: dict[tuple[float | None, float | None], tuple[str, str]] = {}

    for row in rows:
        raw_city = row["city_raw"]
        if raw_city not in city_cache:
            city_cache[raw_city] = normalize_city_latin(raw_city)
        city_latin_col.append(city_cache[raw_city])

        coord_key = (row["latitude"], row["longitude"])
        if coord_key not in coord_cache:
            coord_cache[coord_key] = assign_elstat_region(row["latitude"], row["longitude"])
        code, name = coord_cache[coord_key]
        reg_code_col.append(code)
        reg_name_col.append(name)

        p_class, max_kw, p_band = classify_power(row["connectors_json"])
        power_class_col.append(p_class)
        max_kw_col.append(max_kw)
        power_band_col.append(p_band)

        renewable_col.append(_parse_renewable_energy_mix(row["energy_mix_json"]))

    return pa.Table.from_pydict(
        {
            "dt": [day] * n,
            "location_id": [r["location_id"] for r in rows],
            "evse_uid": [r["evse_uid"] for r in rows],
            "evse_id": [r["evse_id"] for r in rows],
            "country_code": [r["country_code"] for r in rows],
            "party_id": [r["party_id"] for r in rows],
            "city_raw": [r["city_raw"] for r in rows],
            "city_latin": city_latin_col,
            "elstat_region_code": reg_code_col,
            "elstat_region_name": reg_name_col,
            "latitude": [r["latitude"] for r in rows],
            "longitude": [r["longitude"] for r in rows],
            "parking_type": [r["parking_type"] for r in rows],
            "power_class": power_class_col,
            "max_power_kw": max_kw_col,
            "power_band": power_band_col,
            "connector_count": [int(r["connector_count"]) for r in rows],
            "has_renewable_energy_mix": renewable_col,
            "in_dynamic_on_dt": [bool(r["in_dynamic_on_dt"]) for r in rows],
            "stale_slot_share": [r["stale_slot_share"] for r in rows],
            "has_tariff_on_dt": [r["has_tariff_on_dt"] for r in rows],
        },
        schema=_DIM_ARROW_SCHEMA,
    )


def _runs_to_arrow(result: DaySilverResult, built_at: datetime) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [result.day],
            "status": [result.status],
            "archive_slot_count": [result.archive_slot_count],
            "published_charge_points": [result.published_charge_points],
            "active_charge_points": [result.active_charge_points],
            "interval_rows": [result.interval_rows],
            "transition_count": [result.transition_count],
            "archive_gap_intervals": [result.archive_gap_intervals],
            "evse_absent_intervals": [result.evse_absent_intervals],
            "bronze_matched_rows": [result.bronze_matched_rows],
            "compression_ratio": [result.compression_ratio],
            "built_at_utc": [built_at],
            "input_revision": [result.input_revision],
            "is_final": [result.is_final],
        },
        schema=_RUNS_ARROW_SCHEMA,
    )


def _write_silver_transaction(
    con: duckdb.DuckDBPyConnection,
    day: date,
    intervals_arrow: pa.Table,
    dim_arrow: pa.Table,
    run_arrow: pa.Table,
    *,
    alias: str,
) -> None:
    silver_ref = f"{alias}.{SILVER_SCHEMA}"
    intervals_ref = f"{silver_ref}.evse_status_intervals"
    dim_ref = f"{silver_ref}.dim_charge_points"
    runs_ref = f"{silver_ref}.silver_runs"

    con.register("_sil_intervals_stage", intervals_arrow)
    con.register("_sil_dim_stage", dim_arrow)
    con.register("_sil_runs_stage", run_arrow)
    try:
        with transaction(con):
            con.execute(f"DELETE FROM {intervals_ref} WHERE dt = ?", [day])
            if intervals_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {intervals_ref} SELECT * FROM _sil_intervals_stage")

            con.execute(f"DELETE FROM {dim_ref} WHERE dt = ?", [day])
            if dim_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {dim_ref} SELECT * FROM _sil_dim_stage")

            con.execute(f"DELETE FROM {runs_ref} WHERE dt = ?", [day])
            con.execute(f"INSERT INTO {runs_ref} BY NAME SELECT * FROM _sil_runs_stage")
    finally:
        con.unregister("_sil_intervals_stage")
        con.unregister("_sil_dim_stage")
        con.unregister("_sil_runs_stage")


def build_silver_day(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str = CATALOG_ALIAS,
) -> DaySilverResult:
    """Run the Silver SCD-2 build for one M3-validated UTC day and write atomically to DuckLake."""
    started = time.monotonic()
    quar_runs_ref = f"{alias}.{QUARANTINE_SCHEMA}.validation_runs"

    val_row = _fetch_one(
        con,
        f"SELECT status, bronze_revision FROM {quar_runs_ref} WHERE dt = ?",
        [day],
    )
    if val_row is None:
        raise _refuse(
            con,
            day,
            f"M3 validation has not run for {day.isoformat()}; "
            f"run 'chargewatch-lake validate --day {day.isoformat()}' first",
            alias=alias,
        )
    val_status = str(val_row[0])
    if val_row[1] != bronze_revision(con, day, alias=alias):
        raise _refuse(
            con,
            day,
            f"Bronze for {day.isoformat()} changed after it was validated; "
            f"run 'chargewatch-lake validate --day {day.isoformat()}' again",
            alias=alias,
        )

    built_at = datetime.now(UTC)
    input_revision, validated = _input_revision(con, day, alias=alias)
    is_final = _is_final(con, day, validated, alias=alias)
    if val_status == "skipped_empty":
        empty_intervals = empty_intervals_df().to_arrow()
        empty_dim = _build_dim_charge_points_arrow(day, pl.DataFrame())
        result = DaySilverResult(
            day=day,
            status="skipped_empty",
            archive_slot_count=0,
            published_charge_points=0,
            active_charge_points=0,
            interval_rows=0,
            transition_count=0,
            archive_gap_intervals=0,
            evse_absent_intervals=0,
            bronze_matched_rows=0,
            compression_ratio=None,
            input_revision=input_revision,
            is_final=is_final,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        _write_silver_transaction(
            con, day, empty_intervals, empty_dim, _runs_to_arrow(result, built_at), alias=alias
        )
        return result

    if val_status not in ("passed", "passed_with_quarantine"):
        raise SilverPrerequisiteError(
            f"Unexpected M3 validation status {val_status!r} for {day.isoformat()}"
        )

    try:
        archive_slots, static_enriched, observations = _stage_silver_inputs(
            con, day, validated, alias=alias
        )
    finally:
        con.execute("DROP TABLE IF EXISTS _sil_dyn_matched")
        con.execute("DROP TABLE IF EXISTS _sil_static_pub")
    if _input_revision(con, day, alias=alias)[0] != input_revision:
        raise _refuse(
            con,
            day,
            f"Bronze changed while {day.isoformat()} was being built; run it again",
            alias=alias,
        )

    day_start, day_end = day_bounds(day)
    bronze_matched_rows = observations.filter(
        pl.col("slot_utc").is_between(day_start, day_end, closed="left")
    ).height
    intervals_df = build_day_intervals(day, static_enriched, observations, archive_slots)
    dim_arrow = _build_dim_charge_points_arrow(day, static_enriched)

    interval_rows = intervals_df.height
    active_charge_points = int(static_enriched["in_dynamic_on_dt"].sum())
    if interval_rows > 0:
        transition_count = int(intervals_df["is_transition_in"].sum())
        archive_gap_intervals = int((intervals_df["interval_kind"] == "archive_gap").sum())
        evse_absent_intervals = int((intervals_df["interval_kind"] == "evse_absent").sum())
        compression_ratio: float | None = round(bronze_matched_rows / interval_rows, 2)
    else:
        transition_count = 0
        archive_gap_intervals = 0
        evse_absent_intervals = 0
        compression_ratio = None

    result = DaySilverResult(
        day=day,
        status="built",
        archive_slot_count=len(archive_slots),
        published_charge_points=dim_arrow.num_rows,
        active_charge_points=active_charge_points,
        interval_rows=interval_rows,
        transition_count=transition_count,
        archive_gap_intervals=archive_gap_intervals,
        evse_absent_intervals=evse_absent_intervals,
        bronze_matched_rows=bronze_matched_rows,
        compression_ratio=compression_ratio,
        input_revision=input_revision,
        is_final=is_final,
        duration_ms=int((time.monotonic() - started) * 1000),
    )

    _write_silver_transaction(
        con,
        day,
        intervals_df.to_arrow(),
        dim_arrow,
        _runs_to_arrow(result, built_at),
        alias=alias,
    )
    return result


def is_stale(con: duckdb.DuckDBPyConnection, day: date, *, alias: str = CATALOG_ALIAS) -> bool:
    """True when ``day`` has no Silver rows, or rows built from other inputs."""
    run = _fetch_one(
        con,
        f"SELECT input_revision FROM {alias}.{SILVER_SCHEMA}.silver_runs WHERE dt = ?",
        [day],
    )
    return run is None or run[0] != _input_revision(con, day, alias=alias)[0]


def stale_neighbours(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str = CATALOG_ALIAS,
) -> list[date]:
    """Return the neighbours of ``day`` that must be built again, and can be."""
    has_run = f"SELECT 1 FROM {alias}.{SILVER_SCHEMA}.silver_runs WHERE dt = ?"
    return [
        neighbour
        for neighbour in (day - timedelta(days=1), day + timedelta(days=1))
        if _fetch_one(con, has_run, [neighbour])
        and is_stale(con, neighbour, alias=alias)
        and current_revision(con, neighbour, alias=alias) is not None
    ]
