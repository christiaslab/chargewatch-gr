"""Command-line interface for ChargeWatch Bronze / DuckLake batch processing."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from chargewatch_lake.bronze import (
    GCSRawStore,
    LocalRawStore,
    RawStore,
    bronze_status,
    load_day,
)
from chargewatch_lake.catalog import connect_ducklake, init_bronze_schema
from chargewatch_lake.settings import LakeSettings
from chargewatch_raw.layout import Feed


def _parse_day(value: str) -> date:
    cleaned = value.strip().lower()
    if cleaned == "yesterday":
        return datetime.now(UTC).date() - timedelta(days=1)
    if cleaned == "today":
        return datetime.now(UTC).date()
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid --day value {value!r}: expected YYYY-MM-DD, 'yesterday', or 'today'"
        ) from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chargewatch-lake",
        description="ChargeWatch Bronze / DuckLake batch loader",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create the bronze schema and DuckLake tables idempotently")

    load_parser = sub.add_parser("load", help="Load one UTC day from raw into Bronze DuckLake")
    load_parser.add_argument(
        "--day",
        required=True,
        type=_parse_day,
        help="UTC date to load (YYYY-MM-DD, 'yesterday', or 'today')",
    )
    load_parser.add_argument(
        "--feed",
        choices=("dynamic", "static", "all"),
        default="all",
        help="Feed to load (default: all, runs static then dynamic)",
    )
    load_parser.add_argument(
        "--force",
        action="store_true",
        help="Replace the day partition even when ingest_manifest is already up to date",
    )
    load_parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Optional local directory backing the raw archive instead of GCS",
    )

    status_parser = sub.add_parser("status", help="Show recent Bronze load status")
    status_parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Maximum number of recent days to report (default: 7)",
    )
    return parser


def _make_raw_store(settings: LakeSettings, raw_dir: Path | None) -> RawStore:
    if raw_dir is not None:
        return LocalRawStore(raw_dir)
    if not settings.raw_bucket.strip():
        raise ValueError("Set CHARGEWATCH_RAW_BUCKET or pass --raw-dir")
    return GCSRawStore(settings.raw_bucket.strip())


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    settings = LakeSettings()
    settings.ensure_distinct_gcs_buckets()
    catalog_target = settings.resolve_catalog_target()

    con = connect_ducklake(catalog_target, settings.lake_data_path)
    try:
        if args.command == "init":
            init_bronze_schema(con)
            print(json.dumps({"event": "bronze_init", "status": "ok"}))
            return 0

        if args.command == "load":
            init_bronze_schema(con)
            raw_store = _make_raw_store(settings, args.raw_dir)
            feeds: tuple[Feed, ...] = ("static", "dynamic") if args.feed == "all" else (args.feed,)
            for feed in feeds:
                result = load_day(
                    con,
                    raw_store,
                    feed,
                    args.day,
                    raw_prefix=settings.raw_prefix,
                    force=args.force,
                )
                print(json.dumps({"event": "bronze_load", **result.to_dict()}))
            return 0

        if args.command == "status":
            summary = bronze_status(con, days=args.days)
            print(json.dumps({"event": "bronze_status", "entries": summary}))
            return 0

        parser.error(f"unknown command: {args.command}")
        return 2
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
