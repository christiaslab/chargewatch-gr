# Backlog

Status: updated 2026-12-18 (decision 24 governs the columns and record-link rule).

`docs/roadmap.md` keeps the milestone order, checklists and definitions of done. This file does not restate them, and its row order is not a priority. A row links its active brief under `tasks/` when one exists, or the canonical record it comes from.

## Legend

| Column | Value | Meaning |
|---|---|---|
| Lane | Product | A roadmap milestone or the scorecard. |
| Lane | Infra | A cloud environment or its provisioning. |
| Lane | Guard | A guard, a CI check or the verification. |
| Lane | Docs | A change to records or documents. |
| Lane | Owner | Waits on an owner ruling or an owner action. |
| Priority | P1 | Keeps the logger running, or is on the work order of decision 17. |
| Priority | P2 | A medium finding of the readiness scan, or an open item of decisions 17 to 24. |
| Priority | P3 | Everything else. |
| Status | Running | Live in production or dev. |
| Status | Verified in dev | Implemented and proved against the dev environment. |
| Status | Active | In progress on a branch. |
| Status | Planned | In the roadmap or the work order, not started. |
| Status | Open | Not yet planned. |

## Items

| Item | Lane | Priority | Status | Record |
|---|---|---|---|---|
| M1: ingestion and alerting (closed, running unattended) | Product | P1 | Running | [roadmap, M1](roadmap.md#m1-definition-of-done) |
| Operator data-quality scorecard (live on Streamlit Community Cloud) | Product | P1 | Running | [dashboard/README.md](../dashboard/README.md) |
| Separate dev cloud project (OpenTofu + Neon dev) | Infra | P1 | Running | [infra/dev/main.tf](../infra/dev/main.tf) |
| M2: Bronze / DuckLake batch loader (local CLI) | Product | P1 | Verified in dev | [specs/m2-bronze-lake.md](specs/m2-bronze-lake.md) |
| M2 follow-up: Bronze Cloud Run Job (`Dockerfile.lake` + OpenTofu schedule + split `raw/layout`) | Product | P1 | Verified in dev | [specs/m2-bronze-lake.md](specs/m2-bronze-lake.md#cloud-run-job-packaging-follow-up-2026-12-18) |
| M3: contracts (Pydantic schemas + location-level publish parity) | Product | P2 | Planned | [roadmap, Order](roadmap.md#order) |
| Transitions and gold marts | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Manual report | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M4: semantic layer | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M5: NL to SQL agent and evals | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M6: MCP server | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Report agent | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M7: agent tracing and cost | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Launch | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| G5: add `verify` and `security` to GitHub ruleset `24646256` (`test` confirmed required 2026-12-16) | Owner | P3 | Open | [scan, Guards](audits/readiness-scan-2026-12.md#2-guards-and-verification) |
| R4: kit copies link to origin-only files (noted in `AGENTS.md`; queued for upstream kit fix) | Docs | P2 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| Whether an unattended run may act on the dev cloud project (owner-initiated for now) | Owner | P2 | Open | [decision 23](decisions.md#23-infra-boundary) |
