# M2: Bronze / DuckLake spec

*Status: implemented and verified in dev (2026-12-16; local CLI merged in PR #66, live dev smoke test passed 2026-12-16). Implements M2 in `docs/roadmap.md` and decision #29 (clarifying
decision #6 for Bronze vs Silver). Read `CLAUDE.md` and `GLOSSARY.md` first: their hard rules and
domain terms bind every section below.*

## 1. Goal

A deterministic batch loader in `packages/lake/` (`chargewatch-lake`) that reads canonical raw
`.json.zip` files from GCS through `chargewatch.raw.layout`, parses daily structured Bronze tables
for both the dynamic feed and the static file, and writes idempotent daily Parquet partitions into
DuckLake backed by Neon Postgres (catalog metadata) and the isolated lake GCS bucket
(`chargewatch-lake-gr-dev` in dev).

M2 ships first as a local CLI batch runner verified against the dev GCP project and dev Neon
catalog on a bounded 1 to 2 recent-day backfill from production Standard storage. Cloud Run Job
packaging and scheduling follow in a separate increment once the local batch path is proved.

## 2. Scope

**In:**

- Bronze extraction, DuckLake catalog wiring, transactional daily loader, and CLI under
  `packages/lake/src/chargewatch_lake/`.
- Lake-only dependencies in `packages/lake/pyproject.toml` and `uv.lock`.
- Offline unit and end-to-end DuckLake tests under `packages/lake/tests/`, including tests against
  the trimmed real fixture (`dashboard/tests/fixtures/`).
- Documented owner-run procedure for a bounded 1 to 2 day Standard-storage copy from
  `gs://chargewatch-raw-gr/raw/` into `gs://chargewatch-raw-gr-dev/raw/` and a dev smoke run.

**Out:**

- Any change to `src/chargewatch/logger/`, root `pyproject.toml`, `Dockerfile`, or `.dockerignore`.
- Pydantic contract validation (M3), SCD-2 transitions and Polars diffing (Transitions milestone),
  SQLMesh silver/gold models, semantic layer (M4), and any agent or LLM dependency.
- Cloud Run Job container (`Dockerfile.lake`), Cloud Scheduler triggers, and `infra/dev/` OpenTofu
  compute resources (deferred to a follow-up increment after local dev proof).
- Reading production Coldline objects (older than 30 days) or writing to the production project.
- Greek-to-Latin city normalisation, ELSTAT region crosswalks, or AC/DC uptime normalisation
  (silver and M4).

## 3. Bronze vs Silver boundary (decision #29)

Decision #6 states that the long-term analytical lake stores state transitions rather than every
raw snapshot indefinitely. M2 reconciles that rule with daily Parquet batching as follows:

- **Bronze (M2)** stores daily structured Parquet per feed in DuckLake, keyed at the canonical
  `(slot_utc, location_id, evse_uid)` grain. It is the queryable, schema-typed landing zone over
  the raw archive and the input to M3 contracts and the Transitions (SCD-2) diff job.
- **Silver transitions (later milestone)** diff consecutive Bronze snapshots into compact SCD-2
  intervals.
- **Recomputable and retention-bounded:** Every Bronze partition is recomputable from `raw/`
  (decision #5). Once SCD-2 transitions run in production, Bronze retention is bounded (for
  example, a rolling recent window compacted or expired) so multi-year storage never retains
  525M raw snapshot rows per year indefinitely.

## 4. Hard rules and security boundaries

- **Logger isolation (decision #15):** `src/chargewatch/` stays untouched. Root `pyproject.toml`
  keeps its exact five runtime dependencies and `Dockerfile` keeps `--package chargewatch`.
  `tests/test_write_path_guard.py` continues to pass unchanged.
- **Raw immutability (decision #5):** `packages/lake/` opens raw GCS objects read-only. In dev,
  `chargewatch-lake@chargewatch-gr-dev.iam.gserviceaccount.com` holds `roles/storage.objectViewer`
  on the raw bucket and `roles/storage.objectAdmin` on the lake bucket only.
- **No secrets in the repo:** The Neon catalog connection string is supplied at runtime through
  environment variable `CHARGEWATCH_NEON_CATALOG_URL` or resolved from GCP Secret Manager
  (`chargewatch-dev-neon-catalog-url`). It is never written to disk, logged, or echoed in error
  messages. Any log or exception message that mentions a catalog URI must redact credentials.
- **Direct Neon connection required:** DuckLake catalog operations require session-level Postgres
  transactions. The catalog loader must reject pooled Neon hostnames (`-pooler` in hostname) and
  must require `sslmode=require` (or stricter) for remote `postgres://` / `postgresql://` URIs.
- **IAM/ADC auth for GCS (zero static HMAC keys):** Both raw reads and DuckLake Parquet writes to
  `gs://<lake-bucket>/ducklake/` authenticate through Google Application Default Credentials /
  service-account IAM (for example, `google-cloud-storage` for raw reads and `gcsfs` registered on
  the DuckDB connection, or native DuckDB GCS IAM credential chain if supported). Never require or
  provision long-lived GCS HMAC keys.
- **No `state` field, no static `status`:** Never read `state` from any location object
  (`tests/test_guardrails.py` enforces this statically across `packages/*/src/*.py`). Never read
  `status` from the static file.

## 5. Data extraction rules (`extract.py`)

Pure functions over raw `.json.zip` bytes and a `RawObject` (no network, no GCS, no DuckDB).

### 5.1 Archive and JSON decoding

- Read the zip archive from memory; select the first non-directory `.json` member (falling back to
  the first non-directory member). Decode with `utf-8-sig` (both feeds carry a UTF-8 BOM).
- Expect a JSON object with a `"Locations"` list. Raise `BronzeExtractError` on bad zip, corrupt
  stream, invalid UTF-8/JSON, or missing `"Locations"` list.

### 5.2 Key normalisation and grain

- One key normaliser for `location_id`, `evse_uid`, and connector `id`: accept `str` or `int`
  (excluding `bool`), convert to `str`, and strip whitespace. Empty strings are unusable.
- Grain per object is `(location_id, evse_uid)`, never `evse_uid` alone.
- A location with an unusable `id` or an EVSE with an unusable `uid` is dropped and counted in
  `dropped_invalid_key_count`.
- Duplicate `(location_id, evse_uid)` entries within the same file keep the first seen record in
  feed order and increment `duplicate_evse_count`.
- A non-dict item inside `Locations`, `evses`, or `connectors` is skipped and counted as invalid.

### 5.3 Feed-specific extraction rules

- **Dynamic feed (`feed == "dynamic"`):**
  - Read `country_code`, `party_id`, `id`, `last_updated` (location level), and per EVSE: `uid`,
    `evse_id`, `status` (as served string, or `None`), `last_updated`, and `connectors[]`.
  - Do not drop unpublished locations here: the dynamic feed has no `publish` flag, and keeping all
    dynamic charge points in Bronze preserves visibility of unmatched/orphan locations for M3
    quarantine and silver outer joins.
  - Parse timestamps as ISO 8601 aware UTC (naive timestamps treated as UTC; empty, unparseable,
    or out-of-range timestamps become `None`, never crashing the batch).
  - For each EVSE, count valid dict connectors (`connector_count`), set `has_tariff` to `True` if
    any connector has a non-empty list or dict under `_openapiTariffs`, and store a compact JSON
    array of `{"connector_id": ..., "tariffs": ...}` in `tariffs_json` when `has_tariff` is
    `True` (else `None`).
- **Static file (`feed == "static"`):**
  - Read `country_code`, `party_id`, `id`, `publish`, `city`, `coordinates` (`latitude`,
    `longitude` as float or `None`), `parking_type`, `energy_mix` (serialised JSON string or
    `None`), and per EVSE: `uid`, `evse_id`, and `connectors[]`.
  - **Fail-closed `publish` check:** Track whether at least one location carries a `"publish"` key
    and at least one usable location was seen. If neither holds, raise `BronzeExtractError` so a
    swapped URL or schema break never silently opens the publish filter.
  - Normalise `publish` to `bool | None`: boolean `False` or case-insensitive string `"false"` ->
    `False`; boolean `True` or case-insensitive string `"true"` -> `True`; absent or other value ->
    `None`. Keep `publish == False` rows in Bronze with `publish = false` so downstream layers
    apply the publish filter and count unpublished locations deterministically.
  - **Never read `status` or `state`** from the static file.
  - For each EVSE, store `connector_count` and `connectors_json`: a JSON array of connector specs
    preserving `id` (normalised string or `None`), `standard`, `format`, `power_type` (stripped
    uppercase string or `None`), `max_voltage`, `max_amperage`, and `max_electric_power`.

## 6. Bronze DuckLake schema (`bronze` schema)

All tables live in the `bronze` schema of the attached DuckLake catalog (`cw.bronze.<table_name>`).

### 6.1 `bronze.dynamic_evse_snapshots`

Grain: `(slot_utc, location_id, evse_uid)`. Partitioned/ordered by `dt`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date from `RawObject.slot.date()` |
| `slot_utc` | `TIMESTAMPTZ` | no | 10-minute UTC slot from `RawObject.slot` |
| `source_object` | `VARCHAR` | no | Canonical GCS object name |
| `country_code` | `VARCHAR` | yes | Location `country_code` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `evse_uid` | `VARCHAR` | no | Normalised EVSE `uid` |
| `evse_id` | `VARCHAR` | yes | OCPI `evse_id` |
| `status` | `VARCHAR` | yes | Dynamic status as served |
| `evse_last_updated_utc` | `TIMESTAMPTZ` | yes | Parsed UTC or `NULL` |
| `location_last_updated_utc` | `TIMESTAMPTZ` | yes | Parsed UTC or `NULL` |
| `connector_count` | `INTEGER` | no | Count of connector dicts on the EVSE |
| `has_tariff` | `BOOLEAN` | no | Whether any connector carries `_openapiTariffs` |
| `tariffs_json` | `VARCHAR` | yes | Compact JSON of connector tariffs when `has_tariff` is true |

### 6.2 `bronze.static_evse_snapshots`

Grain: `(slot_utc, location_id, evse_uid)`. Partitioned/ordered by `dt`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date from `RawObject.slot.date()` |
| `slot_utc` | `TIMESTAMPTZ` | no | UTC slot from `RawObject.slot` |
| `source_object` | `VARCHAR` | no | Canonical GCS object name |
| `country_code` | `VARCHAR` | yes | Location `country_code` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `publish` | `BOOLEAN` | yes | Normalised `publish` flag (`false` kept in Bronze, filtered downstream) |
| `city_raw` | `VARCHAR` | yes | Raw `city` as served |
| `latitude` | `DOUBLE` | yes | Parsed `coordinates.latitude` |
| `longitude` | `DOUBLE` | yes | Parsed `coordinates.longitude` |
| `parking_type` | `VARCHAR` | yes | Raw `parking_type` |
| `energy_mix_json` | `VARCHAR` | yes | Raw `energy_mix` JSON if present |
| `evse_uid` | `VARCHAR` | no | Normalised EVSE `uid` |
| `evse_id` | `VARCHAR` | yes | OCPI `evse_id` |
| `connector_count` | `INTEGER` | no | Count of connector dicts on the EVSE |
| `connectors_json` | `VARCHAR` | yes | Compact JSON array of physical connector specs |

### 6.3 `bronze.ingest_manifest`

Grain: `(feed, slot_utc)` (one row per loaded raw object).

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date |
| `feed` | `VARCHAR` | no | `"dynamic"` or `"static"` |
| `slot_utc` | `TIMESTAMPTZ` | no | UTC slot |
| `source_object` | `VARCHAR` | no | Canonical GCS object name |
| `row_count` | `BIGINT` | no | Charge point rows written for this object |
| `duplicate_evse_count` | `BIGINT` | no | Duplicate `(location_id, evse_uid)` skipped |
| `dropped_invalid_key_count` | `BIGINT` | no | Invalid locations/EVSEs dropped |
| `ingested_at_utc` | `TIMESTAMPTZ` | no | UTC timestamp when loaded |

Note on analytical queries over Bronze: because Bronze keeps both feeds faithfully and retains
`publish = false` rows in `bronze.static_evse_snapshots`, any downstream metric must join static
and dynamic on `(location_id, evse_uid)` (outer join with quarantine for orphans) and exclude
locations marked `publish = false`.

## 7. Transactional day loader and idempotency (`bronze.py`)

For a requested `(feed, day)` where `day` is a UTC `date`:

1. **Discover raw objects:** List names under `listing_prefix(feed, day=day, prefix=raw_prefix)`
   and parse with `iter_raw_objects(names, prefix=raw_prefix, feed=feed)`.
   - Foreign prefixes (such as `raw/smoke/` or `smoke/`) are ignored by `iter_raw_objects`.
   - Any malformed object name under `raw/<feed>/` raises `MalformedObjectNameError` and aborts
     before any catalog write.
   - Sort parsed `RawObject` values by `slot` ascending. If zero objects exist for `(feed, day)`,
     log a structured skip summary and make no catalog change.
2. **Idempotency check:** Query `bronze.ingest_manifest` for existing `source_object` values for
   `(feed, day)`.
   - If the sorted set of discovered `source_object` names equals the set already recorded in
     `bronze.ingest_manifest` and `--force` is not set: skip with status `"skipped_up_to_date"`
     and zero writes.
   - If new slots have arrived (for example, reloading a previously partial day) or `--force` is
     set: proceed to transactional day replacement.
3. **Streamed extraction:** Stream raw `.json.zip` objects one at a time (never holding all 144
   uncompressed JSON documents in memory simultaneously), extracting records into a local staging
   DuckDB table / Arrow batch for the day.
4. **Atomic DuckLake commit:** In one DuckLake transaction:
   - `DELETE FROM cw.bronze.<target_table> WHERE dt = ?`
   - `INSERT INTO cw.bronze.<target_table> SELECT ... FROM <staged_rows>`
   - `DELETE FROM cw.bronze.ingest_manifest WHERE feed = ? AND dt = ?`
   - `INSERT INTO cw.bronze.ingest_manifest SELECT ... FROM <staged_manifest>`
   - `COMMIT` (or automatic rollback on any exception, leaving prior snapshots untouched).

## 8. Package layout and CLI

```
packages/lake/
  pyproject.toml
  src/chargewatch_lake/
    __init__.py
    settings.py       # LakeSettings (env + optional Secret Manager lookup)
    extract.py        # Pure zip/BOM/JSON extraction + data-rule invariants
    catalog.py        # DuckLake attach (local file or Neon Postgres + GCS), DDL, redaction
    bronze.py         # RawStore protocol, GCSRawStore, LocalRawStore, transactional day loader
    cli.py            # CLI entrypoint `chargewatch-lake`
  tests/
    test_lake_workspace.py
    test_extract.py
    test_bronze_ducklake.py
    test_catalog_security.py
```

### 8.1 Dependencies (`packages/lake/pyproject.toml`)

- `chargewatch` (workspace dependency for `chargewatch.raw.layout`)
- `duckdb` (pinned compatible minor range supporting DuckLake v1.0)
- `google-cloud-storage`
- `google-cloud-secret-manager`
- `gcsfs` (IAM/ADC GCS filesystem for DuckDB writes without HMAC keys)
- `pyarrow` (Arrow interchange between Python extraction and DuckDB)
- `pydantic-settings` (settings parsing)

None of these dependencies are added to root `pyproject.toml`.

### 8.2 Configuration (`LakeSettings`)

| Env var | Default | Notes |
|---|---|---|
| `CHARGEWATCH_RAW_BUCKET` | required for GCS | Dev: `chargewatch-raw-gr-dev` |
| `CHARGEWATCH_RAW_PREFIX` | `raw` | Passed to `chargewatch.raw.layout` |
| `CHARGEWATCH_LAKE_DATA_PATH` | required | Dev: `gs://chargewatch-lake-gr-dev/ducklake` (or local dir in tests) |
| `CHARGEWATCH_NEON_CATALOG_URL` | `""` | Direct Neon Postgres URL (`sslmode=require`, no `-pooler`) |
| `CHARGEWATCH_NEON_SECRET_RESOURCE` | `""` | Optional Secret Manager resource `projects/<id>/secrets/<name>/versions/latest` used when `CHARGEWATCH_NEON_CATALOG_URL` is unset |
| `CHARGEWATCH_LOCAL_CATALOG_PATH` | `""` | Local DuckLake catalog file path for offline dev/tests |

### 8.3 CLI commands (`uv run --package chargewatch-lake chargewatch-lake ...`)

- `init`: attach DuckLake catalog and execute idempotent `CREATE SCHEMA IF NOT EXISTS` / `CREATE TABLE IF NOT EXISTS` for the three Bronze tables.
- `load --day YYYY-MM-DD [--feed dynamic|static|all] [--force]`: load the requested UTC day (default `all` runs `static` then `dynamic`), printing one JSON summary line per feed with counts and elapsed milliseconds.
- `status [--days 7]`: print a JSON summary of loaded days, object counts, and row counts from `bronze.ingest_manifest`.

## 9. Bounded dev backfill (owner-run)

Per decision #23, unattended code never reads the production GCP project. To seed
`chargewatch-raw-gr-dev` for M2 verification without triggering Coldline retrieval fees:

1. Pick 1 or 2 recent full UTC days strictly within the last 7 days (guaranteed `STANDARD` storage
   class, well below the 30-day Coldline lifecycle threshold).
2. Owner runs read-only copies from `gs://chargewatch-raw-gr/raw/` to
   `gs://chargewatch-raw-gr-dev/raw/`:

   ```sh
   DAY=YYYY-MM-DD
   gcloud storage cp -n \
     "gs://chargewatch-raw-gr/raw/dynamic/dt=${DAY}/*.json.zip" \
     "gs://chargewatch-raw-gr-dev/raw/dynamic/dt=${DAY}/"
   gcloud storage cp -n \
     "gs://chargewatch-raw-gr/raw/static/dt=${DAY}/*.json.zip" \
     "gs://chargewatch-raw-gr-dev/raw/static/dt=${DAY}/"
   ```

   `-n` (no-clobber) preserves dev raw immutability. Expected volume per full UTC day: 144 dynamic
   objects (~122 MB) plus 1 static object (~1.5 MB).
3. Owner runs `chargewatch-lake init`, then `chargewatch-lake load --day ${DAY}` against dev GCS
   and Neon dev, then re-runs `chargewatch-lake load --day ${DAY}` to verify idempotency.

## 10. Batch compute sizing (follow-up increment)

The logger runs as a 256 MiB / 1 vCPU Cloud Run Service with a 60 to 120 second request shape
(decision #2). Daily Bronze batching processes 144 dynamic zips (~3.75 GB uncompressed across the
day) and must never run inside the logger service.

A follow-up increment after M2 local proof will package `packages/lake/` in a separate
`Dockerfile.lake` (`uv sync --frozen --no-dev --package chargewatch-lake`) deployed as a
**Cloud Run Job** (`1-2 vCPU`, `2 GiB` memory, `600s` timeout, `chargewatch-lake` SA) triggered
daily by Cloud Scheduler. Streamed zip-by-zip extraction keeps peak memory well below `2 GiB`.

## 11. Offline tests (no network, no GCP, no Neon)

- `test_extract.py`:
  - Trimmed real fixture (`dashboard/tests/fixtures/dynamic.json` and `static.json`, zipped with
    UTF-8 BOM in memory): verifies expected charge point count, operator preservation, `publish`
    flag values (`GR-PPC-Scs32624-L` and `GR-NRG-S16` marked `publish=False`, not silently
    dropped), `has_tariff` / `tariffs_json` on `GR-PPC-Scs32679-L`, and `connectors_json` carrying
    `power_type`.
  - Data rules: UTF-8 BOM handling; grain `(location_id, evse_uid)` deduplication keeping first
    seen and incrementing `duplicate_evse_count`; stripped `str | int` keys excluding `bool`;
    invalid keys counted in `dropped_invalid_key_count`; fail-closed `BronzeExtractError` when a
    static file has no `publish` key; static `status` ignored even when present; out-of-range
    `last_updated` (`0001-01-01T00:30:00+01:00`) becomes `None`; corrupt/empty zip raises
    `BronzeExtractError`.
- `test_bronze_ducklake.py`:
  - Uses a local DuckLake catalog (`ATTACH 'ducklake:<tmp>/catalog.ducklake' (DATA_PATH '<tmp>/lake')`)
    and `LocalRawStore` backed by `tmp_path`.
  - Proves `init`, `load` for both feeds, Parquet files written under `<tmp>/lake`, row counts
    matching `bronze.ingest_manifest`.
  - Proves idempotency: second `load` skips with `"skipped_up_to_date"` and zero duplicate rows;
    `--force` replaces the day atomically with identical row counts.
  - Proves partial-day reload: adding another 10-minute slot for the same `dt` re-loads the day
    without duplicates and updates `bronze.ingest_manifest`.
  - Proves `raw/smoke/` objects are skipped and malformed object names under `raw/dynamic/` raise
    `MalformedObjectNameError` before modifying DuckLake.
- `test_catalog_security.py`:
  - Rejects Neon `-pooler` URLs and non-TLS `postgres://` URLs lacking `sslmode=require`.
  - Verifies password redaction in logs and formatted error messages.
  - Confirms no `packages/lake/src/` module reads `state` or imports `chargewatch.logger`.

## 12. Definition of done

- [x] `tasks/m2-002-bronze-lake.json` passes `python3 scripts/task_contract.py` (verified at PR #66 merge `6b86188`; brief archived after merge).
- [x] All offline tests pass: `uv run --frozen --all-packages pytest tests packages/lake/tests`,
      `uv run --frozen pytest`, `uv run --frozen --project dashboard pytest dashboard/tests`.
- [x] Lint, format, secret scan, and kit verification pass: `uv run --frozen ruff check`,
      `uv run --frozen ruff format --check`, `.venv/bin/python tools/pr_secret_scan.py --all`,
      `python3 scripts/verify_kit.py`.
- [x] `tests/test_write_path_guard.py` and `tests/test_guardrails.py` pass unchanged (logger
      package and Dockerfile remain strictly isolated).
- [x] Dev proof (owner-authorized run, 2026-12-16): 2 recent Standard-storage UTC days
      (`2026-12-14` and `2026-12-15`) copied read-only (`-n`) into `chargewatch-raw-gr-dev` and
      loaded into `gs://chargewatch-lake-gr-dev/ducklake/bronze/` and Neon `chargewatch-dev`:
      - `2026-12-14`: 1 static object (`10,263` rows: `102` `publish=false`, `10,161` `publish=true`),
        144 dynamic objects (`1,478,458` rows, `0` duplicates, `0` dropped).
      - `2026-12-15`: 1 static object (`10,269` rows: `103` `publish=false`, `10,166` `publish=true`),
        144 dynamic objects (`1,479,422` rows, `0` duplicates, `0` dropped).
      - Repeat `load --day 2026-12-14` returned `skipped_up_to_date` for both feeds (`0` rows written).
      - 8 Hive-partitioned Parquet files landed (`43.25 MiB` total); direct `COUNT(*)` on both
        Bronze tables matched `bronze.ingest_manifest` exactly.

### Implementation addendum (2026-12-16)

Post-smoke-test hardening landed in the consolidation PR (`chore/repo-003-m2-consolidation`):

- Disabled `gcsfs` experimental adaptive prefetching (`cache_type="readahead"`) to eliminate
  `PrefetchProducer` stderr warnings on DuckDB GCS reads.
- Hardened credential safety (`SecretStr` on `LakeSettings.neon_catalog_url`, embedded-URI and
  quoted-password redaction in `catalog.py`, distinct raw/lake GCS bucket check).
- Hardened `bronze.py` with monotonic day-replacement protection (refusing partition shrinkage
  unless `--force`), `INSERT ... BY NAME`, guaranteed staging table cleanup on extraction errors,
  and distinct-day filtering in `bronze_status`.

### Cloud Run Job packaging follow-up (2026-12-18)

Implemented in `feat/m2-003-bronze-cloud-run-job` (`tasks/m2-003-bronze-cloud-run-job.json`):

- Extracted canonical raw object layout into a stdlib-only workspace package
  `packages/raw-layout/` (`chargewatch-raw-layout`, module `chargewatch_raw`). Both `chargewatch`
  and `chargewatch-lake` depend on it, keeping `src/chargewatch/logger/` unchanged while removing
  `chargewatch`, `fastapi`, `uvicorn`, and `httpx` from `chargewatch-lake`.
- Extended `chargewatch-lake load --day` to accept `yesterday` and `today` (resolved in UTC) in
  addition to ISO dates (`YYYY-MM-DD`).
- Added `Dockerfile.lake` and `Dockerfile.lake.dockerignore` using
  `uv sync --frozen --no-dev --package chargewatch-lake`, non-root user `app`, and build-time
  DuckDB `ducklake` and `postgres` extension installation (requires Docker BuildKit, e.g.
  `DOCKER_BUILDKIT=1 docker build -f Dockerfile.lake ...`, so the per-Dockerfile ignore file is
  applied).
- Added dev OpenTofu resources in `infra/dev/` for an Artifact Registry repository
  (`chargewatch-lake`), a Cloud Run v2 Job (`chargewatch-bronze-loader`, `2` vCPU, `2Gi` RAM,
  `600s` timeout, `chargewatch-lake` SA, `CHARGEWATCH_NEON_SECRET_RESOURCE`), job-scoped
  `roles/run.invoker` for `chargewatch-scheduler`, and a paused-by-default UTC daily Cloud
  Scheduler trigger (`chargewatch-bronze-daily`). Job and Scheduler creation is gated on a
  non-empty `lake_image` variable so owner apply works cleanly before and after the first push.
