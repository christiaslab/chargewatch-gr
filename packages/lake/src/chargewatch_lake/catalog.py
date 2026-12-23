"""DuckLake catalog attachment, security validation, and lake DDL."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import duckdb

CATALOG_ALIAS = "cw"
BRONZE_SCHEMA = "bronze"
QUARANTINE_SCHEMA = "quarantine"
SILVER_SCHEMA = "silver"
GOLD_ALIAS = "gold_db"
GOLD_SCHEMA = "gold"
DYNAMIC_TABLE = f"{CATALOG_ALIAS}.{BRONZE_SCHEMA}.dynamic_evse_snapshots"
STATIC_TABLE = f"{CATALOG_ALIAS}.{BRONZE_SCHEMA}.static_evse_snapshots"
STATIC_LOCATIONS_TABLE = f"{CATALOG_ALIAS}.{BRONZE_SCHEMA}.static_locations"
MANIFEST_TABLE = f"{CATALOG_ALIAS}.{BRONZE_SCHEMA}.ingest_manifest"
QUARANTINE_UNMATCHED_TABLE = f"{CATALOG_ALIAS}.{QUARANTINE_SCHEMA}.unmatched_charge_points"
QUARANTINE_VIOLATIONS_TABLE = f"{CATALOG_ALIAS}.{QUARANTINE_SCHEMA}.contract_violations"
QUARANTINE_RUNS_TABLE = f"{CATALOG_ALIAS}.{QUARANTINE_SCHEMA}.validation_runs"
SILVER_INTERVALS_TABLE = f"{CATALOG_ALIAS}.{SILVER_SCHEMA}.evse_status_intervals"
SILVER_DIM_TABLE = f"{CATALOG_ALIAS}.{SILVER_SCHEMA}.dim_charge_points"
SILVER_RUNS_TABLE = f"{CATALOG_ALIAS}.{SILVER_SCHEMA}.silver_runs"

_ALLOWED_SSLMODES = frozenset({"require", "verify-ca", "verify-full"})
_PW_FIELD = "pass" + "word"
_PASSWORD_KV_RE = re.compile(rf"(?i)({_PW_FIELD}\s*=\s*)(?:'[^']*'|\"[^\"]*\"|[^\s&;']+)")
_URI_USERINFO_RE = re.compile(
    r"((?:ducklake:)?(?:postgres(?:ql)?|https?)://)([^/\s@'\"]+)@",
    re.IGNORECASE,
)

__all__ = [
    "BRONZE_SCHEMA",
    "CATALOG_ALIAS",
    "CatalogConfigError",
    "DYNAMIC_TABLE",
    "GOLD_ALIAS",
    "GOLD_SCHEMA",
    "MANIFEST_TABLE",
    "QUARANTINE_RUNS_TABLE",
    "QUARANTINE_SCHEMA",
    "QUARANTINE_UNMATCHED_TABLE",
    "QUARANTINE_VIOLATIONS_TABLE",
    "SILVER_DIM_TABLE",
    "SILVER_INTERVALS_TABLE",
    "SILVER_RUNS_TABLE",
    "SILVER_SCHEMA",
    "STATIC_LOCATIONS_TABLE",
    "STATIC_TABLE",
    "attach_gold",
    "connect_ducklake",
    "init_bronze_schema",
    "init_lake_schemas",
    "init_quarantine_schema",
    "init_silver_schema",
    "redact_catalog_uri",
    "scrub_secret_values",
    "sql_quote",
    "transaction",
    "validate_postgres_catalog_url",
]


class CatalogConfigError(ValueError):
    """A DuckLake catalog URI or data path violates configuration or security rules."""


def redact_catalog_uri(uri: str) -> str:
    """Mask any userinfo credentials or key-value passwords anywhere in text."""
    cleaned = _PASSWORD_KV_RE.sub(r"\1***", uri)
    return _URI_USERINFO_RE.sub(r"\1***@", cleaned)


def scrub_secret_values(text: str, raw_target: str) -> str:
    """Mask the credentials of ``raw_target``, and of any other connection string, in text."""
    redacted = redact_catalog_uri(text)
    if is_postgres_url(raw_target):
        parts = urlsplit(raw_target.strip())
        for value in (parts.password, unquote(parts.password) if parts.password else None):
            if value:
                redacted = redacted.replace(value, "***")
    return redacted


def is_postgres_url(catalog_target: str) -> bool:
    """Return True when catalog_target is a Postgres connection URL."""
    lowered = catalog_target.strip().lower()
    return lowered.startswith(("postgres://", "postgresql://"))


def validate_postgres_catalog_url(url: str) -> str:
    """Validate that a Neon/Postgres catalog URL is direct (no -pooler) and TLS-enforced.

    No error quotes the URL: a malformed one can hold its password where no pattern finds it.
    """
    stripped = url.strip()
    if not is_postgres_url(stripped):
        raise CatalogConfigError("expected a postgres:// or postgresql:// URL")
    _check_no_control_chars(stripped, "catalog URL")
    parts = urlsplit(stripped)
    hostname = (parts.hostname or "").lower()
    if not hostname:
        raise CatalogConfigError("Postgres catalog URL has no hostname")
    if "-pooler" in hostname:
        raise CatalogConfigError(
            "DuckLake requires a direct Postgres connection without '-pooler' in the hostname"
        )
    params = parse_qs(parts.query, keep_blank_values=False)
    sslmodes = [v.strip().lower() for v in params.get("sslmode", [])]
    if not sslmodes or any(mode not in _ALLOWED_SSLMODES for mode in sslmodes):
        raise CatalogConfigError(
            "Postgres catalog URL must set sslmode=require (or verify-ca / verify-full)"
        )
    return stripped


def _check_no_control_chars(value: str, label: str) -> None:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise CatalogConfigError(f"{label} contains control characters")


def sql_quote(value: str) -> str:
    """Return value as a quoted SQL string."""
    return "'" + value.replace("'", "''") + "'"


@contextlib.contextmanager
def transaction(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """Run the block as one transaction: all of it, or nothing."""
    con.execute("BEGIN TRANSACTION")
    try:
        yield
        con.execute("COMMIT")
    except Exception:
        # After a failed COMMIT there is nothing to roll back, so ROLLBACK fails as well.
        with contextlib.suppress(duckdb.Error):
            con.execute("ROLLBACK")
        raise


def _load_extension(con: duckdb.DuckDBPyConnection, name: str) -> None:
    try:
        con.execute(f"LOAD {name}")
    except duckdb.Error:
        con.execute(f"INSTALL {name}")
        con.execute(f"LOAD {name}")


def _register_gcs_filesystem(con: duckdb.DuckDBPyConnection) -> None:
    import gcsfs

    con.register_filesystem(gcsfs.GCSFileSystem(cache_type="readahead"))


def connect_ducklake(
    catalog_target: str,
    data_path: str,
    *,
    alias: str = CATALOG_ALIAS,
) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection in UTC with the DuckLake catalog attached."""
    cleaned_target = catalog_target.strip()
    cleaned_data_path = data_path.strip()
    if not cleaned_target:
        raise CatalogConfigError("DuckLake catalog target must be non-empty")
    if not cleaned_data_path:
        raise CatalogConfigError("DuckLake data_path must be non-empty")
    _check_no_control_chars(cleaned_target, "catalog target")
    _check_no_control_chars(cleaned_data_path, "data_path")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", alias):
        raise CatalogConfigError(f"invalid catalog alias: {alias!r}")

    remote_pg = is_postgres_url(cleaned_target)
    if remote_pg:
        cleaned_target = validate_postgres_catalog_url(cleaned_target)

    con = duckdb.connect()
    try:
        con.execute("SET TimeZone = 'UTC'")
        _load_extension(con, "ducklake")
        if remote_pg:
            _load_extension(con, "postgres")
            attach_uri = f"ducklake:postgres:{cleaned_target}"
        else:
            attach_uri = f"ducklake:{cleaned_target}"

        if cleaned_data_path.startswith("gs://"):
            _register_gcs_filesystem(con)

        attach_sql = (
            f"ATTACH {sql_quote(attach_uri)} AS {alias} "
            f"(DATA_PATH {sql_quote(cleaned_data_path)}, DATA_INLINING_ROW_LIMIT 0)"
        )
        con.execute(attach_sql)
    except Exception as exc:
        con.close()
        if isinstance(exc, CatalogConfigError):
            raise
        safe_target = redact_catalog_uri(cleaned_target)
        safe_detail = scrub_secret_values(str(exc), cleaned_target)
        raise RuntimeError(
            f"Failed to attach DuckLake catalog {safe_target!r} at {cleaned_data_path!r} "
            f"({type(exc).__name__}): {safe_detail}"
        ) from None
    return con


def attach_gold(con: duckdb.DuckDBPyConnection, gold_target: str) -> None:
    """Attach the database that holds Gold.

    That is a Postgres database, or for a local catalog the file ``gold.duckdb`` beside it.
    """
    target = gold_target.strip()
    if is_postgres_url(target):
        target = validate_postgres_catalog_url(target)
        _load_extension(con, "postgres")
        attach_sql = f"ATTACH {sql_quote(target)} AS {GOLD_ALIAS} (TYPE postgres)"
    else:
        local_file = str(Path(target).with_name("gold.duckdb"))
        attach_sql = f"ATTACH {sql_quote(local_file)} AS {GOLD_ALIAS}"
    try:
        con.execute(attach_sql)
    except Exception as exc:
        raise RuntimeError(
            f"Failed to attach the Gold database ({type(exc).__name__}): "
            f"{scrub_secret_values(str(exc), target)}"
        ) from None


def _add_columns(con: duckdb.DuckDBPyConnection, table_ref: str, *columns: str) -> None:
    """Add columns that a table created by an earlier version lacks."""
    for column in columns:
        con.execute(f"ALTER TABLE {table_ref} ADD COLUMN IF NOT EXISTS {column}")


def init_bronze_schema(
    con: duckdb.DuckDBPyConnection,
    *,
    alias: str = CATALOG_ALIAS,
) -> None:
    """Idempotently create the Bronze schema and partitioned DuckLake tables."""
    schema_ref = f"{alias}.{BRONZE_SCHEMA}"
    dynamic_ref = f"{schema_ref}.dynamic_evse_snapshots"
    static_ref = f"{schema_ref}.static_evse_snapshots"
    static_loc_ref = f"{schema_ref}.static_locations"
    manifest_ref = f"{schema_ref}.ingest_manifest"

    con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_ref}")
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {dynamic_ref} (
            dt DATE NOT NULL,
            slot_utc TIMESTAMPTZ NOT NULL,
            source_object VARCHAR NOT NULL,
            country_code VARCHAR,
            party_id VARCHAR,
            location_id VARCHAR NOT NULL,
            evse_uid VARCHAR NOT NULL,
            evse_id VARCHAR,
            status VARCHAR,
            evse_last_updated_utc TIMESTAMPTZ,
            location_last_updated_utc TIMESTAMPTZ,
            connector_count INTEGER NOT NULL,
            has_tariff BOOLEAN NOT NULL,
            tariffs_json VARCHAR
        )
        """
    )
    con.execute(f"ALTER TABLE {dynamic_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {static_ref} (
            dt DATE NOT NULL,
            slot_utc TIMESTAMPTZ NOT NULL,
            source_object VARCHAR NOT NULL,
            country_code VARCHAR,
            party_id VARCHAR,
            location_id VARCHAR NOT NULL,
            publish BOOLEAN,
            city_raw VARCHAR,
            latitude DOUBLE,
            longitude DOUBLE,
            parking_type VARCHAR,
            energy_mix_json VARCHAR,
            evse_uid VARCHAR NOT NULL,
            evse_id VARCHAR,
            connector_count INTEGER NOT NULL,
            connectors_json VARCHAR
        )
        """
    )
    con.execute(f"ALTER TABLE {static_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {static_loc_ref} (
            dt DATE NOT NULL,
            slot_utc TIMESTAMPTZ NOT NULL,
            source_object VARCHAR NOT NULL,
            location_id VARCHAR NOT NULL,
            country_code VARCHAR,
            party_id VARCHAR,
            publish BOOLEAN,
            publish_conflict BOOLEAN NOT NULL,
            evse_count INTEGER NOT NULL,
            city_raw VARCHAR,
            latitude DOUBLE,
            longitude DOUBLE,
            parking_type VARCHAR,
            energy_mix_json VARCHAR
        )
        """
    )
    con.execute(f"ALTER TABLE {static_loc_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {manifest_ref} (
            dt DATE NOT NULL,
            feed VARCHAR NOT NULL,
            slot_utc TIMESTAMPTZ NOT NULL,
            source_object VARCHAR NOT NULL,
            row_count BIGINT NOT NULL,
            duplicate_evse_count BIGINT NOT NULL,
            dropped_invalid_key_count BIGINT NOT NULL,
            ingested_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {manifest_ref} SET PARTITIONED BY (dt)")
    _add_columns(con, manifest_ref, "contract_status VARCHAR", "contract_error VARCHAR")


def init_quarantine_schema(
    con: duckdb.DuckDBPyConnection,
    *,
    alias: str = CATALOG_ALIAS,
) -> None:
    """Idempotently create the M3 quarantine schema and partitioned DuckLake tables."""
    schema_ref = f"{alias}.{QUARANTINE_SCHEMA}"
    unmatched_ref = f"{schema_ref}.unmatched_charge_points"
    violations_ref = f"{schema_ref}.contract_violations"
    runs_ref = f"{schema_ref}.validation_runs"

    con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_ref}")
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {unmatched_ref} (
            dt DATE NOT NULL,
            side VARCHAR NOT NULL,
            reason VARCHAR NOT NULL,
            location_id VARCHAR NOT NULL,
            evse_uid VARCHAR,
            party_id VARCHAR,
            first_slot_utc TIMESTAMPTZ NOT NULL,
            last_slot_utc TIMESTAMPTZ NOT NULL,
            slot_count INTEGER NOT NULL,
            recorded_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {unmatched_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {violations_ref} (
            dt DATE NOT NULL,
            feed VARCHAR NOT NULL,
            entity_type VARCHAR NOT NULL,
            rule VARCHAR NOT NULL,
            location_id VARCHAR NOT NULL,
            evse_uid VARCHAR,
            party_id VARCHAR,
            observed_value VARCHAR,
            detail VARCHAR NOT NULL,
            occurrence_count INTEGER NOT NULL,
            recorded_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {violations_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {runs_ref} (
            dt DATE NOT NULL,
            status VARCHAR NOT NULL,
            static_locations_total BIGINT NOT NULL,
            static_unpublished_locations BIGINT NOT NULL,
            static_publish_conflicts BIGINT NOT NULL,
            dynamic_published_charge_points BIGINT NOT NULL,
            dynamic_only_count BIGINT NOT NULL,
            static_only_count BIGINT NOT NULL,
            violation_count BIGINT NOT NULL,
            bronze_duplicate_evse_count BIGINT NOT NULL,
            bronze_dropped_key_count BIGINT NOT NULL,
            validated_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {runs_ref} SET PARTITIONED BY (dt)")
    _add_columns(con, runs_ref, "bronze_revision VARCHAR", "failed_slot_count BIGINT")


def init_silver_schema(
    con: duckdb.DuckDBPyConnection,
    *,
    alias: str = CATALOG_ALIAS,
) -> None:
    """Idempotently create the Silver schema and partitioned DuckLake tables."""
    schema_ref = f"{alias}.{SILVER_SCHEMA}"
    intervals_ref = f"{schema_ref}.evse_status_intervals"
    dim_ref = f"{schema_ref}.dim_charge_points"
    runs_ref = f"{schema_ref}.silver_runs"

    con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema_ref}")
    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {intervals_ref} (
            dt DATE NOT NULL,
            location_id VARCHAR NOT NULL,
            evse_uid VARCHAR NOT NULL,
            party_id VARCHAR,
            interval_kind VARCHAR NOT NULL,
            status VARCHAR,
            uptime_bucket VARCHAR NOT NULL,
            valid_from_utc TIMESTAMPTZ NOT NULL,
            valid_to_utc TIMESTAMPTZ NOT NULL,
            duration_sec INTEGER NOT NULL,
            slot_count INTEGER NOT NULL,
            last_observed_slot_utc TIMESTAMPTZ,
            prev_status VARCHAR,
            is_transition_in BOOLEAN NOT NULL,
            carried_in_from_prev_day BOOLEAN NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {intervals_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {dim_ref} (
            dt DATE NOT NULL,
            location_id VARCHAR NOT NULL,
            evse_uid VARCHAR NOT NULL,
            evse_id VARCHAR,
            country_code VARCHAR,
            party_id VARCHAR,
            city_raw VARCHAR,
            city_latin VARCHAR,
            elstat_region_code VARCHAR NOT NULL,
            elstat_region_name VARCHAR NOT NULL,
            latitude DOUBLE,
            longitude DOUBLE,
            parking_type VARCHAR,
            power_class VARCHAR NOT NULL,
            max_power_kw DOUBLE,
            power_band VARCHAR NOT NULL,
            connector_count INTEGER NOT NULL,
            has_renewable_energy_mix BOOLEAN,
            in_dynamic_on_dt BOOLEAN NOT NULL,
            stale_slot_share DOUBLE,
            has_tariff_on_dt BOOLEAN
        )
        """
    )
    con.execute(f"ALTER TABLE {dim_ref} SET PARTITIONED BY (dt)")

    con.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {runs_ref} (
            dt DATE NOT NULL,
            status VARCHAR NOT NULL,
            archive_slot_count INTEGER NOT NULL,
            published_charge_points BIGINT NOT NULL,
            active_charge_points BIGINT NOT NULL,
            interval_rows BIGINT NOT NULL,
            transition_count BIGINT NOT NULL,
            archive_gap_intervals BIGINT NOT NULL,
            evse_absent_intervals BIGINT NOT NULL,
            bronze_matched_rows BIGINT NOT NULL,
            compression_ratio DOUBLE,
            built_at_utc TIMESTAMPTZ NOT NULL
        )
        """
    )
    con.execute(f"ALTER TABLE {runs_ref} SET PARTITIONED BY (dt)")
    _add_columns(con, runs_ref, "input_revision VARCHAR", "is_final BOOLEAN")


def init_lake_schemas(
    con: duckdb.DuckDBPyConnection,
    *,
    alias: str = CATALOG_ALIAS,
) -> None:
    """Idempotently create Bronze, M3 quarantine, and Silver schemas."""
    init_bronze_schema(con, alias=alias)
    init_quarantine_schema(con, alias=alias)
    init_silver_schema(con, alias=alias)
