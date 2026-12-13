# ChargeWatch GR

[![CI](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml)
[![verify](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue.svg)](LICENSE)

An archive of Greece's national EV-charging feed, and the analytics to be built on it.

Greece's national registry of public charge points (Μ.Υ.Φ.Α.Η.) publishes the live status
of ~9,900 charge points at ~4,250 locations every 10 minutes, as open OCPI data. It
publishes a **snapshot, not a history**: each file replaces the last, and nobody archives
them. ChargeWatch GR captures every snapshot so the history exists, then turns it into
answers the live feed cannot give: how reliable each operator's network is, how much of it
is actually reporting, and what charging costs.

A single snapshot already shows why the raw feed is not enough: **over a third of the
national network reports a status more than a day old**, and some operators stamp every
record with the same timestamp. Measured findings are in
[`docs/data-notes.md`](docs/data-notes.md).

**Live view:** [chargewatch-gr.streamlit.app](https://chargewatch-gr.streamlit.app) hosts two pages
computed from the current snapshot: the stale-status view and the operator data-quality scorecard
(source in [`dashboard/`](dashboard/)).

## What runs today

**Milestone 1, the logger, is in production on Google Cloud** (`europe-west1`):

- **Cloud Scheduler** calls a **Cloud Run service** every 10 minutes for the dynamic
  (status) feed, and once a day for the static (inventory) feed.
- The service fetches the file and writes the bytes, unchanged (`.json.zip` as served), to
  **Cloud Storage** as an immutable raw object:
  `raw/<feed>/dt=YYYY-MM-DD/YYYYMMDDTHHMMZ.json.zip`.
- Writes are **create-if-absent**: the object name comes from the schedule slot, so a
  Scheduler retry cannot overwrite or duplicate a snapshot. The runtime service account
  can create objects and do nothing else.
- A **Cloud Monitoring dead-man policy** emails an alert when no successful write reaches
  the raw bucket for 30 minutes. A logger fails silently, so the alert fires on the
  *absence* of writes, not on errors.
- **GCS is the only dependency in the write path.** No database, no parsing, no
  validation before the write: a change in the feed's schema can break later processing
  but can never stop the archive. A test enforces this (see below).

Everything downstream reads from the raw archive and can be recomputed from it, so the
later milestones can pause without losing data. Only the logger must never stop.

## Architecture

Solid boxes are built and running; dashed boxes are planned.

```mermaid
flowchart TD
    feed["Μ.Υ.Φ.Α.Η. open-data feed<br/>OCPI, .json.zip"]
    sched["Cloud Scheduler<br/>every 10 min + daily"]
    run["Cloud Run service<br/>fetch → store, nothing else"]
    gcs[("Cloud Storage<br/>raw/, immutable")]
    mon["Cloud Monitoring<br/>dead-man alert on missing writes"]

    sched -->|OIDC| run
    feed -->|HTTPS| run
    run -->|create-if-absent| gcs
    gcs -.->|write metrics| mon

    lake["DuckLake on GCS<br/>catalog in Neon Postgres"]
    contracts["Contracts<br/>Pydantic, orphans → quarantine"]
    diff["Polars diff<br/>status transitions, SCD-2"]
    gold[("Neon Postgres<br/>gold schema")]
    semantic["Semantic layer<br/>metric definitions, read-only role"]
    agents["NL→SQL agent · MCP server · dashboard"]

    gcs --> lake --> contracts --> diff --> gold --> semantic --> agents

    classDef planned stroke-dasharray: 5 5,color:#666;
    class lake,contracts,diff,gold,semantic,agents planned;
```

| Layer | Choice | Status |
|---|---|---|
| Ingestion | Cloud Run service + Cloud Scheduler | **Running** |
| Raw storage | Cloud Storage, immutable `.json.zip` | **Running** |
| Ingestion monitoring | Cloud Monitoring absence alert | **Running** |
| Live dashboard | Streamlit Community Cloud: stale status + operator scorecard | **Running** |
| Lake | DuckLake (catalog in Neon Postgres, Parquet in GCS), DuckDB | Planned (M2) |
| Contracts | Pydantic schemas, validated downstream of raw | Planned (M3) |
| Transform | Polars (snapshot diff) + SQLMesh (models) | Planned |
| Serving | Neon Postgres gold schema behind a read-only role | Planned |
| Semantic layer and agents | In-repo metric definitions, NL→SQL agent, MCP server | Planned (M4-M6) |

Every choice and the reason for it are in [`docs/decisions.md`](docs/decisions.md); the
order of work and the M1 definition of done are in [`docs/roadmap.md`](docs/roadmap.md).

## Repository layout

| Path | Contents |
|---|---|
| `src/chargewatch/logger/` | The logger service (FastAPI): slot naming, fetch, store |
| `src/chargewatch/raw/` | Stdlib-only raw GCS object layout module (shared across logger and lake) |
| `packages/lake/` | `uv` workspace member for M2 Bronze and DuckLake processing, isolated from the logger image |
| `infra/dev/` | OpenTofu infrastructure definitions for the separate dev GCP project |
| `tests/` | Logger, raw layout, IaC guard, security tool and guardrail tests; no network or cloud access needed |
| `tools/` | Project checks and read-only utilities: commit-message check, PR secret scanner, logger health analyzer |
| `scripts/setup-gcp.sh` | One-off production GCP setup: bucket, service accounts, alert policy |
| `scripts/deploy.sh` | Builds and deploys the production service and its Scheduler jobs (idempotent) |
| `scripts/monitoring/` | The dead-man alert policy |
| `dashboard/` | Streamlit app with two live pages: stale status and operator data-quality scorecard ([live](https://chargewatch-gr.streamlit.app)) |
| `docs/` | Decisions, roadmap, backlog (`docs/BACKLOG.md`), data findings, the M1 build spec, the operations record |
| `GLOSSARY.md` | Domain terms and definitions |
| `models.yaml` | Pinned model versions for the planned agents |
| `adapters/`, `policies/`, `contracts/`, `tasks/`, `.claude/` | The development guardrail kit and custom project skills (below) |

## Running the tests

Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --frozen --all-packages
uv run --frozen --no-sync pytest tests packages/lake/tests
uv run --frozen --no-sync ruff check
uv run --frozen --no-sync ruff format --check
```

To run the dashboard test suite:

```sh
uv sync --frozen --project dashboard
uv run --frozen --project dashboard pytest dashboard/tests
```

The logger tests stub the feed with `httpx.MockTransport` and the bucket with a fake, and
cover slot flooring and time zones, object naming, metadata, create-if-absent behaviour,
upstream failures (502) and storage failures (500), and that no payload bytes reach the
logs. `tests/test_write_path_guard.py` fails if the logger gains any dependency beyond the
five it needs, imports a lake or warehouse driver, or lets lake code into the logger image.
`tests/test_infra_guard.py` enforces bucket hardening, least-privilege IAM and no-secrets
invariants over `infra/dev/` statically in CI.

## Deployment

Production stays on shell scripts (decisions 12 and 17): `scripts/setup-gcp.sh` creates
the bucket, service accounts and alert policy idempotently, and `scripts/deploy.sh` builds
the container, deploys the service and updates both Scheduler jobs. Neither script holds a
secret; the service authenticates as its own service account. The separate dev GCP project
is defined with OpenTofu under `infra/dev/`.

Each deployed revision, and every known gap or irregular object in the archive, is
recorded in [`docs/operations.md`](docs/operations.md).

## Development guardrails

The repository carries a guardrail kit, installed from its origin repository and pinned by
digest:

- **Editor hooks, permissions and skills** (`.claude/settings.json`, `.claude/skills/`,
  `scripts/hooks/`): a session banner, a pre-tool guard that blocks any edit or shell
  command carrying a secret-like value and any read or search of a secret-bearing file,
  plus custom read-only project skills (`security-audit`, `logger-check`). Permissions deny
  direct pushes, `curl` and `rm -rf`, and bypass mode is disabled; branches are published
  only through `scripts/push_increment.py`, which runs the verification first and never merges.
- **Secrets and commit guards** (`scripts/commit_guard.py`, `scripts/commit_rules.py`,
  `tools/pr_secret_scan.py`): before a commit, the staged snapshot is checked for
  secret-like values, private identifiers, unexpected binaries, local instruction files,
  `.env` files and gitignored paths; committed PR diffs and weekly full-repo scans run the
  same rules in CI.
- **Commit-history check** (`scripts/commit_hygiene.py`, `tools/commit_msg.py`): no
  attribution trailers or generated-by lines anywhere in the history, and conventional
  commit shape enforced across commits.
- **CI**: `ci.yml` runs lint, format check and workspace tests; `dashboard.yml` runs the
  dashboard test suite; `security.yml` runs committed-content secret scans (on PR diffs and
  weekly on all tracked files) plus the security/IaC guard suite; `verify.yml` runs
  `scripts/verify_kit.py`, which checks all of the above and that the kit files still match
  the digests in `adapters/KIT_NOTICE.md`.
- **Bounded tasks**: work is briefed as task contracts (`contracts/task-contract.yaml`,
  `tasks/`) with an explicit write scope and the commands that prove it done.

`CLAUDE.md` holds the project's hard rules and data rules; `AGENTS.md` and `policies/` hold
the kit's working rules.

Contributions follow [`CONTRIBUTING.md`](CONTRIBUTING.md); security reports go through
[`SECURITY.md`](SECURITY.md).

## Data source and licence

Source: Ministry of Infrastructure and Transport, Μ.Υ.Φ.Α.Η. registry,
[public open data](https://electrokinisi.yme.gov.gr/public/HelpMyfah/PublicData/): the
dynamic (status) and static (inventory) files. The publisher states no licence or rate
limit for these files. This repository therefore contains **no feed data** beyond a small
trimmed test fixture ([`dashboard/tests/fixtures/SOURCE.md`](dashboard/tests/fixtures/SOURCE.md)):
the archive is kept in a private bucket, and only code, documentation and measured summary
statistics are published here.

Wholesale electricity prices from the ENTSO-E Transparency Platform are planned as a
second source and are not yet ingested.

The code is licensed under the Apache License 2.0; see [`LICENSE`](LICENSE). The kit files
listed in `adapters/KIT_NOTICE.md` are under the Apache License 2.0, as stated there.
