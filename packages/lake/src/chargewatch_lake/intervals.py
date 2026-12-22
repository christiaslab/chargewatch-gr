"""Pure Polars builder for day-clipped status intervals; no catalog or storage access."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

import polars as pl

from chargewatch_lake.contracts import normalize_status

CADENCE_SEC = 600
GAP_THRESHOLD_SEC = 1200  # > 2 * 10-min cadence emits an explicit unobserved gap
DAY_SECONDS = 86400

_CADENCE = timedelta(seconds=CADENCE_SEC)
_GAP_THRESHOLD = timedelta(seconds=GAP_THRESHOLD_SEC)

# Observations this far outside a day can still decide its first and last minutes.
LOOKBACK = _GAP_THRESHOLD
LOOKAHEAD = _GAP_THRESHOLD - _CADENCE

_UP_STATUSES = frozenset({"AVAILABLE", "CHARGING", "RESERVED"})
_DOWN_STATUSES = frozenset({"OUTOFORDER", "INOPERATIVE", "BLOCKED"})
_NOT_LIVE_STATUSES = frozenset({"PLANNED", "REMOVED"})

_KEYS = ["location_id", "evse_uid"]
_TS = pl.Datetime("us", "UTC")

_INTERVALS_PL_SCHEMA: dict[str, pl.DataType] = {
    "dt": pl.Date(),
    "location_id": pl.String(),
    "evse_uid": pl.String(),
    "party_id": pl.String(),
    "interval_kind": pl.String(),
    "status": pl.String(),
    "uptime_bucket": pl.String(),
    "valid_from_utc": _TS,
    "valid_to_utc": _TS,
    "duration_sec": pl.Int32(),
    "slot_count": pl.Int32(),
    "last_observed_slot_utc": _TS,
    "prev_status": pl.String(),
    "is_transition_in": pl.Boolean(),
    "carried_in_from_prev_day": pl.Boolean(),
}


def ensure_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Return the first instant of ``day`` and of the next day, in UTC."""
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


def empty_intervals_df() -> pl.DataFrame:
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


def _split_gap(
    start: datetime, end: datetime, archive_slots: frozenset[datetime]
) -> list[tuple[str, datetime, datetime]]:
    """Split ``[start, end)`` by cause: a slot in the archive is the charge point's own absence."""
    pieces: list[tuple[str, datetime, datetime]] = []
    cursor = start
    while cursor < end:
        slot = datetime.fromtimestamp(cursor.timestamp() // CADENCE_SEC * CADENCE_SEC, tz=UTC)
        until = min(slot + _CADENCE, end)
        kind = "evse_absent" if slot in archive_slots else "archive_gap"
        if pieces and pieces[-1][0] == kind:
            pieces[-1] = (kind, pieces[-1][1], until)
        else:
            pieces.append((kind, cursor, until))
        cursor = until
    return pieces


def _observed_spans(
    observations: pl.DataFrame, points: pl.DataFrame, day_start: datetime, day_end: datetime
) -> pl.DataFrame:
    """Turn observations into status runs, clipped to the day."""
    statuses = observations["status"].cast(pl.String()).unique().to_list()
    status_map = {raw: normalize_status(raw) or "MISSING" for raw in statuses}
    obs = (
        observations.select(
            *(pl.col(key).cast(pl.String()) for key in _KEYS),
            pl.col("slot_utc").cast(_TS),
            pl.col("status").cast(pl.String()).replace_strict(status_map, return_dtype=pl.String()),
        )
        .filter(
            pl.col("slot_utc").is_between(day_start - LOOKBACK, day_end + LOOKAHEAD, closed="both")
        )
        .join(points, on=_KEYS, how="inner")
        .sort([*_KEYS, "slot_utc", "status"])
        .unique(subset=[*_KEYS, "slot_utc"], keep="first", maintain_order=True)
    )

    # Continuity is decided before clipping, so midnight follows the same rule as noon.
    slot = pl.col("slot_utc")
    next_slot = slot.shift(-1).over(_KEYS)
    follows = (slot - slot.shift(1).over(_KEYS) <= _GAP_THRESHOLD).fill_null(False)
    prev_status = pl.col("status").shift(1).over(_KEYS)
    changed = follows & (pl.col("status") != prev_status)
    in_day = slot >= day_start
    spans = (
        obs.with_columns(
            pl.max_horizontal(slot, pl.lit(day_start, dtype=_TS)).alias("valid_from_utc"),
            pl.min_horizontal(
                pl.when(next_slot - slot <= _GAP_THRESHOLD)
                .then(next_slot)
                .otherwise(slot + _CADENCE),
                pl.lit(day_end, dtype=_TS),
            ).alias("valid_to_utc"),
            in_day.cast(pl.Int32()).alias("slot_count"),
            pl.when(in_day).then(slot).alias("last_observed_slot_utc"),
            pl.when(changed & in_day).then(prev_status).alias("prev_status"),
            (changed & in_day).alias("is_transition_in"),
            (~in_day | ((slot == day_start) & follows & ~changed)).alias(
                "carried_in_from_prev_day"
            ),
        )
        .filter(pl.col("valid_from_utc") < pl.col("valid_to_utc"))
        .with_columns(
            (
                (pl.col("valid_from_utc") == pl.col("valid_to_utc").shift(1).over(_KEYS))
                & (pl.col("status") == pl.col("status").shift(1).over(_KEYS))
            )
            .fill_null(False)
            .not_()
            .cum_sum()
            .over(_KEYS)
            .alias("_run")
        )
    )
    return (
        spans.group_by([*_KEYS, "_run"], maintain_order=True)
        .agg(
            pl.col("party_id").first(),
            pl.col("status").first(),
            pl.col("valid_from_utc").first(),
            pl.col("valid_to_utc").last(),
            pl.col("slot_count").sum().cast(pl.Int32()),
            pl.col("last_observed_slot_utc").max(),
            pl.col("prev_status").first(),
            pl.col("is_transition_in").first(),
            pl.col("carried_in_from_prev_day").first(),
        )
        .drop("_run")
        .with_columns(pl.lit("observed").alias("interval_kind"))
    )


def _unobserved_spans(
    observed: pl.DataFrame,
    points: pl.DataFrame,
    archive_slots: Sequence[datetime],
    day_start: datetime,
    day_end: datetime,
) -> pl.DataFrame:
    """Return the rest of the day for every charge point, split by cause."""
    # A closing marker at day_end turns the trailing gap, and a full-day absence, into
    # ordinary gaps between two rows.
    markers = points.with_columns(
        pl.lit(day_end, dtype=_TS).alias("valid_from_utc"),
        pl.lit(day_end, dtype=_TS).alias("valid_to_utc"),
    )
    bounds = [*_KEYS, "party_id", "valid_from_utc", "valid_to_utc"]
    gaps = (
        pl.concat([observed.select(bounds), markers.select(bounds)])
        .sort([*_KEYS, "valid_from_utc", "valid_to_utc"])
        .select(
            *_KEYS,
            "party_id",
            pl.col("valid_to_utc").shift(1).over(_KEYS).fill_null(day_start).alias("gap_from"),
            pl.col("valid_from_utc").alias("gap_to"),
        )
        .filter(pl.col("gap_from") < pl.col("gap_to"))
    )

    # Charge points share gaps, above all the full day, so each distinct one is split once.
    slots = frozenset(ensure_utc_datetime(ts) for ts in archive_slots)
    pieces = [
        (gap_from, gap_to, *piece)
        for gap_from, gap_to in gaps.select("gap_from", "gap_to").unique().iter_rows()
        for piece in _split_gap(gap_from, gap_to, slots)
    ]
    split = pl.DataFrame(
        pieces,
        schema={
            "gap_from": _TS,
            "gap_to": _TS,
            "interval_kind": pl.String(),
            "valid_from_utc": _TS,
            "valid_to_utc": _TS,
        },
        orient="row",
    )
    return gaps.join(split, on=["gap_from", "gap_to"], how="inner").with_columns(
        pl.lit(None, dtype=pl.String()).alias("status"),
        pl.lit(0, dtype=pl.Int32()).alias("slot_count"),
        pl.lit(None, dtype=_TS).alias("last_observed_slot_utc"),
        pl.lit(None, dtype=pl.String()).alias("prev_status"),
        pl.lit(False).alias("is_transition_in"),
        pl.lit(False).alias("carried_in_from_prev_day"),
    )


def build_day_intervals(
    day: date,
    charge_points: pl.DataFrame,
    observations: pl.DataFrame,
    archive_slots: Sequence[datetime],
) -> pl.DataFrame:
    """Build intervals that cover all of ``day`` for every published charge point.

    Parameters
    ----------
    day:
        Target UTC date.
    charge_points:
        Published charge points of the day, one row each, with columns
        ``(location_id, evse_uid, party_id)``. The operator comes from here.
    observations:
        Dynamic snapshots with columns ``(location_id, evse_uid, slot_utc, status)``. They
        reach ``LOOKBACK`` before the day and ``LOOKAHEAD`` after it; anything further is
        ignored.
    archive_slots:
        Dynamic slots of the day that are in the archive and passed the raw contract.
    """
    if charge_points.is_empty():
        return empty_intervals_df()
    day_start, day_end = day_bounds(day)
    points = charge_points.select(
        *(pl.col(name).cast(pl.String()) for name in [*_KEYS, "party_id"])
    )
    observed = _observed_spans(observations, points, day_start, day_end)
    unobserved = _unobserved_spans(observed, points, archive_slots, day_start, day_end)

    columns = [name for name in _INTERVALS_PL_SCHEMA if name in observed.columns]
    return (
        pl.concat([observed.select(columns), unobserved.select(columns)])
        .with_columns(
            pl.lit(day, dtype=pl.Date()).alias("dt"),
            _uptime_bucket_expr().alias("uptime_bucket"),
            (pl.col("valid_to_utc") - pl.col("valid_from_utc"))
            .dt.total_seconds()
            .cast(pl.Int32())
            .alias("duration_sec"),
        )
        .select(list(_INTERVALS_PL_SCHEMA))
        .sort([*_KEYS, "valid_from_utc"])
    )
