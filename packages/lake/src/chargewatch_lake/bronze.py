"""Transactional day-level Bronze loader into DuckLake."""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import duckdb
import pyarrow as pa

from chargewatch_lake.catalog import BRONZE_SCHEMA, CATALOG_ALIAS
from chargewatch_lake.contracts import ContractViolationError, validate_raw_envelope
from chargewatch_lake.extract import (
    BronzeExtractError,
    DynamicEvseRow,
    StaticEvseRow,
    StaticLocationRow,
    extract_dynamic,
    extract_static,
)
from chargewatch_raw.layout import (
    DEFAULT_PREFIX,
    Feed,
    RawObject,
    iter_raw_objects,
    listing_prefix,
)

LoadStatus = Literal["loaded", "skipped_up_to_date", "skipped_empty"]

__all__ = [
    "DayLoadResult",
    "GCSRawStore",
    "LocalRawStore",
    "RawStore",
    "bronze_revision",
    "bronze_status",
    "discover_day_objects",
    "load_day",
]

_DYNAMIC_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source_object", pa.string(), nullable=False),
        pa.field("country_code", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("evse_uid", pa.string(), nullable=False),
        pa.field("evse_id", pa.string(), nullable=True),
        pa.field("status", pa.string(), nullable=True),
        pa.field("evse_last_updated_utc", pa.timestamp("us", tz="UTC"), nullable=True),
        pa.field("location_last_updated_utc", pa.timestamp("us", tz="UTC"), nullable=True),
        pa.field("connector_count", pa.int32(), nullable=False),
        pa.field("has_tariff", pa.bool_(), nullable=False),
        pa.field("tariffs_json", pa.string(), nullable=True),
    ]
)

_STATIC_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source_object", pa.string(), nullable=False),
        pa.field("country_code", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("publish", pa.bool_(), nullable=True),
        pa.field("city_raw", pa.string(), nullable=True),
        pa.field("latitude", pa.float64(), nullable=True),
        pa.field("longitude", pa.float64(), nullable=True),
        pa.field("parking_type", pa.string(), nullable=True),
        pa.field("energy_mix_json", pa.string(), nullable=True),
        pa.field("evse_uid", pa.string(), nullable=False),
        pa.field("evse_id", pa.string(), nullable=True),
        pa.field("connector_count", pa.int32(), nullable=False),
        pa.field("connectors_json", pa.string(), nullable=True),
    ]
)

_STATIC_LOCATIONS_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source_object", pa.string(), nullable=False),
        pa.field("location_id", pa.string(), nullable=False),
        pa.field("country_code", pa.string(), nullable=True),
        pa.field("party_id", pa.string(), nullable=True),
        pa.field("publish", pa.bool_(), nullable=True),
        pa.field("publish_conflict", pa.bool_(), nullable=False),
        pa.field("evse_count", pa.int32(), nullable=False),
        pa.field("city_raw", pa.string(), nullable=True),
        pa.field("latitude", pa.float64(), nullable=True),
        pa.field("longitude", pa.float64(), nullable=True),
        pa.field("parking_type", pa.string(), nullable=True),
        pa.field("energy_mix_json", pa.string(), nullable=True),
    ]
)

_MANIFEST_ARROW_SCHEMA = pa.schema(
    [
        pa.field("dt", pa.date32(), nullable=False),
        pa.field("feed", pa.string(), nullable=False),
        pa.field("slot_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source_object", pa.string(), nullable=False),
        pa.field("row_count", pa.int64(), nullable=False),
        pa.field("duplicate_evse_count", pa.int64(), nullable=False),
        pa.field("dropped_invalid_key_count", pa.int64(), nullable=False),
        pa.field("ingested_at_utc", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("contract_status", pa.string(), nullable=False),
        pa.field("contract_error", pa.string(), nullable=True),
    ]
)


class RawStore(Protocol):
    """Read-only seam over the raw archive (GCS in dev/prod, local directory in tests)."""

    def list_names(self, prefix: str) -> Iterable[str]: ...

    def read_bytes(self, name: str) -> bytes: ...


class LocalRawStore:
    """Read-only raw store backed by a local filesystem directory."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def list_names(self, prefix: str) -> list[str]:
        if not self._root.exists():
            return []
        matched: list[str] = []
        for path in sorted(self._root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self._root).as_posix()
            if rel.startswith(prefix):
                matched.append(rel)
        return matched

    def read_bytes(self, name: str) -> bytes:
        target = (self._root / name).resolve()
        if not target.is_relative_to(self._root):
            raise ValueError(f"object name escapes local store root: {name!r}")
        return target.read_bytes()


class GCSRawStore:
    """Read-only raw store backed by a GCS bucket (requires storage.objectViewer only)."""

    def __init__(self, bucket_name: str, client: Any | None = None) -> None:
        if not bucket_name.strip():
            raise ValueError("raw bucket name must be non-empty")
        if client is None:
            from google.cloud import storage

            client = storage.Client()
        self._client = client
        self._bucket_name = bucket_name.strip()
        self._bucket = self._client.bucket(self._bucket_name)

    def list_names(self, prefix: str) -> list[str]:
        blobs = self._client.list_blobs(self._bucket_name, prefix=prefix)
        return [blob.name for blob in blobs]

    def read_bytes(self, name: str) -> bytes:
        return self._bucket.blob(name).download_as_bytes()


@dataclass(frozen=True)
class DayLoadResult:
    """Structured summary for one (feed, day) Bronze load operation."""

    day: date
    feed: Feed
    status: LoadStatus
    objects_processed: int
    rows_written: int
    duplicate_evse_count: int
    dropped_invalid_key_count: int
    duration_ms: int
    locations_written: int = 0
    failed_objects: int = 0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "day": self.day.isoformat(),
            "feed": self.feed,
            "status": self.status,
            "objects_processed": self.objects_processed,
            "rows_written": self.rows_written,
            "duplicate_evse_count": self.duplicate_evse_count,
            "dropped_invalid_key_count": self.dropped_invalid_key_count,
            "failed_objects": self.failed_objects,
            "duration_ms": self.duration_ms,
        }
        if self.feed == "static":
            payload["locations_written"] = self.locations_written
        return payload


def _dynamic_rows_to_arrow(rows: Sequence[DynamicEvseRow]) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [r.dt for r in rows],
            "slot_utc": [r.slot_utc for r in rows],
            "source_object": [r.source_object for r in rows],
            "country_code": [r.country_code for r in rows],
            "party_id": [r.party_id for r in rows],
            "location_id": [r.location_id for r in rows],
            "evse_uid": [r.evse_uid for r in rows],
            "evse_id": [r.evse_id for r in rows],
            "status": [r.status for r in rows],
            "evse_last_updated_utc": [r.evse_last_updated_utc for r in rows],
            "location_last_updated_utc": [r.location_last_updated_utc for r in rows],
            "connector_count": [r.connector_count for r in rows],
            "has_tariff": [r.has_tariff for r in rows],
            "tariffs_json": [r.tariffs_json for r in rows],
        },
        schema=_DYNAMIC_ARROW_SCHEMA,
    )


def _static_rows_to_arrow(rows: Sequence[StaticEvseRow]) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [r.dt for r in rows],
            "slot_utc": [r.slot_utc for r in rows],
            "source_object": [r.source_object for r in rows],
            "country_code": [r.country_code for r in rows],
            "party_id": [r.party_id for r in rows],
            "location_id": [r.location_id for r in rows],
            "publish": [r.publish for r in rows],
            "city_raw": [r.city_raw for r in rows],
            "latitude": [r.latitude for r in rows],
            "longitude": [r.longitude for r in rows],
            "parking_type": [r.parking_type for r in rows],
            "energy_mix_json": [r.energy_mix_json for r in rows],
            "evse_uid": [r.evse_uid for r in rows],
            "evse_id": [r.evse_id for r in rows],
            "connector_count": [r.connector_count for r in rows],
            "connectors_json": [r.connectors_json for r in rows],
        },
        schema=_STATIC_ARROW_SCHEMA,
    )


def _static_locations_to_arrow(rows: Sequence[StaticLocationRow]) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [r.dt for r in rows],
            "slot_utc": [r.slot_utc for r in rows],
            "source_object": [r.source_object for r in rows],
            "location_id": [r.location_id for r in rows],
            "country_code": [r.country_code for r in rows],
            "party_id": [r.party_id for r in rows],
            "publish": [r.publish for r in rows],
            "publish_conflict": [r.publish_conflict for r in rows],
            "evse_count": [r.evse_count for r in rows],
            "city_raw": [r.city_raw for r in rows],
            "latitude": [r.latitude for r in rows],
            "longitude": [r.longitude for r in rows],
            "parking_type": [r.parking_type for r in rows],
            "energy_mix_json": [r.energy_mix_json for r in rows],
        },
        schema=_STATIC_LOCATIONS_ARROW_SCHEMA,
    )


def _manifest_rows_to_arrow(entries: Sequence[dict[str, Any]]) -> pa.Table:
    return pa.Table.from_pydict(
        {
            "dt": [e["dt"] for e in entries],
            "feed": [e["feed"] for e in entries],
            "slot_utc": [e["slot_utc"] for e in entries],
            "source_object": [e["source_object"] for e in entries],
            "row_count": [e["row_count"] for e in entries],
            "duplicate_evse_count": [e["duplicate_evse_count"] for e in entries],
            "dropped_invalid_key_count": [e["dropped_invalid_key_count"] for e in entries],
            "ingested_at_utc": [e["ingested_at_utc"] for e in entries],
            "contract_status": [e["contract_status"] for e in entries],
            "contract_error": [e["contract_error"] for e in entries],
        },
        schema=_MANIFEST_ARROW_SCHEMA,
    )


def discover_day_objects(
    raw_store: RawStore,
    feed: Feed,
    day: date,
    *,
    raw_prefix: str = DEFAULT_PREFIX,
) -> list[RawObject]:
    """Return sorted canonical RawObject entries for (feed, day)."""
    prefix = listing_prefix(feed, day=day, prefix=raw_prefix)
    names = raw_store.list_names(prefix)
    parsed = [
        obj
        for obj in iter_raw_objects(names, prefix=raw_prefix, feed=feed)
        if obj.slot.date() == day
    ]
    parsed.sort(key=lambda obj: (obj.slot, obj.name))
    return parsed


def _existing_manifest_objects(
    con: duckdb.DuckDBPyConnection,
    feed: Feed,
    day: date,
    *,
    manifest_ref: str,
) -> list[str]:
    rows = con.execute(
        f"SELECT source_object FROM {manifest_ref} "
        "WHERE feed = ? AND dt = ? ORDER BY source_object",
        [feed, day],
    ).fetchall()
    return [row[0] for row in rows]


def _has_unchecked_objects(
    con: duckdb.DuckDBPyConnection,
    feed: Feed,
    day: date,
    *,
    manifest_ref: str,
) -> bool:
    """True when the day was loaded before every file was checked against the contract."""
    rows = con.execute(
        f"SELECT COUNT(*) FROM {manifest_ref} "
        "WHERE feed = ? AND dt = ? AND contract_status IS NULL",
        [feed, day],
    ).fetchall()
    return int(rows[0][0]) > 0


def bronze_revision(
    con: duckdb.DuckDBPyConnection,
    day: date,
    *,
    alias: str = CATALOG_ALIAS,
) -> str:
    """Return a digest that changes whenever Bronze is reloaded for ``day``."""
    rows = con.execute(
        f"""
        SELECT feed, source_object, row_count, contract_status, ingested_at_utc
        FROM {alias}.{BRONZE_SCHEMA}.ingest_manifest
        WHERE dt = ?
        ORDER BY feed, source_object
        """,
        [day],
    ).fetchall()
    canonical = json.dumps(
        [[*row[:4], row[4].astimezone(UTC).isoformat()] for row in rows],
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class _SnapshotBatch:
    """Rows and counters of one raw file, ready to stage."""

    rows: pa.Table
    locations: pa.Table | None
    duplicate_evse_count: int
    dropped_invalid_key_count: int


def _read_snapshot(raw_obj: RawObject, payload: bytes) -> _SnapshotBatch:
    """Check one raw file against the contract and extract it.

    Raises ``ContractViolationError`` for a file that cannot be used.
    """
    validate_raw_envelope(raw_obj.feed, payload)
    try:
        if raw_obj.feed == "dynamic":
            dynamic = extract_dynamic(raw_obj, payload)
            return _SnapshotBatch(
                rows=_dynamic_rows_to_arrow(dynamic.rows),
                locations=None,
                duplicate_evse_count=dynamic.duplicate_evse_count,
                dropped_invalid_key_count=dynamic.dropped_invalid_key_count,
            )
        static = extract_static(raw_obj, payload)
        return _SnapshotBatch(
            rows=_static_rows_to_arrow(static.rows),
            locations=_static_locations_to_arrow(static.locations),
            duplicate_evse_count=static.duplicate_evse_count,
            dropped_invalid_key_count=static.dropped_invalid_key_count,
        )
    except (BronzeExtractError, UnicodeEncodeError) as exc:
        raise ContractViolationError(f"{raw_obj.feed} raw file cannot be extracted: {exc}") from exc


def _append_arrow(con: duckdb.DuckDBPyConnection, table_name: str, batch: pa.Table) -> None:
    if batch.num_rows == 0:
        return
    con.register("_incoming_batch", batch)
    try:
        con.execute(f"INSERT INTO {table_name} BY NAME SELECT * FROM _incoming_batch")
    finally:
        con.unregister("_incoming_batch")


def load_day(
    con: duckdb.DuckDBPyConnection,
    raw_store: RawStore,
    feed: Feed,
    day: date,
    *,
    raw_prefix: str = DEFAULT_PREFIX,
    force: bool = False,
    alias: str = CATALOG_ALIAS,
) -> DayLoadResult:
    """Idempotently load one UTC day for ``feed`` into Bronze DuckLake tables.

    A file that breaks the raw contract keeps its manifest row, marked ``failed``, and
    writes no data rows. The raw archive never changes, so aborting would block the day
    for good.
    """
    started = time.monotonic()
    schema_ref = f"{alias}.{BRONZE_SCHEMA}"
    target_ref = (
        f"{schema_ref}.dynamic_evse_snapshots"
        if feed == "dynamic"
        else f"{schema_ref}.static_evse_snapshots"
    )
    static_loc_ref = f"{schema_ref}.static_locations"
    manifest_ref = f"{schema_ref}.ingest_manifest"

    discovered = discover_day_objects(raw_store, feed, day, raw_prefix=raw_prefix)
    if not discovered:
        return DayLoadResult(
            day=day,
            feed=feed,
            status="skipped_empty",
            objects_processed=0,
            rows_written=0,
            duplicate_evse_count=0,
            dropped_invalid_key_count=0,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    discovered_names = sorted(obj.name for obj in discovered)
    existing_names = _existing_manifest_objects(con, feed, day, manifest_ref=manifest_ref)
    unchecked = _has_unchecked_objects(con, feed, day, manifest_ref=manifest_ref)
    if not force and not unchecked and existing_names == discovered_names:
        return DayLoadResult(
            day=day,
            feed=feed,
            status="skipped_up_to_date",
            objects_processed=0,
            rows_written=0,
            duplicate_evse_count=0,
            dropped_invalid_key_count=0,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    if not force and existing_names and not set(existing_names).issubset(discovered_names):
        missing_count = len(set(existing_names) - set(discovered_names))
        raise ValueError(
            f"Refusing to shrink existing bronze {feed} partition for {day.isoformat()} "
            f"({len(discovered_names)} discovered vs {len(existing_names)} in manifest, "
            f"{missing_count} missing); pass --force to replace"
        )

    con.execute(f"CREATE OR REPLACE TEMP TABLE _stage_rows AS SELECT * FROM {target_ref} LIMIT 0")
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _stage_manifest AS SELECT * FROM {manifest_ref} LIMIT 0"
    )
    if feed == "static":
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE _stage_static_locations "
            f"AS SELECT * FROM {static_loc_ref} LIMIT 0"
        )
    try:
        manifest_entries: list[dict[str, Any]] = []
        total_rows = 0
        total_locations = 0
        total_duplicates = 0
        total_dropped = 0
        failed_objects = 0
        ingested_at = datetime.now(UTC)

        for raw_obj in discovered:
            payload = raw_store.read_bytes(raw_obj.name)
            contract_error: str | None = None
            row_count = dup_count = dropped_count = 0
            try:
                batch = _read_snapshot(raw_obj, payload)
            except ContractViolationError as exc:
                contract_error = str(exc)
                failed_objects += 1
            else:
                _append_arrow(con, "_stage_rows", batch.rows)
                if batch.locations is not None:
                    _append_arrow(con, "_stage_static_locations", batch.locations)
                    total_locations += batch.locations.num_rows
                row_count = batch.rows.num_rows
                dup_count = batch.duplicate_evse_count
                dropped_count = batch.dropped_invalid_key_count

            total_rows += row_count
            total_duplicates += dup_count
            total_dropped += dropped_count
            manifest_entries.append(
                {
                    "dt": day,
                    "feed": feed,
                    "slot_utc": raw_obj.slot,
                    "source_object": raw_obj.name,
                    "row_count": row_count,
                    "duplicate_evse_count": dup_count,
                    "dropped_invalid_key_count": dropped_count,
                    "ingested_at_utc": ingested_at,
                    "contract_status": "passed" if contract_error is None else "failed",
                    "contract_error": contract_error,
                }
            )

        _append_arrow(con, "_stage_manifest", _manifest_rows_to_arrow(manifest_entries))

        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(f"DELETE FROM {target_ref} WHERE dt = ?", [day])
            con.execute(f"INSERT INTO {target_ref} BY NAME SELECT * FROM _stage_rows")
            if feed == "static":
                con.execute(f"DELETE FROM {static_loc_ref} WHERE dt = ?", [day])
                con.execute(
                    f"INSERT INTO {static_loc_ref} BY NAME SELECT * FROM _stage_static_locations"
                )
            con.execute(f"DELETE FROM {manifest_ref} WHERE feed = ? AND dt = ?", [feed, day])
            con.execute(f"INSERT INTO {manifest_ref} BY NAME SELECT * FROM _stage_manifest")
            con.execute("COMMIT")
        except Exception:
            try:
                con.execute("ROLLBACK")
            except duckdb.Error:
                pass
            raise
    finally:
        con.execute("DROP TABLE IF EXISTS _stage_rows")
        con.execute("DROP TABLE IF EXISTS _stage_manifest")
        con.execute("DROP TABLE IF EXISTS _stage_static_locations")

    return DayLoadResult(
        day=day,
        feed=feed,
        status="loaded",
        objects_processed=len(discovered),
        rows_written=total_rows,
        duplicate_evse_count=total_duplicates,
        dropped_invalid_key_count=total_dropped,
        duration_ms=int((time.monotonic() - started) * 1000),
        locations_written=total_locations,
        failed_objects=failed_objects,
    )


def bronze_status(
    con: duckdb.DuckDBPyConnection,
    *,
    days: int = 7,
    alias: str = CATALOG_ALIAS,
) -> list[dict[str, Any]]:
    """Return per-(day, feed) Bronze load totals from bronze.ingest_manifest."""
    if days < 1:
        raise ValueError("days must be at least 1")
    manifest_ref = f"{alias}.{BRONZE_SCHEMA}.ingest_manifest"
    rows = con.execute(
        f"""
        SELECT
            dt,
            feed,
            COUNT(*) AS object_count,
            CAST(SUM(row_count) AS BIGINT) AS total_rows,
            CAST(SUM(duplicate_evse_count) AS BIGINT) AS total_duplicates,
            CAST(SUM(dropped_invalid_key_count) AS BIGINT) AS total_dropped,
            MAX(ingested_at_utc) AS last_ingested_at_utc,
            COUNT(*) FILTER (WHERE contract_status = 'failed') AS failed_objects
        FROM {manifest_ref}
        WHERE dt IN (
            SELECT DISTINCT dt
            FROM {manifest_ref}
            ORDER BY dt DESC
            LIMIT ?
        )
        GROUP BY dt, feed
        ORDER BY dt DESC, feed ASC
        """,
        [days],
    ).fetchall()
    return [
        {
            "day": row[0].isoformat(),
            "feed": row[1],
            "object_count": int(row[2]),
            "total_rows": int(row[3]),
            "total_duplicates": int(row[4]),
            "total_dropped": int(row[5]),
            "failed_objects": int(row[7]),
            "last_ingested_at_utc": row[6].isoformat() if row[6] is not None else None,
        }
        for row in rows
    ]
