"""Command-line interface for ChargeWatch Bronze, M3 Contracts, and Silver batch processing."""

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
from chargewatch_lake.catalog import connect_ducklake, init_lake_schemas
from chargewatch_lake.contracts import ContractViolationError
from chargewatch_lake.settings import LakeSettings
from chargewatch_lake.silver import SilverPrerequisiteError, build_silver_day
from chargewatch_lake.validate import validate_day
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
        description="ChargeWatch Bronze, M3 Contracts, and Silver DuckLake batch runner",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create bronze, quarantine, and silver schemas and DuckLake tables")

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

    validate_parser = sub.add_parser(
        "validate",
        help="Run M3 Pydantic contracts and populate DuckLake quarantine tables for one UTC day",
    )
    validate_parser.add_argument(
        "--day",
        required=True,
        type=_parse_day,
        help="UTC date to validate (YYYY-MM-DD, 'yesterday', or 'today')",
    )
    validate_parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Optional local directory backing the raw archive instead of GCS",
    )
    validate_parser.add_argument(
        "--bronze-only",
        action="store_true",
        help="Skip raw archive envelope checks and validate Bronze tables only",
    )

    silver_parser = sub.add_parser(
        "silver",
        help="Build Silver SCD-2 status intervals and charge-point dimensions for one UTC day",
    )
    silver_parser.add_argument(
        "--day",
        required=True,
        type=_parse_day,
        help="UTC date to build (YYYY-MM-DD, 'yesterday', or 'today')",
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
            init_lake_schemas(con)
            print(json.dumps({"event": "bronze_init", "status": "ok"}))
            return 0

        if args.command == "load":
            init_lake_schemas(con)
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

        if args.command == "validate":
            init_lake_schemas(con)
            raw_store = None if args.bronze_only else _make_raw_store(settings, args.raw_dir)
            try:
                val_result = validate_day(
                    con,
                    args.day,
                    raw_store=raw_store,
                    raw_prefix=settings.raw_prefix,
                )
            except ContractViolationError as exc:
                print(
                    json.dumps(
                        {
                            "event": "m3_validate",
                            "day": args.day.isoformat(),
                            "status": "failed_contract",
                            "error": str(exc),
                        }
                    ),
                    file=sys.stderr,
                )
                return 1
            print(json.dumps({"event": "m3_validate", **val_result.to_dict()}))
            return 0

        if args.command == "silver":
            init_lake_schemas(con)
            try:
                silver_result = build_silver_day(con, args.day)
            except SilverPrerequisiteError as exc:
                print(
                    json.dumps(
                        {
                            "event": "silver_build",
                            "day": args.day.isoformat(),
                            "status": "failed_prerequisite",
                            "error": str(exc),
                        }
                    ),
                    file=sys.stderr,
                )
                return 1
            print(json.dumps({"event": "silver_build", **silver_result.to_dict()}))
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
