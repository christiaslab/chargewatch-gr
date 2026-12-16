#!/usr/bin/env python3
"""Read-only health and archive gap analyzer for the production chargewatch logger.

Runs only read-only gcloud inspection commands (scheduler list, Cloud Run describe,
and Cloud Storage listing) plus pure offline analysis of 10-minute dynamic slots,
daily static partitions, and byte-size outliers.

Usage:
    python3 tools/logger_health.py --days 7

Exit 0 on PASS, 1 on FAIL, 2 on error.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any

UTC = timezone.utc  # noqa: UP017 (runs on macOS system Python 3.9 via logger-check skill)

EXPECTED_SCHEDULER_JOBS = (
    "chargewatch-logger-dynamic",
    "chargewatch-logger-static",
)
DYNAMIC_STEP = timedelta(minutes=10)
OUTLIER_LOW_RATIO = 0.5
OUTLIER_HIGH_RATIO = 1.5
GCLOUD_TIMEOUT_SECONDS = 60
IDENTIFIER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
PREFIX_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _floor_10min(dt: datetime) -> datetime:
    utc = _as_utc(dt)
    return utc.replace(minute=(utc.minute // 10) * 10, second=0, microsecond=0)


def _validate_identifier(flag: str, value: str) -> str:
    if not IDENTIFIER_PATTERN.fullmatch(value) or ".." in value:
        raise ValueError(f"invalid {flag}: {value!r}")
    return value


def _validate_prefix(value: str) -> str:
    if not value or value.startswith(("/", "-")) or value.endswith("/") or "//" in value:
        raise ValueError(f"invalid --prefix: {value!r}")
    for segment in value.split("/"):
        if segment in {"", ".", ".."} or ".." in segment:
            raise ValueError(f"invalid --prefix: {value!r}")
        if not PREFIX_SEGMENT_PATTERN.fullmatch(segment):
            raise ValueError(f"invalid --prefix: {value!r}")
    return value


def compute_window(now_utc: datetime, days: int) -> tuple[datetime, datetime, date, date]:
    """Compute ``(start_utc, end_utc, static_start_day, static_end_day)`` for a lookback."""
    if days < 1:
        raise ValueError("days must be >= 1")
    utc_now = _as_utc(now_utc)
    end_utc = _floor_10min(utc_now) - DYNAMIC_STEP
    start_utc = end_utc - timedelta(days=days) + DYNAMIC_STEP
    static_end_day = utc_now.date() - timedelta(days=1) if utc_now.hour < 4 else utc_now.date()
    static_start_day = static_end_day - timedelta(days=days - 1)
    return (start_utc, end_utc, static_start_day, static_end_day)


def parse_scheduler_jobs(output: str) -> dict[str, str]:
    """Parse ``gcloud scheduler jobs list --format=json`` into ``{short_name: state}``."""
    stripped = output.strip()
    if not stripped:
        return {}
    payload = json.loads(stripped)
    if not isinstance(payload, list):
        raise ValueError("scheduler jobs JSON must be a list")
    jobs: dict[str, str] = {}
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        raw_name = str(entry.get("name", "")).strip()
        if not raw_name:
            continue
        short_name = raw_name.rsplit("/", 1)[-1]
        state = str(entry.get("state", "UNKNOWN")).strip() or "UNKNOWN"
        jobs[short_name] = state
    return jobs


def parse_run_service(output: str) -> tuple[str, bool]:
    """Parse ``gcloud run services describe --format=json`` into ``(revision, ready)``."""
    payload = json.loads(output)
    if not isinstance(payload, dict):
        raise ValueError("Cloud Run service JSON must be an object")
    status = payload.get("status")
    if not isinstance(status, dict):
        return ("", False)
    revision = str(
        status.get("latestReadyRevisionName") or status.get("latestCreatedRevisionName") or ""
    ).strip()
    conditions = status.get("conditions")
    ready = False
    if isinstance(conditions, list):
        for cond in conditions:
            if isinstance(cond, dict) and cond.get("type") == "Ready":
                ready = str(cond.get("status", "")).strip().lower() == "true"
                break
    return (revision, ready)


def analyze_dynamic_listing(
    listing_text: str,
    start_utc: datetime,
    end_utc: datetime,
    prefix: str = "raw",
) -> dict[str, Any]:
    """Analyze ``gcloud storage ls -l`` output for 10-minute dynamic archive slots."""
    start_slot = _floor_10min(start_utc)
    end_slot = _floor_10min(end_utc)
    if start_slot > end_slot:
        raise ValueError("start_utc must be on or before end_utc")

    clean_prefix = _validate_prefix(prefix)
    pattern = re.compile(
        rf"^\s*(\d+)\s+\S+\s+gs://[^/]+/{re.escape(clean_prefix)}"
        r"/dynamic/dt=(\d{4}-\d{2}-\d{2})/(\d{8}T\d{4}Z)\.json\.zip\s*$"
    )

    found_sizes: dict[datetime, int] = {}
    for line in listing_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("TOTAL:"):
            continue
        match = pattern.match(stripped)
        if not match:
            continue
        size_bytes = int(match.group(1))
        dt_part = match.group(2)
        slot_token = match.group(3)
        try:
            slot_dt = datetime.strptime(slot_token, "%Y%m%dT%H%MZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        if slot_dt.minute % 10 != 0 or slot_dt.strftime("%Y-%m-%d") != dt_part:
            continue
        if start_slot <= slot_dt <= end_slot:
            found_sizes[slot_dt] = size_bytes

    expected_slots: list[datetime] = []
    cursor = start_slot
    while cursor <= end_slot:
        expected_slots.append(cursor)
        cursor += DYNAMIC_STEP

    missing_slots = [
        slot.strftime("%Y-%m-%dT%H:%MZ") for slot in expected_slots if slot not in found_sizes
    ]

    if found_sizes:
        sizes = list(found_sizes.values())
        size_min: int | None = min(sizes)
        size_median: float | None = float(statistics.median(sizes))
        size_max: int | None = max(sizes)
        low_bound = size_median * OUTLIER_LOW_RATIO
        high_bound = size_median * OUTLIER_HIGH_RATIO
        outliers = [
            {"slot": slot.strftime("%Y-%m-%dT%H:%MZ"), "size": size}
            for slot, size in sorted(found_sizes.items())
            if size <= 0 or size < low_bound or size > high_bound
        ]
    else:
        size_min = None
        size_median = None
        size_max = None
        outliers = []

    return {
        "expected": len(expected_slots),
        "found": len(found_sizes),
        "missing_count": len(missing_slots),
        "missing_slots": missing_slots,
        "size_min": size_min,
        "size_median": size_median,
        "size_max": size_max,
        "outlier_count": len(outliers),
        "outliers": outliers,
    }


def analyze_static_listing(
    listing_text: str,
    start_day: date,
    end_day: date,
    prefix: str = "raw",
) -> dict[str, Any]:
    """Analyze ``gcloud storage ls -l`` output for daily static archive objects."""
    if start_day > end_day:
        raise ValueError("start_day must be on or before end_day")

    clean_prefix = _validate_prefix(prefix)
    pattern = re.compile(
        rf"^\s*(\d+)\s+\S+\s+gs://[^/]+/{re.escape(clean_prefix)}"
        r"/static/dt=(\d{4}-\d{2}-\d{2})/(\d{8}T\d{4}Z)\.json\.zip\s*$"
    )

    found_days: dict[date, list[int]] = {}
    for line in listing_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("TOTAL:"):
            continue
        match = pattern.match(stripped)
        if not match:
            continue
        size_bytes = int(match.group(1))
        dt_part = match.group(2)
        slot_token = match.group(3)
        try:
            slot_dt = datetime.strptime(slot_token, "%Y%m%dT%H%MZ").replace(tzinfo=UTC)
            partition_day = date.fromisoformat(dt_part)
        except ValueError:
            continue
        if slot_dt.minute % 10 != 0 or slot_dt.date() != partition_day:
            continue
        if start_day <= partition_day <= end_day:
            found_days.setdefault(partition_day, []).append(size_bytes)

    expected_days: list[date] = []
    cursor = start_day
    while cursor <= end_day:
        expected_days.append(cursor)
        cursor += timedelta(days=1)

    missing_days = [day.isoformat() for day in expected_days if day not in found_days]
    duplicate_days = [
        day.isoformat() for day, sizes in sorted(found_days.items()) if len(sizes) > 1
    ]

    if found_days:
        all_sizes = [size for sizes in found_days.values() for size in sizes]
        size_min: int | None = min(all_sizes)
        size_median: float | None = float(statistics.median(all_sizes))
        size_max: int | None = max(all_sizes)
        low_bound = size_median * OUTLIER_LOW_RATIO
        high_bound = size_median * OUTLIER_HIGH_RATIO
        outliers = [
            {"day": day.isoformat(), "size": size}
            for day, sizes in sorted(found_days.items())
            for size in sizes
            if size <= 0 or size < low_bound or size > high_bound
        ]
    else:
        size_min = None
        size_median = None
        size_max = None
        outliers = []

    return {
        "expected": len(expected_days),
        "found": len(found_days),
        "missing_count": len(missing_days),
        "missing_days": missing_days,
        "duplicate_day_count": len(duplicate_days),
        "duplicate_days": duplicate_days,
        "size_min": size_min,
        "size_median": size_median,
        "size_max": size_max,
        "outlier_count": len(outliers),
        "outliers": outliers,
    }


def evaluate_health(
    scheduler: dict[str, str],
    revision: str,
    service_ready: bool,
    dynamic: dict[str, Any],
    static: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate overall logger health from scheduler, service, and archive summaries."""
    issues: list[str] = []

    for job_name in EXPECTED_SCHEDULER_JOBS:
        state = scheduler.get(job_name)
        if state != "ENABLED":
            issues.append(f"scheduler job {job_name} is {state or 'MISSING'}, expected ENABLED")

    if not service_ready:
        issues.append("cloud run service is not ready")
    if not revision.strip():
        issues.append("cloud run service has no active revision")
    if int(dynamic["missing_count"]) > 0:
        issues.append(f"dynamic archive missing {dynamic['missing_count']} slots")
    if int(dynamic["outlier_count"]) > 0:
        issues.append(f"dynamic archive has {dynamic['outlier_count']} size outliers")
    if int(static["missing_count"]) > 0:
        issues.append(f"static archive missing {static['missing_count']} days")
    if int(static.get("outlier_count", 0)) > 0:
        issues.append(f"static archive has {static['outlier_count']} size outliers")
    if int(static.get("duplicate_day_count", 0)) > 0:
        issues.append(f"static archive has {static['duplicate_day_count']} duplicate days")

    return {
        "result": "PASS" if not issues else "FAIL",
        "issues": issues,
        "scheduler": scheduler,
        "service": {"revision": revision, "ready": service_ready},
        "dynamic": dynamic,
        "static": static,
    }


def _run_gcloud(args: list[str], *, allow_missing_objects: bool = False) -> str:
    result = subprocess.run(
        ["gcloud", "--quiet", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=GCLOUD_TIMEOUT_SECONDS,
    )
    if result.returncode != 0:
        if allow_missing_objects and "matched no objects" in result.stderr.lower():
            return ""
        detail = result.stderr.strip() or f"gcloud exited {result.returncode}"
        raise RuntimeError(detail)
    return result.stdout


def _day_range(start_day: date, end_day: date) -> list[date]:
    days: list[date] = []
    cursor = start_day
    while cursor <= end_day:
        days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run read-only health and archive gap checks for chargewatch-logger."
    )
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (>= 1).")
    parser.add_argument("--project", default="chargewatch-gr", help="GCP project ID.")
    parser.add_argument("--bucket", default="chargewatch-raw-gr", help="Raw archive bucket name.")
    parser.add_argument("--region", default="europe-west1", help="GCP region.")
    parser.add_argument("--service", default="chargewatch-logger", help="Cloud Run service name.")
    parser.add_argument("--prefix", default="raw", help="Bucket object prefix.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.days < 1:
            raise ValueError("--days must be >= 1")
        project = _validate_identifier("--project", args.project)
        bucket = _validate_identifier("--bucket", args.bucket)
        region = _validate_identifier("--region", args.region)
        service = _validate_identifier("--service", args.service)
        clean_prefix = _validate_prefix(args.prefix)
        start_utc, end_utc, static_start_day, static_end_day = compute_window(
            datetime.now(UTC), args.days
        )
    except ValueError as error:
        print(f"usage: {error}", file=sys.stderr)
        return 2

    try:
        scheduler_json = _run_gcloud(
            [
                "scheduler",
                "jobs",
                "list",
                "--project",
                project,
                "--location",
                region,
                "--format=json",
            ]
        )
        service_json = _run_gcloud(
            [
                "run",
                "services",
                "describe",
                service,
                "--project",
                project,
                "--region",
                region,
                "--format=json",
            ]
        )
        dynamic_lines: list[str] = []
        for day in _day_range(start_utc.date(), end_utc.date()):
            uri = f"gs://{bucket}/{clean_prefix}/dynamic/dt={day.isoformat()}/"
            listing = _run_gcloud(["storage", "ls", "-l", uri], allow_missing_objects=True)
            dynamic_lines.append(listing)

        static_lines: list[str] = []
        for day in _day_range(static_start_day, static_end_day):
            uri = f"gs://{bucket}/{clean_prefix}/static/dt={day.isoformat()}/"
            listing = _run_gcloud(["storage", "ls", "-l", uri], allow_missing_objects=True)
            static_lines.append(listing)

        scheduler = parse_scheduler_jobs(scheduler_json)
        revision, service_ready = parse_run_service(service_json)
        dynamic = analyze_dynamic_listing(
            "\n".join(dynamic_lines), start_utc, end_utc, clean_prefix
        )
        static = analyze_static_listing(
            "\n".join(static_lines), static_start_day, static_end_day, clean_prefix
        )
        report = evaluate_health(scheduler, revision, service_ready, dynamic, static)
    except subprocess.TimeoutExpired as error:
        print(f"error: gcloud timed out after {error.timeout}s", file=sys.stderr)
        return 2
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
