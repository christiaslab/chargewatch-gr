# M3: Contracts spec

*Status: approved by owner, implemented and verified in dev (2026-12-18). Amended by `docs/specs/silver-corrections.md` (2026-12-22). Implements the M3 Contracts milestone and resolves the location-level static publish parity edge cases noted in the 2026-12-16 audit. Read `AGENTS.md` and `GLOSSARY.md` first: their hard rules and domain terms bind every section below.*

## 1. Goal

Add deterministic Pydantic v2 data contracts, location-level static publish parity, and DuckLake quarantine tables downstream of Bronze inside `packages/lake/` (`chargewatch-lake`).

Upstream OCPI schema drift breaks M3 fail-closed and blocks downstream Silver transforms, while never touching M1 ingestion (`src/chargewatch/logger/` keeps capturing raw bytes unchanged, decision #15). Known feed defects (orphan charge points, conflicting duplicate publish flags, out-of-bounds coordinates, unknown status or power types) are routed into queryable, idempotent DuckLake quarantine tables rather than silently dropped.

## 2. Architecture boundary

```mermaid
flowchart LR
    raw[("GCS raw/<br/>immutable .json.zip")]
    load["M2: chargewatch-lake load<br/>static + dynamic"]
    b_evse[("cw.bronze.*_evse_snapshots<br/>+ ingest_manifest")]
    b_loc[("cw.bronze.static_locations<br/>grain: slot_utc, location_id")]
    val["M3: chargewatch-lake validate<br/>Pydantic v2 + outer join"]
    fail["Fail-closed exit != 0<br/>structural schema drift"]
    q[("cw.quarantine.*<br/>unmatched_charge_points<br/>contract_violations<br/>validation_runs")]
    silver["Next milestone:<br/>Silver SCD-2 transitions"]

    raw -->|read-only| load
    load --> b_evse
    load --> b_loc
    raw -.->|structural envelope check| val
    b_evse --> val
    b_loc --> val
    val -->|Tier 1 drift| fail
    val -->|Tier 2 defects + audit| q
    val -->|validated day| silver
```

## 3. Scope

**In:**

- Add `bronze.static_locations` (`cw.bronze.static_locations`) to M2 static extraction and transactional loading so 0-EVSE unpublished locations and conflicting duplicate `publish` flags are preserved with 100% parity against `dashboard/snapshot.py`.
- Add explicit `pydantic` dependency to `packages/lake/pyproject.toml` (already installed transitively via `pydantic-settings`; never added to root `pyproject.toml`).
- Implement `packages/lake/src/chargewatch_lake/contracts.py` (Pydantic v2 feed envelopes, entity row contracts, OCPI enums, Greece bounding box, fail-closed exceptions).
- Implement `packages/lake/src/chargewatch_lake/validate.py` (two-tier validation over raw envelopes + Bronze partitions + static/dynamic outer join + atomic DuckLake `quarantine` writes).
- Extend `packages/lake/src/chargewatch_lake/catalog.py` with `QUARANTINE_SCHEMA = "quarantine"`, `bronze.static_locations`, and the three `quarantine` tables (`unmatched_charge_points`, `contract_violations`, `validation_runs`).
- Add `chargewatch-lake validate --day YYYY-MM-DD|yesterday|today [--raw-dir PATH] [--bronze-only]` to `cli.py`.
- Offline unit and end-to-end DuckLake tests under `packages/lake/tests/` covering every data rule in `AGENTS.md` with the trimmed real fixture (`dashboard/tests/fixtures/`).

**Out:**

- Any change to `src/chargewatch/logger/`, root `pyproject.toml`, `Dockerfile`, or `.dockerignore`.
- Silver SCD-2 transition diffing (`polars`), SQLMesh models, Greek-to-Latin city normalisation, ELSTAT crosswalks, and AC/DC uptime metrics (Transitions and M4 milestones).
- Any model, LLM, or agent dependency.
- Modifying Cloud Run Job scheduling or production GCP resources (dev verification runs via CLI and/or dev Cloud Run Job override once merged).

## 4. Hard rules and invariants

- **Logger isolation (decision #15):** `src/chargewatch/` stays untouched. `tests/test_write_path_guard.py` passes unchanged.
- **Raw immutability (decision #5):** M3 opens raw objects strictly read-only.
- **No `state`, no static `status`:** Never read `state` from any location object (`tests/test_guardrails.py` enforces this statically across `packages/*/src/*.py`). Never read `status` from the static file.
- **Grain is `(location_id, evse_uid)`:** Never deduplicate or join charge points on `evse_uid` alone. Location-level publish flags join on `location_id`.
- **Idempotency:** Re-running `chargewatch-lake validate --day <day>` replaces the `dt = <day>` partition across all three `quarantine` tables in a single DuckLake transaction with identical counts and zero duplicate rows.

## 5. Bronze publish parity (`bronze.static_locations`)

M2 extracted only EVSE-level rows into `bronze.static_evse_snapshots`, which caused two parity gaps relative to `dashboard/snapshot.py`:
1. A static location with `evses: []` (0 EVSEs) and `publish: false` produced no Bronze row, so a dynamic snapshot for that `location_id` could not know it was unpublished.
2. When a static file listed the same `location_id` twice with conflicting flags (`publish: true` then `publish: false`), first-seen EVSE deduplication could retain `publish = true`, whereas `dashboard/snapshot.py` enforces **any `false` wins**.

### 5.1 Extraction rule

During `extract_static(raw_obj, zip_bytes)`:
- Aggregate every usable `location_id` into one `StaticLocationRow` per `(slot_utc, location_id)`:
  - `publish`: `False` if any entry for `location_id` has normalised `publish is False`; else `True` if any entry has `publish is True`; else `None`.
  - `publish_conflict`: `True` if duplicate entries for `location_id` carry at least two distinct non-null values (`True` and `False`).
  - `evse_count`: count of deduplicated usable EVSEs belonging to `location_id` in that static file (may be `0`).
  - Metadata fields (`country_code`, `party_id`, `city_raw`, `latitude`, `longitude`, `parking_type`, `energy_mix_json`): first non-null seen in feed order.
- Each `StaticEvseRow.publish` written to `bronze.static_evse_snapshots` is also updated with the resolved location-level `publish` value so both Bronze static tables always agree.

### 5.2 Table schema (`cw.bronze.static_locations`)

Grain: `(slot_utc, location_id)`. Partitioned by `dt`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date from `RawObject.slot.date()` |
| `slot_utc` | `TIMESTAMPTZ` | no | UTC slot from `RawObject.slot` |
| `source_object` | `VARCHAR` | no | Canonical GCS object name |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `country_code` | `VARCHAR` | yes | Location `country_code` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `publish` | `BOOLEAN` | yes | Resolved flag (any `false` wins) |
| `publish_conflict` | `BOOLEAN` | no | `true` if duplicate entries disagreed on `publish` |
| `evse_count` | `INTEGER` | no | Deduplicated usable EVSEs at this location (`>= 0`) |
| `city_raw` | `VARCHAR` | yes | Raw `city` as served |
| `latitude` | `DOUBLE` | yes | Parsed `coordinates.latitude` |
| `longitude` | `DOUBLE` | yes | Parsed `coordinates.longitude` |
| `parking_type` | `VARCHAR` | yes | Raw `parking_type` |
| `energy_mix_json` | `VARCHAR` | yes | Compact JSON if present |

`load_day(..., feed="static")` writes both `bronze.static_evse_snapshots` and `bronze.static_locations` inside the same DuckLake transaction.

## 6. Two-tier Pydantic v2 contracts (`contracts.py`)

Entity models use `ConfigDict(extra="allow")` so additive upstream OCPI fields do not break validation, while structural requirements and typed domain rules are enforced strictly.

### 6.1 Allowed domain constants

- `OCPI_STATUS_VALUES`: `AVAILABLE`, `BLOCKED`, `CHARGING`, `INOPERATIVE`, `OUTOFORDER`, `PLANNED`, `REMOVED`, `RESERVED`, `UNKNOWN` (OCPI 2.2.1).
- `OCPI_POWER_TYPES`: `AC_1_PHASE`, `AC_2_PHASE`, `AC_2_PHASE_SPLIT`, `AC_3_PHASE`, `DC`.
- Greece coordinate bounding box: `latitude` in `[34.5, 42.0]`, `longitude` in `[19.0, 30.0]` (covers Gavdos to Evros and Othonoi to Kastellorizo with margin).

### 6.2 Tier 1: Fail-closed structural drift (`ContractViolationError`)

Any Tier 1 violation raises `ContractViolationError` (or subclass `DisjointFeedsContractError`), makes **no** quarantine write for the failed day, and exits the CLI with non-zero status:

1. **Raw JSON envelope drift** (checked on the day's static raw archive plus first and last dynamic raw archives whenever a raw store is available and `--bronze-only` is not set):
   - Archive unreadable / invalid UTF-8-BOM JSON / top-level document not a dict or missing `Locations: list`.
   - Static archive has zero usable locations or zero locations carrying a `"publish"` key.
   - Structural OCPI key drift across a non-empty feed: zero locations carry `"id"`, or (when locations exist) zero locations carry `"evses"` as a list, or (when EVSEs exist) zero EVSEs carry `"uid"`, or (in dynamic, when EVSEs exist) zero EVSEs carry `"status"`.
2. **Missing Bronze static partition for an active dynamic day:** Dynamic rows exist for `dt` in `bronze.dynamic_evse_snapshots`, but `bronze.static_locations` has `0` rows for `dt` (prevents validating dynamic without a publish filter).
3. **Disjoint feeds (`DisjointFeedsContractError`):** Both `bronze.static_locations` and `bronze.dynamic_evse_snapshots` are non-empty for `dt`, yet share zero `location_id` values (catches swapped URLs or mismatched registries, matching `dashboard/snapshot.py`).

If both feeds have zero rows for `dt`, `validate_day` returns status `"skipped_empty"` without failing.

### 6.3 Tier 2: Data-quality defects -> Quarantine

Validated through Pydantic v2 models (`StaticLocationContract`, `StaticEvseContract`, `DynamicEvseContract`). Violations are persisted to `cw.quarantine.contract_violations` and never fail the batch:

| Feed | Entity | Rule | Condition |
|---|---|---|---|
| `static` | `location` | `publish_conflict` | `publish_conflict is True` on `bronze.static_locations` |
| `static` | `location` | `incomplete_coords` | Exactly one of `latitude` or `longitude` is `None` |
| `static` | `location` | `coords_out_of_greece` | Non-null `(latitude, longitude)` falls outside `[34.5, 42.0]` x `[19.0, 30.0]` |
| `static` | `evse` | `invalid_connectors_json` | `connectors_json` is not valid JSON list of connector objects |
| `static` | `evse` | `invalid_power_type` | Non-null `power_type` not in `OCPI_POWER_TYPES` |
| `static` | `evse` | `negative_connector_rating` | Any of `max_voltage`, `max_amperage`, `max_electric_power` is `< 0` |
| `dynamic` | `evse` | `missing_status` | `status` is `None` or blank |
| `dynamic` | `evse` | `unknown_status` | Stripped `status` not in `OCPI_STATUS_VALUES` |
| `dynamic` | `evse` | `invalid_tariffs_json` | `has_tariff is True` with missing or structurally invalid `tariffs_json` |
| `dynamic` | `evse` | `negative_connector_count` | `connector_count < 0` |

Note: missing `parking_type` (32% of live Greek locations) and stale/null `last_updated` (data-quality metric tracked downstream) are intentionally **not** contract violations.

### 6.4 Distinct-tuple validation for dynamic scale (1.48M rows/day)

Running Python Pydantic validation row-by-row over 144 identical dynamic snapshots (1.48M rows/day) wastes CPU and bloats quarantine 144x. Instead:
- Static locations (~4,400 rows) and static EVSEs (~10,300 rows) are validated directly through `StaticLocationContract` and `StaticEvseContract`.
- Dynamic Bronze rows for `dt` are grouped in DuckDB by `(location_id, evse_uid, party_id, status, connector_count, has_tariff, tariffs_json)` with `COUNT(*) AS occurrence_count` (~12k to 25k distinct tuples/day), and **every** distinct tuple is validated through `DynamicEvseContract`. Every dynamic row is checked through Pydantic with zero sampling gaps, keeping full-day validation under a few seconds and well below 2 GiB RAM.

## 7. Outer join and publish filter semantics

For day `dt`, using the latest static slot of `dt` (typically 1 slot/day) against all dynamic slots of `dt`:

1. **Publish filter (location level):**
   - Look up `publish` from `bronze.static_locations` on `location_id`.
   - Any dynamic `location_id` where static `publish IS FALSE` is excluded from published analytics and counted in `static_unpublished_locations` (matching `GLOSSARY.md` and `dashboard/snapshot.py`). It is **not** quarantined as an orphan.
2. **Outer join on `(location_id, evse_uid)` (excluding unpublished locations):**
   - **Matched published charge points:** distinct `(location_id, evse_uid)` present in both dynamic and published static (`publish IS NOT FALSE`). Counted in `dynamic_published_charge_points`.
   - **`dynamic_only` orphans** -> `cw.quarantine.unmatched_charge_points`:
     - `reason = "dynamic_only_location"`: dynamic `location_id` does not exist in `bronze.static_locations`.
     - `reason = "dynamic_only_evse"`: dynamic `location_id` exists in `bronze.static_locations` (and is not `publish IS FALSE`), but `(location_id, evse_uid)` does not exist in `bronze.static_evse_snapshots`.
   - **`static_only` orphans** -> `cw.quarantine.unmatched_charge_points`:
     - `reason = "static_only_evse"`: published static `(location_id, evse_uid)` never appears in `bronze.dynamic_evse_snapshots` for `dt`.
     - `reason = "static_only_location_no_evses"`: published static location with `evse_count == 0` whose `location_id` never appears in dynamic for `dt`.

## 8. DuckLake `quarantine` schema (`cw.quarantine.*`)

All three tables are partitioned by `dt` and replaced atomically in one DuckLake transaction per `validate_day` call.

### 8.1 `cw.quarantine.unmatched_charge_points`

Grain: `(dt, side, location_id, evse_uid)` (with `evse_uid` nullable only for `static_only_location_no_evses`).

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | Validated UTC date |
| `side` | `VARCHAR` | no | `"dynamic_only"` or `"static_only"` |
| `reason` | `VARCHAR` | no | `"dynamic_only_location"`, `"dynamic_only_evse"`, `"static_only_evse"`, `"static_only_location_no_evses"` |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `evse_uid` | `VARCHAR` | yes | Normalised EVSE `uid` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `first_slot_utc` | `TIMESTAMPTZ` | no | Earliest slot observed for `dt` |
| `last_slot_utc` | `TIMESTAMPTZ` | no | Latest slot observed for `dt` |
| `slot_count` | `INTEGER` | no | Number of slots observed for `dt` |
| `recorded_at_utc` | `TIMESTAMPTZ` | no | UTC timestamp when recorded |

### 8.2 `cw.quarantine.contract_violations`

Grain: `(dt, feed, entity_type, rule, location_id, evse_uid, observed_value)`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | Validated UTC date |
| `feed` | `VARCHAR` | no | `"dynamic"` or `"static"` |
| `entity_type` | `VARCHAR` | no | `"location"` or `"evse"` |
| `rule` | `VARCHAR` | no | Violation rule identifier (section 6.3) |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `evse_uid` | `VARCHAR` | yes | Normalised EVSE `uid` (`NULL` for location rules) |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `observed_value` | `VARCHAR` | yes | Offending value (truncated to 200 chars) |
| `detail` | `VARCHAR` | no | Short Pydantic / contract error message |
| `occurrence_count` | `INTEGER` | no | Number of Bronze rows matching this violation on `dt` |
| `recorded_at_utc` | `TIMESTAMPTZ` | no | UTC timestamp when recorded |

### 8.3 `cw.quarantine.validation_runs`

Grain: `dt` (one row per validated UTC date).

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | Validated UTC date |
| `status` | `VARCHAR` | no | `"passed"`, `"passed_with_quarantine"`, or `"skipped_empty"` |
| `static_locations_total` | `BIGINT` | no | Total static locations in `bronze.static_locations` for `dt` |
| `static_unpublished_locations` | `BIGINT` | no | Static locations with `publish IS FALSE` |
| `static_publish_conflicts` | `BIGINT` | no | Static locations with `publish_conflict IS TRUE` |
| `dynamic_published_charge_points` | `BIGINT` | no | Distinct published `(location_id, evse_uid)` matched in dynamic |
| `dynamic_only_count` | `BIGINT` | no | Distinct `dynamic_only` rows written to `unmatched_charge_points` |
| `static_only_count` | `BIGINT` | no | Distinct `static_only` rows written to `unmatched_charge_points` |
| `violation_count` | `BIGINT` | no | Rows written to `contract_violations` |
| `bronze_duplicate_evse_count` | `BIGINT` | no | Sum of `duplicate_evse_count` from `bronze.ingest_manifest` for `dt` |
| `bronze_dropped_key_count` | `BIGINT` | no | Sum of `dropped_invalid_key_count` from `bronze.ingest_manifest` for `dt` |
| `validated_at_utc` | `TIMESTAMPTZ` | no | UTC timestamp of validation run |

## 9. CLI interface (`chargewatch-lake`)

- `chargewatch-lake init`: creates `bronze` (including `bronze.static_locations`) and `quarantine` schemas idempotently.
- `chargewatch-lake validate --day YYYY-MM-DD|yesterday|today [--raw-dir PATH] [--bronze-only]`:
  - Unless `--bronze-only` is passed, resolves `RawStore` (from `--raw-dir` or `CHARGEWATCH_RAW_BUCKET`) and runs Tier 1 raw envelope validation before Bronze validation.
  - Prints one structured JSON line: `{"event": "m3_validate", ...}`.
  - Exits `0` for `"passed"`, `"passed_with_quarantine"`, or `"skipped_empty"`.
  - Exits non-zero with a clean error message on Tier 1 `ContractViolationError` (leaving any prior quarantine rows untouched).

## 10. Real-fixture and offline test matrix

All tests run completely offline (no network, no GCP, no Neon) against local DuckLake + `LocalRawStore` and the trimmed real fixture (`dashboard/tests/fixtures/`):

- **Real-fixture parity (`test_contracts_real_fixture.py`):**
  - Load `dashboard/tests/fixtures/static.json` and `dynamic.json` (zipped with UTF-8 BOM) into Bronze, then run `validate_day`.
  - Assert exact parity with `dashboard/snapshot.py`:
    - Same published charge point set at grain `(location_id, evse_uid)` (including shared `uid` across distinct locations: `GR-PPC-E0000001996-2` and `974`).
    - Same unpublished locations excluded (`GR-PPC-Scs32624-L`, `GR-NRG-S16`).
    - Deliberate dynamic-only orphan `GR-LDL-S38393180` lands in `quarantine.unmatched_charge_points` with `side="dynamic_only"`, `reason="dynamic_only_location"`, never silently dropped.
    - Every real fixture status, connector `power_type`, and `_openapiTariffs` payload passes Pydantic without false positives.
- **Publish parity edge cases:**
  - 0-EVSE static location with `publish: false` lands in `bronze.static_locations` and blocks dynamic EVSEs with the same `location_id`.
  - Duplicate `location_id` in static with `publish: true` then `publish: false` resolves to `publish = False`, sets `publish_conflict = True`, and logs a `publish_conflict` row in `quarantine.contract_violations`.
- **Tier 1 fail-closed tests:**
  - Missing `"Locations"` key, missing `"publish"` key in static, renamed `"evses"` key across a feed, missing Bronze static partition when dynamic exists, and disjoint static/dynamic feeds all raise `ContractViolationError` and write zero rows to `quarantine.*`.
- **Tier 2 quarantine & idempotency tests:**
  - Unknown OCPI status, invalid `power_type`, coordinates outside Greece, incomplete coordinates, negative electrical ratings, invalid `tariffs_json` / `connectors_json`, `dynamic_only_evse`, and `static_only_evse` all route cleanly to `quarantine.*`.
  - Re-running `validate_day` twice yields identical counts and zero duplicate rows in all three `quarantine` tables.
- **Guardrails unchanged:**
  - `tests/test_write_path_guard.py`, `tests/test_guardrails.py` (including no `state` field access), `tests/test_agent_text.py`, `tools/pr_secret_scan.py --all`, and `scripts/verify_kit.py` all pass.

## 11. Definition of done

- [x] Owner approves `docs/specs/m3-contracts.md` (2026-12-18).
- [x] `bronze.static_locations` and `cw.quarantine.*` implemented and verified offline with real-fixture parity tests against `dashboard/snapshot.py`.
- [x] All checks pass: `ruff check`, `ruff format --check`, `pytest` (root + lake + dashboard), `pr_secret_scan.py --all`, `verify_kit.py`.
- [x] Owner-authorised dev proof: backfill `bronze.static_locations` (`--feed static --force`) on a dev day (`2026-12-17`) and run `chargewatch-lake validate --day 2026-12-17` against dev GCS + Neon, inspecting `cw.quarantine.validation_runs`, `unmatched_charge_points`, and `contract_violations` and verifying repeat idempotency.
