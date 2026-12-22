# ChargeWatch GR

[![CI](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/ci.yml)
[![verify](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml/badge.svg?branch=main)](https://github.com/christiaslab/chargewatch-gr/actions/workflows/verify.yml)
[![Licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue.svg)](LICENSE)

**Can you trust the status of a public EV charger in Greece?**

The national registry (Μ.Υ.Φ.Α.Η.) publishes the live status of about 10,200 public charge
points every 10 minutes. Each file replaces the last, so the feed cannot say how reliable an
operator has been, or whether a reported status is still true. ChargeWatch GR keeps every
snapshot and measures what a single one cannot show.

**Live dashboard: [chargewatch-gr.streamlit.app](https://chargewatch-gr.streamlit.app)**,
with stale status and a data-quality scorecard per operator, computed from the current feed.

## What the data shows

Measured on the snapshot of 2026-09-19 (9,940 charge points, 35 operators). Method and full
tables: [`docs/data-notes.md`](docs/data-notes.md).

| Finding | Why it matters |
|---|---|
| About **36%** of charge points report a status more than a day old | "Available now" is often not a current fact |
| One operator gives **226 of its 235** charge points the same timestamp | `last_updated` cannot detect changes; comparing snapshots can |
| **256** charger ids appear at two locations, and **69** of them disagree on status | A charger is identified by location and id together |
| Tariff coverage is about **96-100%** for eight operators and about **0%** for six, including the largest | A national price comparison covers only part of the market |
| DC share runs from **0% to 70%** of connectors by operator | Uptime comparisons must account for the AC/DC mix |

These are data-quality findings. No uptime figures are published yet: they depend on the
Gold layer below.

## Architecture

```mermaid
flowchart LR
    feed["National feed<br/>every 10 min + daily"]
    dash["Live dashboard<br/>Streamlit"]
    logger["Logger<br/>Cloud Run"]
    raw[("Raw archive<br/>Cloud Storage, immutable")]
    bronze["Bronze<br/>typed Parquet"]
    contracts["Contracts<br/>checks + quarantine"]
    silver["Silver<br/>status intervals"]
    gold["Gold<br/>uptime marts"]

    feed --> dash
    feed --> logger --> raw --> bronze --> contracts --> silver --> gold

    classDef dev stroke:#b45309,stroke-width:2px;
    classDef planned stroke-dasharray: 5 5,color:#666;
    class bronze,contracts,silver dev;
    class gold planned;
```

Plain boxes run in production, amber boxes are verified in dev, the dashed box is planned.

| Layer | What it does | Status |
|---|---|---|
| Logger | Stores each file unchanged, with an alert after 30 minutes without a write | **Production** since 2026-09-22 |
| Dashboard | Reads the live feed directly, independent of the archive | **Live** |
| Bronze | Loads one day of raw files into typed Parquet in DuckLake | Verified in dev |
| Contracts | Validates the day and quarantines records that do not match | Verified in dev |
| Silver | Turns snapshots into status intervals, with city, region and AC/DC class per charge point | Verified in dev, on one day of data |
| Gold | Uptime by operator, region and city, in Postgres | Planned |

The dev layers run on demand in a separate Google Cloud project; no schedule is active yet. On
2026-12-17, Silver reduced 1,464,397 status readings to 21,774 intervals. Measured runs are in
[`CHANGELOG.md`](CHANGELOG.md), and the reason for each choice, with what would reverse it, is
in [`docs/decisions.md`](docs/decisions.md).

Two rules shape the design:

- **The archive comes first.** A missed snapshot is lost for good, so the logger only fetches
  and stores. It has no database, parsing or validation that could stop a write.
- **Raw files are never changed.** Writes are create-only, and every later layer can be rebuilt
  from them.

## Repository layout

| Path | Contents |
|---|---|
| `src/chargewatch/` | Production logger |
| `packages/lake/` | Bronze, contracts and Silver, with the `chargewatch-lake` CLI |
| `packages/raw-layout/` | Raw object naming, shared by the logger and the lake |
| `dashboard/` | Streamlit app, a separate project with its own dependencies |
| `infra/dev/` | OpenTofu configuration for the dev project |
| `docs/` | Data notes, decisions and specifications |
| `scripts/`, `tools/` | Deployment, health checks, secret scanning and repository checks |
| `policies/`, `contracts/`, `adapters/`, `tasks/` | Contribution workflow and its checks |

## Running locally

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). The tests need no cloud access.

```sh
uv sync --frozen --all-packages
uv run --frozen --no-sync pytest
uv run --frozen --no-sync chargewatch-lake --help
```

Dashboard:

```sh
uv run --frozen --project dashboard streamlit run dashboard/app.py
uv run --frozen --project dashboard pytest dashboard/tests
```

CI also checks that the logger stays isolated from the lake, that the dev infrastructure keeps
least-privilege access, and that no secret is committed. See
[`CONTRIBUTING.md`](CONTRIBUTING.md) for the contributor workflow, [`GLOSSARY.md`](GLOSSARY.md)
for terms and [`SECURITY.md`](SECURITY.md) to report a vulnerability.

## Data source and licence

Source: Ministry of Infrastructure and Transport, Μ.Υ.Φ.Α.Η. registry,
[public open data](https://electrokinisi.yme.gov.gr/public/HelpMyfah/PublicData/). The
publisher states no licence or rate limit, so this repository holds **no feed archive**, only a
small trimmed test fixture
([`dashboard/tests/fixtures/SOURCE.md`](dashboard/tests/fixtures/SOURCE.md)).

Code is licensed under the Apache License 2.0; see [`LICENSE`](LICENSE) and
[`adapters/KIT_NOTICE.md`](adapters/KIT_NOTICE.md).
