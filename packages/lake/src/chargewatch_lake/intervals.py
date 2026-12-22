"""Pure Polars builder for day-clipped status intervals; no catalog or storage access."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta

import polars as pl

CADENCE_SEC = 600
GAP_THRESHOLD_SEC = 1200  # > 2 * 10-min cadence emits an explicit unobserved gap
DAY_SECONDS = 86400


_UP_STATUSES = frozenset({"AVAILABLE", "CHARGING", "RESERVED"})
_DOWN_STATUSES = frozenset({"OUTOFORDER", "INOPERATIVE", "BLOCKED"})
_NOT_LIVE_STATUSES = frozenset({"PLANNED", "REMOVED"})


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


def ensure_utc_datetime(value: datetime) -> datetime:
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
        return empty_intervals_df()

    day_start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    day_end = day_start + timedelta(days=1)
    sorted_archive = sorted(ensure_utc_datetime(ts) for ts in archive_slots)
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
        return empty_intervals_df()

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
