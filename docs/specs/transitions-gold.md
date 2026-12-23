# Transitions (SCD-2) and Gold marts spec

*Status: approved by owner (2026-12-18). Both increments, A (Silver) and B (Gold), are implemented and verified in dev on 2026-12-14 to 2026-12-18. Amended by `docs/specs/silver-corrections.md` (2026-12-22) and, for Gold, by decisions #30 and #31 (2026-12-23, `docs/specs/daily-run.md`). Implements the Silver SCD-2 transitions and Gold marts milestone in two increments (Increment A: Silver Polars SCD-2 in DuckLake; Increment B: Gold tables and views in Neon Postgres behind `agent_ro`). Read `AGENTS.md`, `GLOSSARY.md`, `docs/decisions.md`, and `docs/specs/m3-contracts.md` first: their hard rules and domain terms bind every section below.*

## 1. Goal

Turn validated daily Bronze snapshots (`cw.bronze.*`) into compact, queryable Silver SCD-2 state-transition intervals (`cw.silver.*` in DuckLake) and publish uptime and coverage marts, with AC and DC apart, into plain Neon Postgres (`gold.*`) served exclusively through the read-only `agent_ro` role.

This milestone delivers the core analytical engine of ChargeWatch GR:
- **Storage compaction (decision #6, #29):** Replace ~1.48M daily dynamic snapshot rows with ~20k to 40k day-clipped SCD-2 interval rows (~40-70x smaller) while preserving exact timestamps and transition history.
- **Honest gap accounting:** Distinguish operator-reported OCPI `UNKNOWN` status from observation gaps (`archive_gap`, `evse_absent`), exclude both from the uptime denominator, and publish `coverage_share` alongside every uptime figure.
- **Data-rule parity:** Enforce publish filtering, `(location_id, evse_uid)` grain, same-day M3 quarantine alignment, dynamic-only status, Greek-to-Latin city normalisation, ELSTAT NUTS-2 region assignment, and AC and DC apart in every view.
- **Hard read-only boundary (decision #7):** Materialise Gold into plain Neon Postgres `gold.*` so the downstream semantic layer (M4), NL-to-SQL agent (M5), and MCP server (M6) never touch DuckLake, GCS, or write privileges.

## 2. Architecture boundary

```mermaid
flowchart LR
    raw[("GCS raw/<br/>immutable .json.zip")]
    bronze[("M2 DuckLake<br/>cw.bronze.*")]
    val["M3 validate<br/>Pydantic + outer join"]
    quar[("M3 DuckLake<br/>cw.quarantine.*")]
    silver_job["Increment A: Polars diff<br/>chargewatch-lake silver"]
    silver[("Silver DuckLake<br/>cw.silver.evse_status_intervals<br/>cw.silver.dim_charge_points<br/>cw.silver.silver_runs")]
    gold_job["Increment B: daily build + checks<br/>chargewatch-lake gold"]
    gold[("Neon Postgres gold.*<br/>tables: dim_charge_points, daily_evse_uptime<br/>views: operator, region, city")]
    agent["M4/M5/M6 consumers<br/>agent_ro (SELECT only)"]

    raw -->|read-only| bronze
    bronze --> val
    val -->|gate: passed| silver_job
    val --> quar
    bronze -->|single-pass temp stage| silver_job
    silver_job --> silver
    silver -->|one day at a time| gold_job
    gold_job --> gold
    gold -->|agent_ro| agent
```

## 3. Scope and increment split

The spec defines both layers end-to-end so the Silver-to-Gold contract is locked once. Implementation ships in two bounded increments (two separate worktrees and PRs):

### Increment A: Silver SCD-2 transitions and cleaned dimensions (`packages/lake/`)

**In:**
- Add `polars` dependency to `packages/lake/pyproject.toml` (decision #8; never added to root `pyproject.toml` or `dashboard/`).
- Add `SILVER_SCHEMA = "silver"` and table DDL (`evse_status_intervals`, `dim_charge_points`, `silver_runs`) to `packages/lake/src/chargewatch_lake/catalog.py`.
- Implement `packages/lake/src/chargewatch_lake/elstat_regions.py` and `packages/lake/src/chargewatch_lake/geo.py`: deterministic Greek-to-Latin city normalisation (`city_latin`) and offline ELSTAT 13-region (NUTS-2) point-in-polygon assignment with zero native GIS dependencies.
- Implement `packages/lake/src/chargewatch_lake/silver.py`: M3 validation gate, single-pass Bronze staging, Polars day-clipped SCD-2 interval builder, static dimension enrichment (AC/DC `power_class`, `max_power_kw`, `power_band`, `city_latin`, `elstat_region_*`), and atomic per-day DuckLake writes.
- Add `chargewatch-lake silver --day YYYY-MM-DD|yesterday|today` to `packages/lake/src/chargewatch_lake/cli.py` and expose `silver` in `init_lake_schemas`.
- Offline unit and end-to-end DuckLake tests under `packages/lake/tests/` covering every transition, gap, midnight carry-over, AC/DC, city, and ELSTAT region rule, plus real-fixture tests.
- Live dev verification over multi-day dev Bronze partitions (`2026-12-14`, `2026-12-15`, `2026-12-17`).

**Out of Increment A:**
- Neon `gold` schema DDL and `agent_ro` role provisioning (Increment B).
- Any change to `src/chargewatch/logger/`, root `pyproject.toml`, `Dockerfile`, `dashboard/`, or production GCP resources.

### Increment B: Gold tables, views and `agent_ro` isolation (`packages/lake/`)

*Reshaped 2026-12-23 by decision #30: two stored tables, plain SQL views, no SQLMesh and no `warehouse/` project.*

**In:**
- Implement `packages/lake/src/chargewatch_lake/gold.py` and `chargewatch-lake gold --day`: read `cw.silver.*` for one day, check it, and replace that day in Neon Postgres.
- Add `packages/lake/src/chargewatch_lake/sql/gold_schema.sql`: the tables `gold.days`, `gold.dim_charge_points` and `gold.daily_evse_uptime`, and the views `gold.daily_operator_uptime`, `gold.daily_region_uptime` and `gold.daily_city_uptime`.
- Add `packages/lake/src/chargewatch_lake/sql/agent_ro.sql`: the locked-down `agent_ro` role (read-only `SELECT` on `gold.*`, denied writes and denied access to DuckLake catalog tables).
- Offline tests of the build, the checks and the views, and an `agent_ro` privilege proof.
- Live dev proof on Neon: build the loaded days, measure storage per day, run the `agent_ro` queries.

**Out of Increment B:**
- Semantic layer definitions (M4), NL-to-SQL agent and evals (M5), MCP server (M6), and Cloud Run Job scheduling updates (follow-up once dev Gold proof passes).
- Any model, LLM, or agent dependency.

## 4. Locked design rulings (2026-12-18)

1. **Day-clipped SCD-2 intervals partitioned by `dt`:** Every Silver table is partitioned by UTC `dt` and replaced atomically (`DELETE WHERE dt = ?` then `INSERT`). Historical partitions are never mutated, avoiding experimental DuckLake deletion vectors (decision #3) and guaranteeing clean idempotent backfills. Midnight continuity is tracked via `carried_in_from_prev_day` so multi-day spell stitching and transition counts remain exact.
2. **Observation gap threshold `> 20 min` (`> 2 * 10-min` cadence):** Consecutive observations up to `1,200s` apart maintain continuity. Any gap strictly greater than `1,200s` (`>= 30 min`, i.e., 2+ missed 10-min slots) closes the prior observed state after one normal cadence (`+600s`) and emits an explicit `UNOBSERVED` interval (`interval_kind = 'archive_gap'` or `'evse_absent'`). Operator-reported OCPI `UNKNOWN` stays strictly separate (`interval_kind = 'observed'`, `uptime_bucket = 'ocpi_unknown'`).
3. **Uptime and coverage formula:** `uptime_share = up_sec / (up_sec + down_sec)` (excluding `ocpi_unknown`, `not_live`, `invalid`, and `unobserved` from the denominator). Every uptime metric is paired with `coverage_share = (up_sec + down_sec) / total_window_sec` plus separate `ocpi_unknown_share` and `unobserved_share`.
4. **Same-day static join (`dt` only):** Silver joins `bronze.static_locations` and `bronze.static_evse_snapshots` for the same UTC date `dt`, keeping 1:1 parity with M3 quarantine and zero look-ahead dependency on `dt + 1`. Newly commissioned charge points appearing mid-day after the `03:00 UTC` static capture stay quarantined as `dynamic_only` on `dt` and enter Silver on `dt + 1`.

## 5. Hard rules and invariants

- **Logger isolation (decision #15):** `src/chargewatch/` stays untouched. `tests/test_write_path_guard.py` passes unchanged.
- **Raw immutability (decision #5):** Neither Silver nor Gold ever writes to or deletes from `raw/`.
- **DuckDB 2.0 cursor discipline:** Every scalar query against the Postgres-backed DuckLake catalog materialises via `.fetchall()[0]` (never `.fetchone()`) to prevent `ResourceInUseException`.
- **Stage once, query locally:** Silver stages the day's Bronze partitions into local DuckDB temp tables once per `build_silver_day` call (dropping them in `finally:`), avoiding repeated GCS Parquet scans.
- **No `state`, no static `status`:** Never read `state` from any location object (`tests/test_guardrails.py`). Never read `status` from static Bronze tables.
- **Grain is `(location_id, evse_uid)`:** Never deduplicate, diff, or join charge points on `evse_uid` alone.
- **Transitions from snapshot diffs only:** Never infer transitions or durations from `evse_last_updated_utc`. Keep `evse_last_updated_utc` solely to compute the daily `stale_slot_share` quality indicator.
- **Strict accounting invariant:** For every active published charge point on day `dt`, its intervals in `cw.silver.evse_status_intervals` are non-overlapping, contiguous across `[dt 00:00Z, dt+1 00:00Z)`, and sum to exactly `86,400` seconds.

## 6. Increment A: Silver SCD-2 design (`cw.silver.*`)

### 6.1 M3 validation gate

`build_silver_day(con, day)` begins by reading `cw.quarantine.validation_runs` for `dt = day`:
- If no row exists: raise `SilverPrerequisiteError("M3 validation has not run for <day>; run chargewatch-lake validate --day <day> first")` and write nothing.
- If `status == 'skipped_empty'`: record `status = 'skipped_empty'` in `cw.silver.silver_runs` (with zero counts) and return cleanly.
- If `status IN ('passed', 'passed_with_quarantine')`: proceed.

### 6.2 Charge-point membership and static enrichment

Using the latest `slot_utc` for `dt` in `bronze.static_locations` and `bronze.static_evse_snapshots`:
1. Filter static locations to `publish IS NOT FALSE` (matching M3 and `dashboard/snapshot.py`).
2. Join published static locations to `bronze.static_evse_snapshots` on `(slot_utc, location_id)` to obtain the day's published static charge points at grain `(location_id, evse_uid)`.
3. Inner-join `bronze.dynamic_evse_snapshots` (for `dt`) against published static charge points on `(location_id, evse_uid)`. This excludes unpublished locations and `dynamic_only` orphans identically to M3.
4. Published static charge points with zero dynamic observations on `dt` are recorded in `cw.silver.dim_charge_points` with `in_dynamic_on_dt = false` and do **not** generate synthetic 24-hour intervals in `cw.silver.evse_status_intervals` (they remain tracked as `static_only` in `cw.quarantine.unmatched_charge_points`).

### 6.3 Power class, power band, city normalisation, and ELSTAT regions

#### Power class and rating (from `connectors_json`)
Each connector entry in `connectors_json` has `{id, standard, format, power_type, max_voltage, max_amperage, max_electric_power}`:
- `power_type` upper-cased:
  - `"DC"` -> DC
  - `"AC_1_PHASE"`, `"AC_2_PHASE"`, `"AC_2_PHASE_SPLIT"`, `"AC_3_PHASE"` -> AC
  - missing or invalid -> ignored (never guessed)
- Charge-point `power_class`:
  - `"DC"`: at least one known connector and all known connectors are DC
  - `"AC"`: at least one known connector and all known connectors are AC
  - `"MIXED"`: has both AC and DC connectors
  - `"UNKNOWN"`: zero connectors with a known `power_type`
- Charge-point `max_power_kw`:
  - Per connector: take `max_electric_power` if `> 0` (OCPI 2.2.1 unit is Watts, divided by `1000.0`; verified against live dev data during Increment A dev proof). If `max_electric_power` is null, fall back to `max_voltage * max_amperage / 1000.0` (single-phase / DC) or `sqrt(3) * max_voltage * max_amperage / 1000.0` (`AC_3_PHASE`) when both voltage and amperage are `> 0`.
  - Charge-point `max_power_kw` is the maximum across its connectors (rounded to 2 decimals), or `NULL` if no connector yields a positive rating.
- Charge-point `power_band` (matching `docs/data-notes.md` Finding 5):
  - `NULL` -> `"UNKNOWN"`
  - `<= 7.4` -> `"<=7.4kW"`
  - `<= 22.0` -> `"7.4-22kW"`
  - `<= 50.0` -> `"22-50kW"`
  - `<= 150.0` -> `"50-150kW"`
  - `> 150.0` -> `">150kW"`

#### City normalisation (`city_latin` in `geo.py`)
Pure deterministic pipeline over `city_raw`:
1. Strip whitespace and collapse internal spaces; return `NULL` if blank.
2. Unicode NFD decomposition to strip Greek tonos and dialytika combining marks; fold case.
3. Transliterate Greek characters to Latin using ELOT 743 (ISO 843) digraphs (`ΟΥ -> OU`, `ΑΙ -> AI`, `ΕΙ -> EI`, `ΟΙ -> OI`, `ΜΠ -> B/MP`, `ΝΤ -> D/NT`, `ΓΚ/ΓΓ -> G/NG`, `Θ -> TH`, `Χ -> CH`, `Ψ -> PS`, `Ξ -> X`, etc.).
4. Apply a curated canonical alias table for major Greek cities and common English/Greek spellings (`ATHINA` / `ATHENS` / `ATHINAI` -> `Athens`, `THESSALONIKI` / `SALONIKA` -> `Thessaloniki`, `PEIRAIAS` / `PIRAEUS` -> `Piraeus`, `PATRA` / `PATRAS` -> `Patras`, `IRAKLEIO` / `HERAKLION` -> `Heraklion`, `LARISA` / `LARISSA` -> `Larissa`, `KERKYRA` / `CORFU` -> `Corfu`, `RODOS` / `RHODES` -> `Rhodes`, `VOLOS` -> `Volos`, `IOANNINA` -> `Ioannina`, `CHANIA` -> `Chania`, etc.).
5. Title-case remaining transliterated Latin names so `ATHENS`, `Αθήνα`, `ΑΘΗΝΑ`, and `Athina` all resolve identically to `"Athens"`.

#### ELSTAT NUTS-2 region assignment (`elstat_regions.py`, `geo.py`)
Assign one of the 13 Greek ELSTAT NUTS-2 regions from validated `(latitude, longitude)` (in `[34.5, 42.0] x [19.0, 30.0]`) using pure-Python ray-casting point-in-polygon over bundled simplified polygon data (`packages/lake/src/chargewatch_lake/elstat_regions.py`, zero native GIS dependencies):
- Codes: `EL30` (Attica), `EL41` (North Aegean), `EL42` (South Aegean), `EL43` (Crete), `EL51` (Eastern Macedonia and Thrace), `EL52` (Central Macedonia), `EL53` (Western Macedonia), `EL54` (Epirus), `EL61` (Thessaly), `EL62` (Ionian Islands), `EL63` (Western Greece), `EL64` (Central Greece), `EL65` (Peloponnese).
- Coastal fallback: if a point lies just outside simplified coastlines (e.g., ferry port or island pier), assign the nearest polygon boundary within `5 km`; otherwise assign `("UNKNOWN", "UNKNOWN")`.
- Using coordinates instead of a city crosswalk guarantees near-100% regional coverage across small towns and highway rest stops (all 4,251 static coordinates in `docs/data-notes.md` parse cleanly inside Greece).

### 6.4 Polars day-clipped SCD-2 diff algorithm

Constants:
- `CADENCE_SEC = 600` (10 min)
- `GAP_THRESHOLD_SEC = 1200` (20 min = `2 * CADENCE_SEC`)
- Day bounds: `day_start_utc = dt 00:00:00Z`, `day_end_utc = (dt + 1) 00:00:00Z`.

Inputs:
- `dynamic_df`: Polars DataFrame of matched published dynamic rows for `dt`, columns `(location_id, evse_uid, party_id, slot_utc, status)` sorted by `(location_id, evse_uid, slot_utc)`. Raw `status` is stripped and upper-cased (`None` or blank becomes `"MISSING"`).
- `archive_slots`: sorted set of all `slot_utc` values in `bronze.ingest_manifest` for `feed = 'dynamic'` and `dt = day`.
- `prev_day_tail`: optional Polars DataFrame of the final observed interval per `(location_id, evse_uid)` from `cw.silver.evse_status_intervals` where `dt = day - 1` and `interval_kind = 'observed'`, giving `(location_id, evse_uid, prev_last_slot_utc, prev_status)`.

For each active charge point with sorted observations `(t_0, s_0), ..., (t_{n-1}, s_{n-1})` on `dt`:

1. **Leading edge `[day_start_utc, t_0)`:**
   - If `t_0 == day_start_utc`:
     - If `prev_day_tail` exists and `t_0 - prev_last_slot_utc <= GAP_THRESHOLD_SEC`:
       - If `s_0 == prev_status`: first interval has `carried_in_from_prev_day = True`, `is_transition_in = False`, `prev_status = None`.
       - If `s_0 != prev_status`: first interval has `carried_in_from_prev_day = False`, `is_transition_in = True`, `prev_status = prev_status`.
     - Else: `carried_in_from_prev_day = False`, `is_transition_in = False`, `prev_status = None`.
   - If `t_0 > day_start_utc`:
     - If `prev_day_tail` exists and `t_0 - prev_last_slot_utc <= GAP_THRESHOLD_SEC` (for example `prev = 23:50Z`, `t_0 = 00:10Z`):
       - Emit observed span `[day_start_utc, t_0)` with status `prev_status`, `carried_in_from_prev_day = True`, `slot_count = 0` (coalesces with `s_0` if `s_0 == prev_status`, or transitions cleanly to `s_0` at `t_0` with `is_transition_in = True`).
     - Else:
       - Emit `UNOBSERVED` span `[day_start_utc, t_0)` with `interval_kind = 'archive_gap'` if no slot in `archive_slots` falls in `[day_start_utc, t_0)`, else `'evse_absent'`.
2. **Interior transitions `(t_i, s_i) -> (t_{i+1}, s_{i+1})`:**
   - Let `delta = (t_{i+1} - t_i).total_seconds()`.
   - If `delta <= GAP_THRESHOLD_SEC` (`600s` or `1200s`):
     - Observed span `[t_i, t_{i+1})` has status `s_i`.
     - If `s_{i+1} != s_i`: the interval starting at `t_{i+1}` marks `is_transition_in = True` and `prev_status = s_i`.
   - If `delta > GAP_THRESHOLD_SEC` (`>= 1800s`):
     - Close observed span at `t_i + 600s`: `[t_i, t_i + 600s)` has status `s_i`.
     - Emit `UNOBSERVED` span `[t_i + 600s, t_{i+1})` with `status = None`, `slot_count = 0`, `is_transition_in = False`, `prev_status = None`.
     - Set `interval_kind = 'archive_gap'` if no slot in `archive_slots` falls in `[t_i + 600s, t_{i+1})`, else `'evse_absent'`.
     - Next observed span opens at `t_{i+1}` with `status = s_{i+1}`, `is_transition_in = False`, `prev_status = None`.
3. **Trailing edge `[t_{n-1}, day_end_utc)`:**
   - Observed span covers `[t_{n-1}, min(t_{n-1} + 600s, day_end_utc))` with status `s_{n-1}`.
   - If `t_{n-1} + 600s < day_end_utc`: emit `UNOBSERVED` span `[t_{n-1} + 600s, day_end_utc)` with `interval_kind = 'archive_gap'` if no slot in `archive_slots` falls in `[t_{n-1} + 600s, day_end_utc)`, else `'evse_absent'`.
4. **Coalesce adjacent identical spans:**
   - Merge consecutive spans for the same `(location_id, evse_uid)` whenever `prev.valid_to_utc == curr.valid_from_utc` and `(prev.interval_kind, prev.status) == (curr.interval_kind, curr.status)`.
   - Sum `slot_count`; preserve the first span's `valid_from_utc`, `prev_status`, `is_transition_in`, and `carried_in_from_prev_day`; take the last span's `valid_to_utc` and latest `last_observed_slot_utc`; set `duration_sec = int((valid_to_utc - valid_from_utc).total_seconds())`.

### 6.5 OCPI status to `uptime_bucket` mapping

| `interval_kind` | `status` | `uptime_bucket` | In `uptime_share` numerator | In `uptime_share` denominator | In `coverage_share` numerator |
|---|---|---|---|---|---|
| `observed` | `AVAILABLE`, `CHARGING`, `RESERVED` | `up` | yes | yes | yes |
| `observed` | `OUTOFORDER`, `INOPERATIVE`, `BLOCKED` | `down` | no | yes | yes |
| `observed` | `UNKNOWN` | `ocpi_unknown` | no | no | no |
| `observed` | `PLANNED`, `REMOVED` | `not_live` | no | no | no |
| `observed` | `MISSING` or other non-OCPI value | `invalid` | no | no | no |
| `archive_gap` | `NULL` | `unobserved` | no | no | no |
| `evse_absent` | `NULL` | `unobserved` | no | no | no |

### 6.6 DuckLake `silver` table schemas (`cw.silver.*`)

All three tables are partitioned by `dt` and replaced atomically in a single DuckLake transaction per `build_silver_day` call.

#### `cw.silver.evse_status_intervals`
Grain: `(dt, location_id, evse_uid, valid_from_utc)`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `evse_uid` | `VARCHAR` | no | Normalised EVSE `uid` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `interval_kind` | `VARCHAR` | no | `'observed'`, `'archive_gap'`, or `'evse_absent'` |
| `status` | `VARCHAR` | yes | Normalised OCPI status when `'observed'`, else `NULL` |
| `uptime_bucket` | `VARCHAR` | no | `'up'`, `'down'`, `'ocpi_unknown'`, `'not_live'`, `'invalid'`, `'unobserved'` |
| `valid_from_utc` | `TIMESTAMPTZ` | no | Inclusive interval start in `[dt 00:00Z, dt+1 00:00Z)` |
| `valid_to_utc` | `TIMESTAMPTZ` | no | Exclusive interval end in `(dt 00:00Z, dt+1 00:00Z]` |
| `duration_sec` | `INTEGER` | no | `valid_to_utc - valid_from_utc` in seconds (`> 0`) |
| `slot_count` | `INTEGER` | no | Observed dynamic slots merged into this interval (`0` for gaps) |
| `last_observed_slot_utc` | `TIMESTAMPTZ` | yes | Latest dynamic `slot_utc` merged into this interval (`NULL` for gaps; used for next-day carry-over) |
| `prev_status` | `VARCHAR` | yes | Preceding observed status on direct transition, else `NULL` |
| `is_transition_in` | `BOOLEAN` | no | `true` iff interval started with an observed status change |
| `carried_in_from_prev_day` | `BOOLEAN` | no | `true` iff interval seamlessly continued from `dt - 1` |

#### `cw.silver.dim_charge_points`
Grain: `(dt, location_id, evse_uid)`.

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date |
| `location_id` | `VARCHAR` | no | Normalised location `id` |
| `evse_uid` | `VARCHAR` | no | Normalised EVSE `uid` |
| `evse_id` | `VARCHAR` | yes | OCPI human-readable `evse_id` |
| `country_code` | `VARCHAR` | yes | Location `country_code` |
| `party_id` | `VARCHAR` | yes | Operator (`party_id`) |
| `city_raw` | `VARCHAR` | yes | Raw `city` from static file |
| `city_latin` | `VARCHAR` | yes | Normalised Latin city name |
| `elstat_region_code` | `VARCHAR` | no | NUTS-2 code (`EL30`..`EL65`) or `'UNKNOWN'` |
| `elstat_region_name` | `VARCHAR` | no | English ELSTAT region name or `'UNKNOWN'` |
| `latitude` | `DOUBLE` | yes | Validated latitude |
| `longitude` | `DOUBLE` | yes | Validated longitude |
| `parking_type` | `VARCHAR` | yes | Static `parking_type` |
| `power_class` | `VARCHAR` | no | `'AC'`, `'DC'`, `'MIXED'`, or `'UNKNOWN'` |
| `max_power_kw` | `DOUBLE` | yes | Derived max connector power in kW |
| `power_band` | `VARCHAR` | no | `'<=7.4kW'`, `'7.4-22kW'`, `'22-50kW'`, `'50-150kW'`, `'>150kW'`, or `'UNKNOWN'` |
| `connector_count` | `INTEGER` | no | Static connector count |
| `has_renewable_energy_mix` | `BOOLEAN` | yes | Parsed from `energy_mix_json.is_green_energy` when present |
| `in_dynamic_on_dt` | `BOOLEAN` | no | `true` if charge point appeared in dynamic feed on `dt` |
| `stale_slot_share` | `DOUBLE` | yes | Share of day's dynamic slots where `slot_utc - evse_last_updated_utc > 24h` |
| `has_tariff_on_dt` | `BOOLEAN` | yes | `true` if any dynamic slot on `dt` carried `_openapiTariffs` |

#### `cw.silver.silver_runs`
Grain: `dt` (one row per built UTC date).

| Column | Type | Nullable | Notes |
|---|---|---|---|
| `dt` | `DATE` | no | UTC date |
| `status` | `VARCHAR` | no | `'built'` or `'skipped_empty'` |
| `archive_slot_count` | `INTEGER` | no | Dynamic slots in `bronze.ingest_manifest` for `dt` |
| `published_charge_points` | `BIGINT` | no | Rows written to `silver.dim_charge_points` |
| `active_charge_points` | `BIGINT` | no | Distinct charge points written to `silver.evse_status_intervals` |
| `interval_rows` | `BIGINT` | no | Total rows written to `silver.evse_status_intervals` |
| `transition_count` | `BIGINT` | no | Rows with `is_transition_in = true` |
| `archive_gap_intervals` | `BIGINT` | no | Rows with `interval_kind = 'archive_gap'` |
| `evse_absent_intervals` | `BIGINT` | no | Rows with `interval_kind = 'evse_absent'` |
| `bronze_matched_rows` | `BIGINT` | no | Input dynamic Bronze rows matched to published static |
| `compression_ratio` | `DOUBLE` | yes | `bronze_matched_rows / interval_rows` when `interval_rows > 0` |
| `built_at_utc` | `TIMESTAMPTZ` | no | UTC timestamp of Silver build |

### 6.7 CLI interface (`chargewatch-lake`)

- `chargewatch-lake init`: creates `bronze`, `quarantine`, and `silver` schemas and tables idempotently.
- `chargewatch-lake silver --day YYYY-MM-DD|yesterday|today`:
  - Checks M3 validation gate, builds Silver for `day`, prints one structured JSON line `{"event": "silver_build", ...}`.
  - Exits `0` for `"built"` or `"skipped_empty"`.
  - Exits non-zero on missing M3 prerequisite (`SilverPrerequisiteError`) without writing partial Silver rows.

## 7. Increment B: Gold tables and views (`chargewatch-lake gold` -> Neon Postgres `gold.*`)

### 7.1 Build and storage

Full interval history stays in DuckLake (`cw.silver.evse_status_intervals` on GCS Parquet). Neon holds three tables and the views over them, in the `gold` schema of a database of its own (decision #31).

`chargewatch-lake gold` writes every day whose row in `gold.days` differs from `cw.silver.silver_runs`. `--day YYYY-MM-DD|yesterday|today` writes one day in any case. For each day it:
1. Reads `cw.silver.silver_runs` for the day. No row raises `GoldPrerequisiteError` and writes nothing. `skipped_empty` leaves the day with only its row in `gold.days`.
2. Aggregates the day's Silver rows per `(dt, location_id, evse_uid)` into a local DuckDB temp table.
3. Runs the checks of 7.3 on that temp table. A day that fails a check never reaches Neon.
4. Replaces the day in `gold.daily_evse_uptime` and `gold.days` (`DELETE WHERE dt = ?`, then `INSERT`), in one Postgres transaction. The latest built day also replaces all of `gold.dim_charge_points`.
5. Prints one JSON line, `{"event": "gold_build", ...}`.

The connection has the checks of the catalog connection (direct host, `sslmode=require`, redacted errors) and goes through DuckDB's `postgres` extension, which the lake already loads. No new dependency is needed. With a local catalog, Gold is written to a local DuckDB file.

Tables and views are created by one idempotent file, `gold_schema.sql`, which every `gold` command runs in one transaction. It recreates the views, because Postgres cannot rename or remove a column of an existing one. A changed table column needs its own `ALTER TABLE`. The views use only syntax that Postgres and DuckDB share, so the offline tests run the same file.

**Storage.** `daily_evse_uptime` gains about 10,200 rows a day: 3.3 MB with its index, or 1.2 GB a year (measured in dev on 2026-12-23). The Neon free plan allows 1 GB per project (checked 2026-12-23), so a project for Gold alone holds about 300 days, counting any loaded from the archive. The views keep no history of their own: before any day is deleted from `daily_evse_uptime`, the operator, region and city views must become stored tables. Silver can rebuild every deleted day.

### 7.2 Gold tables and views (`gold.*`)

Every daily table and view carries `is_final`, taken from `cw.silver.silver_runs`. It is the same for all rows of a day.

`uptime_share` measures what operators report, not what a driver finds: an old `AVAILABLE` status counts as up. Public texts call it **reported uptime** and show coverage and the stale share beside it.

#### `gold.days` (table, replaced by `dt`)
Grain: `dt`. One row for each day that Gold holds: `status`, `is_final`, `charge_points`, `archive_slot_count`, `silver_built_at_utc`, `silver_rules`. A day without a row was never written. A day with `status = 'skipped_empty'` has no raw files.

#### `gold.dim_charge_points` (table, latest published snapshot)
Grain: `(location_id, evse_uid)`.
Columns: `as_of_dt`, `location_id`, `evse_uid`, `evse_id`, `party_id`, `city_raw`, `city_latin`, `elstat_region_code`, `elstat_region_name`, `latitude`, `longitude`, `parking_type`, `power_class`, `max_power_kw`, `power_band`, `connector_count`, `has_renewable_energy_mix`, `in_dynamic_on_dt`, `has_tariff_on_dt`.

#### `gold.daily_evse_uptime` (table, replaced by `dt`)
Grain: `(dt, location_id, evse_uid)`.
Columns:
- Keys and dimensions: `dt`, `location_id`, `evse_uid`, `party_id`, `power_class`, `power_band`, `city_latin`, `elstat_region_code`, `elstat_region_name`
- Duration accounting (all `INTEGER`, summing to `86,400`):
  - `up_sec`, `down_sec` (plus breakdown `outoforder_sec`, `inoperative_sec`, `blocked_sec`), `ocpi_unknown_sec`, `not_live_sec`, `invalid_sec`, `unobserved_sec` (plus `archive_gap_sec`, `evse_absent_sec`), `known_live_sec` (`up_sec + down_sec`), `total_window_sec` (`86400`)
- Shares from 0 to 1, and activity (`DOUBLE` / `INTEGER`):
  - `uptime_share` (`up_sec / known_live_sec`, `NULL` when `known_live_sec = 0`)
  - `coverage_share` (`known_live_sec / 86400.0`)
  - `ocpi_unknown_share` (`ocpi_unknown_sec / 86400.0`)
  - `unobserved_share` (`unobserved_sec / 86400.0`)
  - `transition_count` (count of `is_transition_in = true`)
  - `stale_slot_share`, `has_tariff`, `is_final`

#### `gold.daily_operator_uptime` (view)
Grain: `(dt, party_id, power_class)`.
Aggregates `gold.daily_evse_uptime` by `(dt, party_id, power_class)` using **duration-weighted sums** (never unweighted averages of per-EVSE percentages):
- `charge_point_count`, `active_with_known_live_count`
- `up_sec`, `down_sec` (plus `outoforder_sec`, `inoperative_sec`, `blocked_sec`), `known_live_sec`, `ocpi_unknown_sec`, `not_live_sec`, `invalid_sec`, `unobserved_sec`, `total_window_sec`
- `uptime_share = SUM(up_sec) / NULLIF(SUM(known_live_sec), 0)`
- `coverage_share = SUM(known_live_sec) / NULLIF(SUM(total_window_sec), 0)`
- `ocpi_unknown_share = SUM(ocpi_unknown_sec) / NULLIF(SUM(total_window_sec), 0)`
- `unobserved_share = SUM(unobserved_sec) / NULLIF(SUM(total_window_sec), 0)`
- `transition_count`, `transitions_per_evse`
- `avg_stale_slot_share`, `tariffed_charge_point_share`

Operators are compared for AC and DC separately. One figure across the AC/DC mix was built and removed before release (decision #30): it needs a coverage floor, and is defined with the metrics of M4.

#### `gold.daily_region_uptime` (view)
Grain: `(dt, elstat_region_code, elstat_region_name, power_class)`.
The same measures as `gold.daily_operator_uptime`.

#### `gold.daily_city_uptime` (view)
Grain: `(dt, city_latin, elstat_region_code, power_class)`.
The same measures, grouped over `city_latin` (so `Athens`, `Αθήνα`, and `Athina` aggregate as one city).

### 7.3 Checks and `agent_ro` boundary

Checks on the staged day, before the write. Any failure stops the build with a non-zero exit:
- Every row satisfies `up_sec + down_sec + ocpi_unknown_sec + not_live_sec + invalid_sec + unobserved_sec = 86400`.
- `uptime_share`, `coverage_share`, `ocpi_unknown_share` and `unobserved_share` lie in `[0.0, 1.0]`, and `uptime_share` is `NULL` only when `known_live_sec = 0`.
- The grain keys of both tables are unique.
- The charge points are exactly those of `cw.silver.dim_charge_points` for the day, which already excludes unpublished locations, and as many as `published_charge_points` in `silver_runs`.

Postgres role isolation (`agent_ro.sql`, idempotent, run once by the owner; the password is never in the file):
- Role `agent_ro` has `CONNECT` on the database, `USAGE` on schema `gold`, and `SELECT` on all tables and views in `gold` (including `ALTER DEFAULT PRIVILEGES`).
- Explicitly revokes access to `public`, which holds the DuckLake catalog when both share a database, and every earlier right on `gold`.
- No `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, `CREATE`, or `TEMP` privileges in this database.
- The script stops if `agent_ro` belongs to another role or can still use `public`.

## 8. Test and verification matrix

### Increment A offline tests (`packages/lake/tests/`)
All tests run offline against local DuckLake (zero network, zero GCP, zero Neon):
1. **SCD-2 transitions and coalescing (`test_silver_transitions.py`):**
   - Full 144-slot steady day -> 1 interval (`86,400s`, `is_transition_in = False`).
   - Multiple flips (`AVAILABLE -> CHARGING -> AVAILABLE -> OUTOFORDER`) -> exact timestamps, `prev_status`, `is_transition_in`, `SUM(duration_sec) == 86400`.
   - 1 missed slot (`delta = 20 min == GAP_THRESHOLD_SEC`) -> continuous observed interval, no gap.
   - 2+ missed slots (`delta = 30 min > GAP_THRESHOLD_SEC`) -> observed closes at `t_i + 600s`, explicit `archive_gap` when logger missed slots vs `evse_absent` when archive has slots for other EVSEs.
   - Operator OCPI `UNKNOWN` vs observation gap -> `UNKNOWN` stays `interval_kind = 'observed'`, `uptime_bucket = 'ocpi_unknown'`, never merged with `unobserved`.
   - Midnight carry-over (`dt - 1` ends at `23:50Z` with `AVAILABLE`, `dt` starts at `00:00Z` or `00:10Z`) -> `carried_in_from_prev_day = True` when same status, `is_transition_in = True` when flipped at `00:00Z`.
   - Duplicate `evse_uid` across two distinct `location_id`s with conflicting statuses -> tracked independently at grain `(location_id, evse_uid)`.
   - Stale `evse_last_updated_utc` changing without status change does NOT emit a transition; status changing with frozen `evse_last_updated_utc` DOES emit a transition (bulk-stamp proof).
2. **Geo and power enrichment (`test_silver_geo_power.py`):**
   - `Athens`, `Αθήνα`, `ΑΘΗΝΑ`, `Athina` -> `"Athens"`; `Thessaloniki`, `ΘΕΣΣΑΛΟΝΙΚΗ` -> `"Thessaloniki"`.
   - Known real Greek coordinates in Athens, Thessaloniki, Heraklion, Patras, Rhodes, Corfu, Ioannina, Alexandroupoli -> exact ELSTAT NUTS-2 codes (`EL30`, `EL52`, `EL43`, `EL63`, `EL42`, `EL62`, `EL54`, `EL51`).
   - Power class (`AC`, `DC`, `MIXED`, `UNKNOWN`) and power bands (`<=7.4kW` through `>150kW`).
3. **End-to-end DuckLake and M3 gate (`test_silver_ducklake.py`):**
   - Fails closed with `SilverPrerequisiteError` if M3 `validate_day` has not run for `dt`.
   - Trimmed real fixture (`dashboard/tests/fixtures/`) end-to-end: unpublished locations excluded, `dynamic_only` orphan excluded, shared `evse_uid` across two locations preserved, re-running `build_silver_day` twice yields identical counts and zero duplicate rows.

### Increment B offline tests (`packages/lake/tests/`)
All tests run offline against a local DuckLake and a local DuckDB file for Gold:
- Views: `daily_operator_uptime`, `daily_region_uptime` and `daily_city_uptime` weigh by time, give the same measures, and keep AC and DC apart.
- Checks: each rule of 7.3 has a staged day that breaks it, and nothing is written.
- Build: no Silver run raises `GoldPrerequisiteError`; a second run gives identical rows; a day whose Silver run changed is written again; an older day does not replace a newer `dim_charge_points`; `is_final` follows Silver.
- The trimmed real fixture runs from raw to the views.

Live dev proof on Neon, because DuckDB has no roles: the views give the same figures as the offline run on the same day, and `agent_ro` can `SELECT` from `gold.*` and is denied writes and DuckLake metadata access.
