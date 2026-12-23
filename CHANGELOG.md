# Changelog

Notable milestones in ChargeWatch GR, grouped by the UTC date they reached `main`. There are no
tagged releases yet.

## 2026-12-23

- **Daily run (verified in dev, on five real days):** Added `chargewatch-lake daily`, which brings the last ten complete days up to date in Bronze, Silver and Gold, repairs days that an earlier run missed or failed, and reports every day that is missing, provisional or built by older rules. Gold records its days in `gold.days` and lives in a database of its own (decision #31). In dev a day deleted from Gold came back identical, and a repeated run changed nothing. It is not scheduled yet.
- **Gold tables and views (verified in dev, on five real days):** Added `chargewatch-lake gold`, which checks a built Silver day and writes it to Postgres with its neighbours in one transaction: `gold.daily_evse_uptime`, `gold.dim_charge_points`, and views by operator, region and city with AC and DC apart. Added the read-only role `agent_ro`, without a login. On `2026-12-14` to `2026-12-18` all `50,919` rows agree with Silver, a second run changes nothing, a day takes about `3.3` MB, and `agent_ro` reads Gold but cannot write or read the DuckLake catalog.

## 2026-12-22

- **Silver corrections (verified in dev on 2026-12-23, on five real days):** Added `docs/specs/silver-corrections.md`. Validation checks every raw file and holds only for the Bronze data it saw; a broken snapshot costs its own slot. Intervals follow one continuity rule across midnight, do not depend on build order, split gaps by cause, and cover charge points that are absent all day. The operator comes from the static file. Corrected region borders against 290 places and the postal codes of 4,284 locations, and three-phase power against the OCPI definition. On `2026-12-14` to `2026-12-18` interval figures did not change, `109` charge points changed region and `209` changed power band.

## 2026-12-18

- **Silver SCD-2 transitions (Increment A, verified in dev):** Added `docs/specs/transitions-gold.md`, vectorised Polars day-clipped SCD-2 interval builder (`cw.silver.evse_status_intervals`), cleaned daily charge-point dimensions (`cw.silver.dim_charge_points`) with ELOT 743 Greek-to-Latin city normalisation, offline 13-region ELSTAT NUTS-2 assignment, and AC/DC power classification, M3 validation prerequisite gate, `cw.silver.silver_runs`, `chargewatch-lake silver`, and offline unit/DuckLake tests. Verified on `2026-12-17` (`1,464,397` Bronze matched rows compacted to `21,774` intervals, `67.25x` compression, `10,176` charge points, `11,582` transitions, `0` duration-accounting errors, every charge point assigned an ELSTAT region, idempotent on repeat run).
- **Scheduled audit:** Added a weekly workflow that runs the full check suite on `main` and tracks failures in an issue.
- **M2/M3 consolidation:** Collapsed `validate_day` to single-pass temp staging over Bronze Parquet and extracted shared lake test helpers.
- **M3 Contracts and quarantine (verified in dev):** Added `cw.bronze.static_locations` (any-false-wins publish parity), two-tier Pydantic v2 raw envelope and entity contracts, atomic DuckLake `cw.quarantine.*` tables (`unmatched_charge_points`, `contract_violations`, `validation_runs`), `chargewatch-lake validate`, and real-fixture parity tests against `dashboard/snapshot.py`. Verified on `2026-12-17` (`4,398` static locations, `39` unpublished, `10,176` published charge points, `80` `dynamic_only` orphans quarantined, `0` contract violations, identical counts on repeat run).
- **Public repository hygiene:** Unified repository agent guidance into `AGENTS.md` with `CLAUDE.md` importing `@AGENTS.md`; kept internal planning and operational logs outside the public repository; streamlined `CONTRIBUTING.md` and `SECURITY.md`.
- **M2 Bronze Cloud Run Job (verified in dev):** Extracted canonical raw object layout into the stdlib-only `packages/raw-layout/` package (`chargewatch-raw-layout`), added `Dockerfile.lake` and `Dockerfile.lake.dockerignore`, added `--day yesterday|today` support, and provisioned the dev Artifact Registry, Cloud Run v2 Job (`chargewatch-bronze-loader`), and paused daily Cloud Scheduler trigger in `infra/dev/`. Verified on `2026-12-17` (`1,485,190` dynamic rows, `10,279` static rows, `4` Hive-partitioned Parquet files, idempotent skip on repeat run).

## 2026-12-16

- **M2 Bronze / DuckLake batch loader (verified in dev):** Added `packages/lake/` (`chargewatch-lake`) with pure OCPI `.json.zip` extraction, Neon Postgres + GCS DuckLake catalog wiring (`gcsfs` IAM/ADC with `cache_type="readahead"`), atomic daily Parquet loading (`bronze.dynamic_evse_snapshots`, `bronze.static_evse_snapshots`, `bronze.ingest_manifest`), monotonic day-replacement protection, and offline DuckLake tests. Verified across `2026-12-14` and `2026-12-15` in dev.
- **Security and CI hardening:** Added credential-bearing URI detection to `tools/pr_secret_scan.py`, strict Neon credential redaction, logger write-path isolation guards, and read-only logger health checks (`tools/logger_health.py`).

## 2026-12-13

- **Dev infrastructure:** Provisioned isolated GCP dev project with OpenTofu (`infra/dev/`) and least-privilege IAM guards (`tests/test_infra_guard.py`).
- **Operator data-quality scorecard:** Shipped the second live page on the Streamlit dashboard alongside the stale-status view (`dashboard/`), backed by a trimmed real capture fixture (`dashboard/tests/fixtures/`).

## 2026-09-22

- **M1 Production logger:** Deployed the Cloud Run service + Cloud Scheduler pipeline (`src/chargewatch/logger/`) capturing raw Μ.Υ.Φ.Α.Η. dynamic snapshots every 10 minutes and static files daily into immutable GCS storage with create-if-absent writes and a Cloud Monitoring absence alert.
