"""Command-line interface for ChargeWatch Bronze, M3 Contracts, Silver and Gold processing."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb

from chargewatch_lake.bronze import (
    GCSRawStore,
    LocalRawStore,
    RawStore,
    bronze_status,
    load_day,
)
from chargewatch_lake.catalog import (
    attach_gold,
    connect_ducklake,
    init_lake_schemas,
    scrub_secret_values,
)
from chargewatch_lake.contracts import ContractViolationError
from chargewatch_lake.gold import (
    GoldCheckError,
    GoldPrerequisiteError,
    build_gold,
    init_gold_schema,
)
from chargewatch_lake.settings import LakeSettings
from chargewatch_lake.silver import SilverPrerequisiteError, build_silver_day, stale_neighbours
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
        description="ChargeWatch Bronze, M3 Contracts, Silver and Gold batch runner",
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

    gold_parser = sub.add_parser(
        "gold",
        help="Write one built Silver day, and its neighbours, to the Gold tables in Postgres",
    )
    gold_parser.add_argument(
        "--day",
        required=True,
        type=_parse_day,
        help="UTC date to write (YYYY-MM-DD, 'yesterday', or 'today')",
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
            try:
                val_result = validate_day(con, args.day)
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
            exit_code = 0
            try:
                silver_result = build_silver_day(con, args.day)
                print(json.dumps({"event": "silver_build", **silver_result.to_dict()}))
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
                exit_code = 1
            # A day that can no longer be used changes its neighbours as well.
            for neighbour in stale_neighbours(con, args.day):
                rebuilt = build_silver_day(con, neighbour)
                print(json.dumps({"event": "silver_rebuild", **rebuilt.to_dict()}))
            return exit_code

        if args.command == "gold":
            init_lake_schemas(con)
            attach_gold(con, catalog_target)
            init_gold_schema(con)
            try:
                gold_results = build_gold(con, args.day)
            except (GoldPrerequisiteError, GoldCheckError) as exc:
                failure = "prerequisite" if isinstance(exc, GoldPrerequisiteError) else "check"
                print(
                    json.dumps(
                        {
                            "event": "gold_build",
                            "day": args.day.isoformat(),
                            "status": f"failed_{failure}",
                            "error": str(exc),
                        }
                    ),
                    file=sys.stderr,
                )
                return 1
            for gold_result in gold_results:
                print(json.dumps({"event": "gold_build", **gold_result.to_dict()}))
            return 0

        if args.command == "status":
            init_lake_schemas(con)
            summary = bronze_status(con, days=args.days)
            print(json.dumps({"event": "bronze_status", "entries": summary}))
            return 0

        parser.error(f"unknown command: {args.command}")
        return 2
    except duckdb.Error as exc:
        # When a Postgres connection fails, DuckDB puts the whole connection string in the error.
        raise RuntimeError(
            f"{type(exc).__name__}: {scrub_secret_values(str(exc), catalog_target)}"
        ) from None
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
