# ChargeWatch GR

[![CI](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml)
[![verify](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue.svg)](LICENSE)

An archive of Greece's national EV-charging feed, and the analytics built on top of it.

Greece's national registry of public charge points (Μ.Υ.Φ.Α.Η.) publishes the live status
of ~10,270 charge points (~9,940 at the 2026-09-19 baseline across ~4,250 locations) every
10 minutes as open OCPI data. Because the feed publishes a **snapshot, not a history**,
each file replaces the last. ChargeWatch GR captures every snapshot as an immutable raw
archive, loads daily structured Bronze Parquet into DuckLake, and turns the feed into
answers a single snapshot cannot give: operator reliability, reporting freshness, and
charging tariffs.

A single snapshot already shows why raw status is not enough: **over a third of the
national network reports a status more than a day old**, and some operators stamp every
record with the same timestamp. Measured findings are in
[`docs/data-notes.md`](docs/data-notes.md).

**Live view:** [chargewatch-gr.streamlit.app](https://chargewatch-gr.streamlit.app) hosts
two live pages computed from the current snapshot: the stale-status view and the operator
data-quality scorecard (source in [`dashboard/`](dashboard/)).

## What runs today

**M1 (Production logger) runs unattended on Google Cloud** (`europe-west1`) since
2026-09-22:

- **Cloud Scheduler** calls a **Cloud Run service** every 10 minutes for the dynamic feed
  and once daily for the static file, storing each `.json.zip` unchanged in **Cloud
  Storage**: `raw/<feed>/dt=YYYY-MM-DD/YYYYMMDDTHHMMZ.json.zip`.
- Writes are **create-if-absent** keyed by the 10-minute UTC slot, with
  `roles/storage.objectCreator` only on the bucket, so retries cannot overwrite or duplicate
  a snapshot.
- A **Cloud Monitoring absence alert** emails if no successful write reaches the raw bucket
  for 30 minutes (proven end-to-end during the 2026-11-23 upstream outage).
- **GCS is the only dependency in the write path.** No database, no parsing, no validation
  before the write: upstream schema drift breaks downstream layers, never the archive.

**M2 (Bronze / DuckLake) is implemented and verified in dev** (`packages/lake/`,
`packages/raw-layout/`, `Dockerfile.lake`, `infra/dev/`):

- The local `chargewatch-lake` CLI batch loader processed two complete archived UTC days
  (`2026-12-14` and `2026-12-15`) in the isolated dev GCP project and dev Neon Postgres
  catalog, writing **2,957,880 dynamic rows** and **20,532 static rows** into **8
  Hive-partitioned Parquet files (43.25 MiB total)** with exact `bronze.ingest_manifest`
  parity and idempotent skip on repeat runs.
- The containerised Cloud Run Job (`chargewatch-bronze-loader`, `Dockerfile.lake`, OpenTofu
  job and paused daily scheduler in `infra/dev/`) passed live dev proof on `2026-12-17`
  (`1,485,190` dynamic rows, `10,279` static rows, `4` Parquet files = `22.14 MiB`, repeat
  run `skipped_up_to_date`, `0` warnings).

**M3 (Contracts and quarantine) is implemented and verified in dev** (`packages/lake/`,
`docs/specs/m3-contracts.md`):

- `bronze.static_locations` preserves location-level `publish` flags (any-false-wins with
  `publish_conflict` tracking) for exact parity with `dashboard/snapshot.py`, and
  `chargewatch-lake validate` enforces two-tier Pydantic v2 contracts (fail-closed structural
  drift vs quarantined data defects and outer-join orphans in `cw.quarantine.*`).
- Verified in dev on `2026-12-17` (`4,398` static locations, `39` unpublished locations,
  `10,176` matched published charge points, `80` `dynamic_only` orphans quarantined, `0`
  `static_only`, `0` contract violations, identical counts on repeat run).

## Architecture

Solid dark boxes run in production; solid amber boxes are implemented and verified in dev;
dashed boxes are planned.

```mermaid
flowchart TD
    feed["Μ.Υ.Φ.Α.Η. open-data feed<br/>OCPI, .json.zip"]
    dash["Live dashboard (Streamlit)<br/>stale status · operator scorecard"]
    sched["Cloud Scheduler<br/>every 10 min + daily"]
    run["Cloud Run service<br/>fetch -> store, nothing else"]
    gcs[("Cloud Storage<br/>raw/, immutable")]
    mon["Cloud Monitoring<br/>dead-man alert on missing writes"]

    feed -->|HTTPS| dash
    sched -->|OIDC| run
    feed -->|HTTPS| run
    run -->|create-if-absent| gcs
    gcs -.->|write metrics| mon

    lake["Bronze / DuckLake (dev Cloud Run Job)<br/>Parquet on GCS · Neon catalog"]
    contracts["Contracts (M3)<br/>Pydantic, orphans -> quarantine"]
    diff["Polars diff + SQLMesh<br/>status transitions (SCD-2)"]
    gold[("Neon Postgres<br/>gold schema")]
    semantic["Semantic layer (M4)<br/>metric definitions, agent_ro"]
    agents["NL->SQL agent · MCP server"]

    gcs --> lake --> contracts --> diff --> gold --> semantic --> agents

    classDef dev stroke:#b45309,stroke-width:2px;
    classDef planned stroke-dasharray: 5 5,color:#666;
    class lake,contracts dev;
    class diff,gold,semantic,agents planned;
```

| Layer | Choice | Status |
|---|---|---|
| Ingestion | Cloud Run service + Cloud Scheduler | **Running (prod)** |
| Raw storage | Cloud Storage, immutable `.json.zip` | **Running (prod)** |
| Ingestion monitoring | Cloud Monitoring absence alert | **Running (prod)** |
| Live dashboard | Streamlit Community Cloud: stale status + operator scorecard | **Running (prod)** |
| Dev infrastructure | Dedicated dev GCP project (OpenTofu) + dev Neon project | **Running (dev)** |
| Bronze lake | DuckLake (Neon Postgres catalog + GCS Parquet), `chargewatch-lake` | **Verified in dev** (Cloud Run Job + CLI) |
| Contracts | Pydantic v2 contracts + DuckLake `quarantine` schema (`chargewatch-lake validate`) | **Verified in dev** |
| Transform & serving | Polars (SCD-2 transitions) + SQLMesh -> Neon gold schema | Planned |
| Semantic layer & agents | In-repo metric definitions, NL->SQL agent, MCP server | Planned (M4-M6) |

Every architectural choice and its reversal trigger live in
[`docs/decisions.md`](docs/decisions.md); shipped milestones live in
[`CHANGELOG.md`](CHANGELOG.md).

## Repository layout

| Path | Contents |
|---|---|
| `src/chargewatch/logger/` | Production FastAPI logger service: slot naming, fetch, create-if-absent GCS store |
| `packages/raw-layout/` | Stdlib-only canonical raw object layout (`chargewatch_raw`) shared by logger and lake |
| `packages/lake/` | `chargewatch-lake` M2 Bronze / DuckLake loader, M3 contracts/quarantine, CLI, and offline tests |
| `dashboard/` | Standalone Streamlit app ([live](https://chargewatch-gr.streamlit.app)) and tests |
| `infra/dev/` | OpenTofu configuration for the isolated dev GCP project |
| `scripts/` & `tools/` | Prod setup/deploy/monitoring scripts, logger health analyzer, secret scanner |
| `tests/` | Logger, layout, IaC guard, security scanner, and project guardrail tests |
| `docs/` | Architecture decisions, data notes, and technical specifications |

## Running locally

Python 3.12+ and [uv](https://docs.astral.sh/uv/). No cloud access is needed to run the
full offline test suite (all lake tests run against a local DuckLake catalog and the
trimmed real fixture).

```sh
uv sync --frozen --all-packages
uv run --frozen --no-sync pytest
uv run --frozen --no-sync ruff check
uv run --frozen --no-sync ruff format --check
```

Dashboard tests:

```sh
uv sync --frozen --project dashboard
uv run --frozen --no-sync --project dashboard pytest dashboard/tests
```

Bronze CLI (local or dev GCS + Neon Secret Manager):

```sh
uv run --frozen --all-packages chargewatch-lake --help
```

## Engineering discipline

Key invariants are enforced mechanically in CI (`ci.yml`, `dashboard.yml`, `security.yml`,
`verify.yml`): `tests/test_write_path_guard.py` keeps the logger package and `Dockerfile`
strictly isolated from lake/warehouse dependencies; `tests/test_infra_guard.py` verifies
bucket hardening and least-privilege IAM over `infra/dev/`; `tools/pr_secret_scan.py`
scans PR diffs and weekly full-repo snapshots for secrets and credential-bearing DB URIs;
and `scripts/verify_kit.py` verifies repository policies and commit hygiene.

Rules and contributor workflow live in [`AGENTS.md`](AGENTS.md) (imported by
[`CLAUDE.md`](CLAUDE.md)), [`CONTRIBUTING.md`](CONTRIBUTING.md),
[`GLOSSARY.md`](GLOSSARY.md), [`CHANGELOG.md`](CHANGELOG.md), and
[`SECURITY.md`](SECURITY.md).

## Data source and licence

Source: Ministry of Infrastructure and Transport, Μ.Υ.Φ.Α.Η. registry,
[public open data](https://electrokinisi.yme.gov.gr/public/HelpMyfah/PublicData/) (dynamic
and static files). The publisher states no licence or rate limit, so this repository holds
**no feed archive** beyond a small trimmed test fixture
([`dashboard/tests/fixtures/SOURCE.md`](dashboard/tests/fixtures/SOURCE.md)).

Code and kit files are licensed under the Apache License 2.0; see [`LICENSE`](LICENSE) and
[`adapters/KIT_NOTICE.md`](adapters/KIT_NOTICE.md).
