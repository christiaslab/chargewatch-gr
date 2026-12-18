"""Silver SCD-2 state-transition engine (Polars) and cleaned charge-point dimensions."""

from __future__ import annotations

import json
import math
import time
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import duckdb
import polars as pl
import pyarrow as pa

from chargewatch_lake.catalog import (
    BRONZE_SCHEMA,
    CATALOG_ALIAS,
    QUARANTINE_SCHEMA,
    SILVER_SCHEMA,
)
from chargewatch_lake.geo import assign_elstat_region, normalize_city_latin

SilverStatus = Literal["built", "skipped_empty"]

CADENCE_SEC = 600
GAP_THRESHOLD_SEC = 1200  # > 2 * 10-min cadence emits an explicit unobserved gap
STALE_THRESHOLD_SEC = 86400  # 24 hours, matching dashboard/measures.py
DAY_SECONDS = 86400

_UP_STATUSES = frozenset({"AVAILABLE", "CHARGING", "RESERVED"})
_DOWN_STATUSES = frozenset({"OUTOFORDER", "INOPERATIVE", "BLOCKED"})
_NOT_LIVE_STATUSES = frozenset({"PLANNED", "REMOVED"})
_AC_POWER_TYPES = frozenset({"AC_1_PHASE", "AC_2_PHASE", "AC_2_PHASE_SPLIT", "AC_3_PHASE"})

__all__ = [
    "CADENCE_SEC",
    "DAY_SECONDS",
    "GAP_THRESHOLD_SEC",
    "DaySilverResult",
    "SilverPrerequisiteError",
    "SilverStatus",
    "build_day_intervals",
    "build_silver_day",
    "classify_power",
    "classify_power_band",
    "classify_uptime_bucket",
]


class SilverPrerequisiteError(RuntimeError):
    """Raised when Silver is requested for a day without a passing M3 validation run."""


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
            "duration_ms": self.duration_ms,
        }


_INTERVALS_PL_SCHEMA: dict[str, pl.DataType] = {
    "dt": pl.Date(),
    "location_id": pl.String(),
    "evse_uid": pl.String(),
    "party_id": pl.String(),
    "interval_kind": pl.String(),
    "status": pl.String(),
    "uptime_bucket": pl.String(),
    "valid_from_utc": pl.Datetime("us", "UTC"),
    "valid_to_utc": pl.Datetime("us", "UTC"),
    "duration_sec": pl.Int32(),
    "slot_count": pl.Int32(),
    "last_observed_slot_utc": pl.Datetime("us", "UTC"),
    "prev_status": pl.String(),
    "is_transition_in": pl.Boolean(),
    "carried_in_from_prev_day": pl.Boolean(),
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


def classify_uptime_bucket(interval_kind: str, status: str | None) -> str:
    """Map (interval_kind, normalised OCPI status) into the canonical uptime bucket."""
    if interval_kind != "observed":
        return "unobserved"
    if status in _UP_STATUSES:
        return "up"
    if status in _DOWN_STATUSES:
        return "down"
    if status == "UNKNOWN":
        return "ocpi_unknown"
    if status in _NOT_LIVE_STATUSES:
        return "not_live"
    return "invalid"


def classify_power_band(max_power_kw: float | None) -> str:
    """Bucket connector max power (kW) into the bands defined in docs/data-notes.md."""
    if max_power_kw is None or not math.isfinite(max_power_kw) or max_power_kw <= 0:
        return "UNKNOWN"
    if max_power_kw <= 7.4:
        return "<=7.4kW"
    if max_power_kw <= 22.0:
        return "7.4-22kW"
    if max_power_kw <= 50.0:
        return "22-50kW"
    if max_power_kw <= 150.0:
        return "50-150kW"
    return ">150kW"


def _positive_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        f = float(value)
        return f if math.isfinite(f) and f > 0 else None
    return None


def classify_power(connectors_json: str | None) -> tuple[str, float | None, str]:
    """Derive ``(power_class, max_power_kw, power_band)`` from static ``connectors_json``."""
    if not connectors_json:
        return "UNKNOWN", None, "UNKNOWN"
    try:
        parsed = json.loads(connectors_json)
    except ValueError:
        return "UNKNOWN", None, "UNKNOWN"
    if not isinstance(parsed, list):
        return "UNKNOWN", None, "UNKNOWN"

    seen_ac = False
    seen_dc = False
    max_kw: float | None = None

    for item in parsed:
        if not isinstance(item, dict):
            continue
        raw_pt = item.get("power_type")
        pt = raw_pt.strip().upper() if isinstance(raw_pt, str) and raw_pt.strip() else None
        if pt == "DC":
            seen_dc = True
        elif pt in _AC_POWER_TYPES:
            seen_ac = True

        kw: float | None = None
        mep = _positive_float(item.get("max_electric_power"))
        if mep is not None:
            kw = mep / 1000.0
        else:
            volts = _positive_float(item.get("max_voltage"))
            amps = _positive_float(item.get("max_amperage"))
            if volts is not None and amps is not None:
                factor = math.sqrt(3.0) if pt == "AC_3_PHASE" else 1.0
                kw = (factor * volts * amps) / 1000.0

        if kw is not None and (max_kw is None or kw > max_kw):
            max_kw = kw

    if seen_ac and seen_dc:
        power_class = "MIXED"
    elif seen_dc:
        power_class = "DC"
    elif seen_ac:
        power_class = "AC"
    else:
        power_class = "UNKNOWN"

    rounded_kw = round(max_kw, 2) if max_kw is not None else None
    return power_class, rounded_kw, classify_power_band(rounded_kw)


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


def _ensure_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _classify_gap_kind(
    gap_start: datetime,
    gap_end: datetime,
    sorted_archive_slots: Sequence[datetime],
) -> str:
    """Return 'evse_absent' if any archive slot fell in [gap_start, gap_end), else 'archive_gap'."""
    if not sorted_archive_slots:
        return "archive_gap"
    idx = bisect_left(sorted_archive_slots, gap_start)
    if idx < len(sorted_archive_slots) and sorted_archive_slots[idx] < gap_end:
        return "evse_absent"
    return "archive_gap"


def _empty_intervals_df() -> pl.DataFrame:
    return pl.DataFrame(schema=_INTERVALS_PL_SCHEMA)


def _uptime_bucket_expr() -> pl.Expr:
    return (
        pl.when(pl.col("interval_kind") != "observed")
        .then(pl.lit("unobserved"))
        .when(pl.col("status").is_in(list(_UP_STATUSES)))
        .then(pl.lit("up"))
        .when(pl.col("status").is_in(list(_DOWN_STATUSES)))
        .then(pl.lit("down"))
        .when(pl.col("status") == "UNKNOWN")
        .then(pl.lit("ocpi_unknown"))
        .when(pl.col("status").is_in(list(_NOT_LIVE_STATUSES)))
        .then(pl.lit("not_live"))
        .otherwise(pl.lit("invalid"))
    )


def _build_gap_df(
    raw_gaps: pl.DataFrame,
    sorted_archive_slots: Sequence[datetime],
) -> pl.DataFrame:
    if raw_gaps.is_empty():
        return pl.DataFrame(
            schema={
                "location_id": pl.String(),
                "evse_uid": pl.String(),
                "party_id": pl.String(),
                "interval_kind": pl.String(),
                "status": pl.String(),
                "valid_from_utc": pl.Datetime("us", "UTC"),
                "valid_to_utc": pl.Datetime("us", "UTC"),
                "slot_count": pl.Int32(),
                "last_observed_slot_utc": pl.Datetime("us", "UTC"),
                "prev_status": pl.String(),
                "is_transition_in": pl.Boolean(),
                "carried_in_from_prev_day": pl.Boolean(),
            }
        )

    kinds = [
        _classify_gap_kind(start, end, sorted_archive_slots)
        for start, end in zip(
            raw_gaps["valid_from_utc"].to_list(),
            raw_gaps["valid_to_utc"].to_list(),
            strict=True,
        )
    ]
    return raw_gaps.with_columns(
        pl.Series("interval_kind", kinds, dtype=pl.String()),
        pl.lit(None, dtype=pl.String()).alias("status"),
        pl.lit(0, dtype=pl.Int32()).alias("slot_count"),
        pl.lit(None, dtype=pl.Datetime("us", "UTC")).alias("last_observed_slot_utc"),
        pl.lit(None, dtype=pl.String()).alias("prev_status"),
        pl.lit(False, dtype=pl.Boolean()).alias("is_transition_in"),
        pl.lit(False, dtype=pl.Boolean()).alias("carried_in_from_prev_day"),
    ).select(
        "location_id",
        "evse_uid",
        "party_id",
        "interval_kind",
        "status",
        "valid_from_utc",
        "valid_to_utc",
        "slot_count",
        "last_observed_slot_utc",
        "prev_status",
        "is_transition_in",
        "carried_in_from_prev_day",
    )


def build_day_intervals(
    day: date,
    dynamic_df: pl.DataFrame,
    archive_slots: Sequence[datetime],
    *,
    prev_day_tail: pl.DataFrame | None = None,
) -> pl.DataFrame:
    """Build day-clipped SCD-2 intervals for one UTC day using vectorised Polars transforms.

    Parameters
    ----------
    day:
        Target UTC date.
    dynamic_df:
        Published matched dynamic snapshots for ``day`` with columns
        ``(location_id, evse_uid, party_id, slot_utc, status)``.
    archive_slots:
        All dynamic ``slot_utc`` timestamps captured in ``bronze.ingest_manifest`` for ``day``.
    prev_day_tail:
        Optional DataFrame with ``(location_id, evse_uid, prev_last_slot_utc, prev_status)``
        representing each charge point's final observed interval from ``day - 1``.
    """
    if dynamic_df.is_empty():
        return _empty_intervals_df()

    day_start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    day_end = day_start + timedelta(days=1)
    sorted_archive = sorted(_ensure_utc_datetime(ts) for ts in archive_slots)
    keys = ["location_id", "evse_uid"]

    # Normalise status, ensure UTC microsecond timestamps, deduplicate grain per slot.
    norm = (
        dynamic_df.select(
            pl.col("location_id").cast(pl.String()),
            pl.col("evse_uid").cast(pl.String()),
            pl.col("party_id").cast(pl.String()),
            pl.col("slot_utc").cast(pl.Datetime("us", "UTC")),
            pl.col("status")
            .cast(pl.String())
            .str.strip_chars()
            .str.to_uppercase()
            .replace("", None)
            .fill_null("MISSING")
            .alias("status"),
        )
        .filter((pl.col("slot_utc") >= pl.lit(day_start)) & (pl.col("slot_utc") < pl.lit(day_end)))
        .sort(["location_id", "evse_uid", "slot_utc"])
        .unique(subset=["location_id", "evse_uid", "slot_utc"], keep="first", maintain_order=True)
    )
    if norm.is_empty():
        return _empty_intervals_df()

    # Window lookahead across observations for each charge point.
    cadence_td = timedelta(seconds=CADENCE_SEC)
    gap_td = timedelta(seconds=GAP_THRESHOLD_SEC)

    with_next = norm.with_columns(
        pl.col("slot_utc").shift(-1).over(keys).alias("next_slot"),
        pl.int_range(0, pl.len()).over(keys).alias("_obs_idx"),
    ).with_columns(
        (pl.col("next_slot") - pl.col("slot_utc")).alias("_delta_next"),
        pl.min_horizontal(
            pl.col("slot_utc") + pl.lit(cadence_td),
            pl.lit(day_end, dtype=pl.Datetime("us", "UTC")),
        ).alias("_slot_plus_cadence"),
    )

    is_continuous_next = pl.col("next_slot").is_not_null() & (
        pl.col("_delta_next") <= pl.lit(gap_td)
    )
    with_spans = with_next.with_columns(
        pl.when(is_continuous_next)
        .then(pl.col("next_slot"))
        .otherwise(pl.col("_slot_plus_cadence"))
        .alias("valid_to_utc")
    )

    # Leading edge per charge point against optional prev_day_tail.
    first_obs = with_spans.filter(pl.col("_obs_idx") == 0).select(
        "location_id", "evse_uid", "party_id", "slot_utc", "status"
    )
    if prev_day_tail is not None and not prev_day_tail.is_empty():
        tail_norm = (
            prev_day_tail.select(
                pl.col("location_id").cast(pl.String()),
                pl.col("evse_uid").cast(pl.String()),
                pl.col("prev_last_slot_utc").cast(pl.Datetime("us", "UTC")),
                pl.col("prev_status").cast(pl.String()).str.strip_chars().str.to_uppercase(),
            )
            .filter(
                pl.col("prev_last_slot_utc").is_not_null() & pl.col("prev_status").is_not_null()
            )
            .unique(subset=keys, keep="last")
        )
        first_joined = first_obs.join(tail_norm, on=keys, how="left")
    else:
        first_joined = first_obs.with_columns(
            pl.lit(None, dtype=pl.Datetime("us", "UTC")).alias("prev_last_slot_utc"),
            pl.lit(None, dtype=pl.String()).alias("prev_status"),
        )

    valid_carry = (
        pl.col("prev_last_slot_utc").is_not_null()
        & (pl.col("slot_utc") > pl.col("prev_last_slot_utc"))
        & ((pl.col("slot_utc") - pl.col("prev_last_slot_utc")) <= pl.lit(gap_td))
    )

    # Midnight direct hit (slot_utc == day_start) metadata for the first observation.
    midnight_meta = (
        first_joined.filter(pl.col("slot_utc") == pl.lit(day_start))
        .with_columns(
            (valid_carry & (pl.col("status") == pl.col("prev_status"))).alias("_mid_carried_in"),
            (valid_carry & (pl.col("status") != pl.col("prev_status"))).alias("_mid_transition_in"),
            pl.when(valid_carry & (pl.col("status") != pl.col("prev_status")))
            .then(pl.col("prev_status"))
            .otherwise(pl.lit(None, dtype=pl.String()))
            .alias("_mid_prev_status"),
        )
        .select(
            "location_id", "evse_uid", "_mid_carried_in", "_mid_transition_in", "_mid_prev_status"
        )
    )

    # Leading observed carry-over when slot_utc > day_start and prev_day_tail bridges midnight.
    leading_carry_spans = first_joined.filter(
        (pl.col("slot_utc") > pl.lit(day_start)) & valid_carry
    ).select(
        "location_id",
        "evse_uid",
        "party_id",
        pl.col("prev_status").alias("status"),
        pl.lit(day_start, dtype=pl.Datetime("us", "UTC")).alias("valid_from_utc"),
        pl.col("slot_utc").alias("valid_to_utc"),
        pl.lit(0, dtype=pl.Int32()).alias("slot_count"),
        pl.lit(None, dtype=pl.Datetime("us", "UTC")).alias("last_observed_slot_utc"),
        pl.lit(True, dtype=pl.Boolean()).alias("_carried_in"),
        pl.lit(False, dtype=pl.Boolean()).alias("_mid_transition_in"),
        pl.lit(None, dtype=pl.String()).alias("_mid_prev_status"),
    )

    # Leading gap spans when slot_utc > day_start AND no valid carry-over bridges midnight.
    leading_gaps = first_joined.filter(
        (pl.col("slot_utc") > pl.lit(day_start)) & (~valid_carry)
    ).select(
        "location_id",
        "evse_uid",
        "party_id",
        pl.lit(day_start, dtype=pl.Datetime("us", "UTC")).alias("valid_from_utc"),
        pl.col("slot_utc").alias("valid_to_utc"),
    )

    # Interior gap spans where delta > GAP_THRESHOLD_SEC.
    interior_gaps = with_spans.filter(
        pl.col("next_slot").is_not_null() & (pl.col("_delta_next") > pl.lit(gap_td))
    ).select(
        "location_id",
        "evse_uid",
        "party_id",
        pl.col("_slot_plus_cadence").alias("valid_from_utc"),
        pl.col("next_slot").alias("valid_to_utc"),
    )

    # Trailing gap spans where the last slot + cadence ends before day_end.
    trailing_gaps = with_spans.filter(
        pl.col("next_slot").is_null() & (pl.col("_slot_plus_cadence") < pl.lit(day_end))
    ).select(
        "location_id",
        "evse_uid",
        "party_id",
        pl.col("_slot_plus_cadence").alias("valid_from_utc"),
        pl.lit(day_end, dtype=pl.Datetime("us", "UTC")).alias("valid_to_utc"),
    )

    all_raw_gaps = pl.concat([leading_gaps, interior_gaps, trailing_gaps], how="vertical")
    gap_df = _build_gap_df(all_raw_gaps, sorted_archive)

    # Prepare observed spans (real observations + any midnight carry-over bridge spans).
    obs_base = with_spans.join(midnight_meta, on=keys, how="left").select(
        "location_id",
        "evse_uid",
        "party_id",
        "status",
        pl.col("slot_utc").alias("valid_from_utc"),
        "valid_to_utc",
        pl.lit(1, dtype=pl.Int32()).alias("slot_count"),
        pl.col("slot_utc").alias("last_observed_slot_utc"),
        pl.when(pl.col("_obs_idx") == 0)
        .then(pl.col("_mid_carried_in").fill_null(False))
        .otherwise(pl.lit(False))
        .alias("_carried_in"),
        pl.when(pl.col("_obs_idx") == 0)
        .then(pl.col("_mid_transition_in").fill_null(False))
        .otherwise(pl.lit(False))
        .alias("_mid_transition_in"),
        pl.when(pl.col("_obs_idx") == 0)
        .then(pl.col("_mid_prev_status"))
        .otherwise(pl.lit(None, dtype=pl.String()))
        .alias("_mid_prev_status"),
    )

    obs_combined = (
        pl.concat([leading_carry_spans, obs_base], how="vertical")
        if not leading_carry_spans.is_empty()
        else obs_base
    ).sort(["location_id", "evse_uid", "valid_from_utc"])

    # Coalesce adjacent observed spans with identical status.
    prev_to = pl.col("valid_to_utc").shift(1).over(keys)
    prev_st = pl.col("status").shift(1).over(keys)
    is_contiguous_from_prev = prev_to.is_not_null() & (pl.col("valid_from_utc") == prev_to)
    is_same_as_prev = is_contiguous_from_prev & (pl.col("status") == prev_st)
    is_direct_flip = is_contiguous_from_prev & (pl.col("status") != prev_st)

    obs_runs = obs_combined.with_columns(
        (~is_same_as_prev).cast(pl.Int32()).cum_sum().over(keys).alias("_run_id"),
        pl.when(is_direct_flip)
        .then(prev_st)
        .when(pl.col("_mid_transition_in"))
        .then(pl.col("_mid_prev_status"))
        .otherwise(pl.lit(None, dtype=pl.String()))
        .alias("prev_status"),
        (is_direct_flip | pl.col("_mid_transition_in")).alias("is_transition_in"),
    )

    observed_df = (
        obs_runs.group_by(["location_id", "evse_uid", "_run_id"], maintain_order=True)
        .agg(
            pl.col("party_id").first(),
            pl.col("status").first(),
            pl.col("valid_from_utc").first(),
            pl.col("valid_to_utc").last(),
            pl.col("slot_count").sum().cast(pl.Int32()),
            pl.col("last_observed_slot_utc").max(),
            pl.col("prev_status").first(),
            pl.col("is_transition_in").first(),
            pl.col("_carried_in").first().alias("carried_in_from_prev_day"),
        )
        .with_columns(pl.lit("observed", dtype=pl.String()).alias("interval_kind"))
        .select(
            "location_id",
            "evse_uid",
            "party_id",
            "interval_kind",
            "status",
            "valid_from_utc",
            "valid_to_utc",
            "slot_count",
            "last_observed_slot_utc",
            "prev_status",
            "is_transition_in",
            "carried_in_from_prev_day",
        )
    )

    combined = (
        pl.concat([observed_df, gap_df], how="vertical") if not gap_df.is_empty() else observed_df
    )

    return (
        combined.with_columns(
            pl.lit(day, dtype=pl.Date()).alias("dt"),
            _uptime_bucket_expr().alias("uptime_bucket"),
            (pl.col("valid_to_utc") - pl.col("valid_from_utc"))
            .dt.total_seconds()
            .cast(pl.Int32())
            .alias("duration_sec"),
        )
        .select(list(_INTERVALS_PL_SCHEMA.keys()))
        .sort(["location_id", "evse_uid", "valid_from_utc"])
    )


def _stage_silver_inputs(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str,
) -> tuple[list[datetime], pl.DataFrame, pl.DataFrame, pl.DataFrame | None]:
    """Stage Bronze day partitions once into local DuckDB temp tables and pull into Polars."""
    bronze_ref = f"{alias}.{BRONZE_SCHEMA}"
    silver_ref = f"{alias}.{SILVER_SCHEMA}"

    archive_rows = con.execute(
        f"""
        SELECT DISTINCT slot_utc
        FROM {bronze_ref}.ingest_manifest
        WHERE dt = ? AND feed = 'dynamic'
        ORDER BY slot_utc
        """,
        [day],
    ).fetchall()
    archive_slots = [_ensure_utc_datetime(r[0]) for r in archive_rows]

    # Materialise published static EVSEs joined with static_locations (latest static slot of day).
    con.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE _sil_static_pub AS
        WITH latest_slot AS (
            SELECT MAX(slot_utc) AS slot_utc
            FROM {bronze_ref}.static_locations
            WHERE dt = ?
        ),
        pub_locs AS (
            SELECT l.slot_utc, l.location_id
            FROM {bronze_ref}.static_locations l
            JOIN latest_slot ls ON l.slot_utc = ls.slot_utc
            WHERE l.dt = ? AND l.publish IS NOT FALSE
        )
        SELECT
            e.location_id,
            e.evse_uid,
            e.evse_id,
            e.country_code,
            e.party_id,
            e.city_raw,
            e.latitude,
            e.longitude,
            e.parking_type,
            e.energy_mix_json,
            e.connector_count,
            e.connectors_json
        FROM {bronze_ref}.static_evse_snapshots e
        JOIN pub_locs p
          ON e.slot_utc = p.slot_utc AND e.location_id = p.location_id
        WHERE e.dt = ?
        """,
        [day, day, day],
    )

    # Materialise matched dynamic rows once from remote GCS Parquet into a local temp table.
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

    static_arrow = con.sql("SELECT * FROM _sil_static_pub").to_arrow_table()
    static_df = pl.from_arrow(static_arrow)
    assert isinstance(static_df, pl.DataFrame)

    dyn_arrow = con.sql(
        """
        SELECT location_id, evse_uid, party_id, slot_utc, status
        FROM _sil_dyn_matched
        """
    ).to_arrow_table()
    dynamic_df = pl.from_arrow(dyn_arrow)
    assert isinstance(dynamic_df, pl.DataFrame)

    # Per-charge-point daily dynamic quality stats (in_dynamic, stale_slot_share, has_tariff).
    stats_arrow = con.sql(
        f"""
        SELECT
            location_id,
            evse_uid,
            BOOL_OR(has_tariff) AS has_tariff_on_dt,
            CASE
                WHEN COUNT(evse_last_updated_utc) = 0 THEN NULL
                ELSE CAST(
                    SUM(
                        CASE
                            WHEN evse_last_updated_utc IS NOT NULL
                                 AND EPOCH(slot_utc - evse_last_updated_utc) > {STALE_THRESHOLD_SEC}
                            THEN 1
                            ELSE 0
                        END
                    ) AS DOUBLE
                ) / CAST(COUNT(evse_last_updated_utc) AS DOUBLE)
            END AS stale_slot_share
        FROM _sil_dyn_matched
        GROUP BY location_id, evse_uid
        """
    ).to_arrow_table()
    dyn_stats_df = pl.from_arrow(stats_arrow)
    assert isinstance(dyn_stats_df, pl.DataFrame)

    # Attach dynamic stats onto static_df for dimension enrichment.
    if not static_df.is_empty():
        if dyn_stats_df.is_empty():
            static_enriched = static_df.with_columns(
                pl.lit(False, dtype=pl.Boolean()).alias("in_dynamic_on_dt"),
                pl.lit(None, dtype=pl.Float64()).alias("stale_slot_share"),
                pl.lit(None, dtype=pl.Boolean()).alias("has_tariff_on_dt"),
            )
        else:
            dyn_stats_tagged = dyn_stats_df.with_columns(
                pl.lit(True, dtype=pl.Boolean()).alias("in_dynamic_on_dt")
            )
            static_enriched = static_df.join(
                dyn_stats_tagged, on=["location_id", "evse_uid"], how="left"
            ).with_columns(pl.col("in_dynamic_on_dt").fill_null(False))
    else:
        static_enriched = static_df

    # Optional previous-day tail from cw.silver.evse_status_intervals for midnight continuity.
    prev_day = day - timedelta(days=1)
    prev_tail_arrow = con.sql(
        f"""
        SELECT
            location_id,
            evse_uid,
            last_observed_slot_utc AS prev_last_slot_utc,
            status AS prev_status
        FROM (
            SELECT
                location_id,
                evse_uid,
                last_observed_slot_utc,
                status,
                ROW_NUMBER() OVER (
                    PARTITION BY location_id, evse_uid
                    ORDER BY valid_to_utc DESC
                ) AS rn
            FROM {silver_ref}.evse_status_intervals
            WHERE dt = ? AND interval_kind = 'observed' AND last_observed_slot_utc IS NOT NULL
        )
        WHERE rn = 1
        """,
        params=[prev_day],
    ).to_arrow_table()
    prev_tail_df = pl.from_arrow(prev_tail_arrow)
    assert isinstance(prev_tail_df, pl.DataFrame)

    return (
        archive_slots,
        static_enriched,
        dynamic_df,
        (None if prev_tail_df.is_empty() else prev_tail_df),
    )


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
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(f"DELETE FROM {intervals_ref} WHERE dt = ?", [day])
            if intervals_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {intervals_ref} SELECT * FROM _sil_intervals_stage")

            con.execute(f"DELETE FROM {dim_ref} WHERE dt = ?", [day])
            if dim_arrow.num_rows > 0:
                con.execute(f"INSERT INTO {dim_ref} SELECT * FROM _sil_dim_stage")

            con.execute(f"DELETE FROM {runs_ref} WHERE dt = ?", [day])
            con.execute(f"INSERT INTO {runs_ref} SELECT * FROM _sil_runs_stage")

            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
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
        f"SELECT status FROM {quar_runs_ref} WHERE dt = ?",
        [day],
    )
    if val_row is None:
        raise SilverPrerequisiteError(
            f"M3 validation has not run for {day.isoformat()}; "
            f"run 'chargewatch-lake validate --day {day.isoformat()}' first"
        )
    val_status = str(val_row[0])

    built_at = datetime.now(UTC)
    if val_status == "skipped_empty":
        empty_intervals = _empty_intervals_df().to_arrow()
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
        archive_slots, static_enriched, dynamic_df, prev_tail_df = _stage_silver_inputs(
            con, day, alias=alias
        )
    finally:
        con.execute("DROP TABLE IF EXISTS _sil_dyn_matched")
        con.execute("DROP TABLE IF EXISTS _sil_static_pub")

    bronze_matched_rows = dynamic_df.height
    intervals_df = build_day_intervals(
        day,
        dynamic_df,
        archive_slots,
        prev_day_tail=prev_tail_df,
    )
    dim_arrow = _build_dim_charge_points_arrow(day, static_enriched)

    interval_rows = intervals_df.height
    if interval_rows > 0:
        active_charge_points = intervals_df.select("location_id", "evse_uid").n_unique()
        transition_count = int(intervals_df["is_transition_in"].sum())
        archive_gap_intervals = int((intervals_df["interval_kind"] == "archive_gap").sum())
        evse_absent_intervals = int((intervals_df["interval_kind"] == "evse_absent").sum())
        compression_ratio: float | None = round(bronze_matched_rows / interval_rows, 2)
    else:
        active_charge_points = 0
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
