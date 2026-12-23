"""Shared raw archive, Silver and real-fixture helpers for packages/lake tests."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "dashboard" / "tests" / "fixtures"


def zip_json(payload: object, *, filename: str = "feed.json", bom: bool = True) -> bytes:
    """Encode a JSON payload as a compressed .json.zip archive."""
    return zip_text(json.dumps(payload), filename=filename, bom=bom)


def zip_text(text: str, *, filename: str = "feed.json", bom: bool = True) -> bytes:
    """Compress text as the only member of a .json.zip archive."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(filename, text.encode("utf-8-sig" if bom else "utf-8"))
    return buf.getvalue()


def zip_fixture(name: str) -> bytes:
    """Zip one real JSON fixture from dashboard/tests/fixtures/ with UTF-8 BOM."""
    text = (FIXTURES_DIR / name).read_text(encoding="utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text.encode("utf-8-sig"))
    return buf.getvalue()


def write_raw(raw_root: Path, obj_name: str, payload: bytes) -> None:
    """Write raw bytes under a local RawStore root, creating parent directories."""
    target = raw_root / obj_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)


# What each status, or cause of a gap, counts as in Silver.
SPAN_BUCKETS = {
    "AVAILABLE": "up",
    "CHARGING": "up",
    "OUTOFORDER": "down",
    "INOPERATIVE": "down",
    "BLOCKED": "down",
    "UNKNOWN": "ocpi_unknown",
    "PLANNED": "not_live",
    "MISSING": "invalid",
    "archive_gap": "unobserved",
    "evse_absent": "unobserved",
}


class Point(NamedTuple):
    """One charge point on one Silver day: its spans are (status or gap cause, seconds)."""

    location: str
    spans: list[tuple[str, int]]
    party: str = "AAA"
    power: str = "AC"
    city: str = "Athens"
    region: str = "EL30"
    stale_share: float | None = 0.0
    tariff: bool = True


def write_silver_day(
    con: duckdb.DuckDBPyConnection,
    day: date,
    points: list[Point],
    *,
    final: bool = True,
    status: str = "built",
) -> None:
    """Replace one Silver day with the given charge points, without Bronze or validation."""
    for table in ("evse_status_intervals", "dim_charge_points", "silver_runs"):
        con.execute(f"DELETE FROM cw.silver.{table} WHERE dt = ?", [day])
    midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
    for point in points:
        con.execute(
            """
            INSERT INTO cw.silver.dim_charge_points BY NAME
            SELECT ? AS dt, ? AS location_id, 'E1' AS evse_uid, ? AS party_id, ? AS city_latin,
                   ? AS elstat_region_code, ? || ' name' AS elstat_region_name,
                   ? AS power_class, '7.4-22kW' AS power_band, 1 AS connector_count,
                   TRUE AS in_dynamic_on_dt, ? AS stale_slot_share, ? AS has_tariff_on_dt
            """,
            [
                day,
                point.location,
                point.party,
                point.city,
                point.region,
                point.region,
                point.power,
                point.stale_share,
                point.tariff,
            ],
        )
        start = midnight
        for index, (label, seconds) in enumerate(point.spans):
            gap = label in ("archive_gap", "evse_absent")
            con.execute(
                """
                INSERT INTO cw.silver.evse_status_intervals BY NAME
                SELECT ? AS dt, ? AS location_id, 'E1' AS evse_uid, ? AS party_id,
                       ? AS interval_kind, ? AS status, ? AS uptime_bucket,
                       ?::TIMESTAMPTZ AS valid_from_utc, ?::TIMESTAMPTZ AS valid_to_utc,
                       ? AS duration_sec, 1 AS slot_count, ? AS is_transition_in,
                       FALSE AS carried_in_from_prev_day
                """,
                [
                    day,
                    point.location,
                    point.party,
                    label if gap else "observed",
                    None if gap else label,
                    SPAN_BUCKETS[label],
                    start,
                    start + timedelta(seconds=seconds),
                    seconds,
                    index > 0 and not gap,
                ],
            )
            start += timedelta(seconds=seconds)
    con.execute(
        """
        INSERT INTO cw.silver.silver_runs BY NAME
        SELECT ? AS dt, ? AS status, 144 AS archive_slot_count, ? AS published_charge_points,
               ? AS active_charge_points, 0 AS interval_rows, 0 AS transition_count,
               0 AS archive_gap_intervals, 0 AS evse_absent_intervals, 0 AS bronze_matched_rows,
               now() AS built_at_utc, '{"rules": 1}' AS input_revision, ? AS is_final
        """,
        [day, status, len(points), len(points), final],
    )
