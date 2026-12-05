# Backlog

Status: seeded 2026-12-05 from `docs/roadmap.md` in increment 5 of the warm-up arc (brief `tasks/kit-54-upgrade.json`), under decision 24. The owner confirmed the legend and the record-link rule on 2026-12-05 (decision 24).

`docs/roadmap.md` keeps the milestone order, checklists and definitions of done. This file does not restate them, and its row order is not a priority. A row links its brief under `tasks/` when one exists. A row without a brief links the record it comes from.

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
| Status | Running | In production. |
| Status | Active | In progress on a branch. |
| Status | Planned | In the roadmap or the work order, not started. |
| Status | Open | Not yet planned. |

## Items

| Item | Lane | Priority | Status | Record |
|---|---|---|---|---|
| Warm-up arc | Docs | P1 | Active | [tasks/kit-54-upgrade.json](../tasks/kit-54-upgrade.json) |
| Operator data-quality scorecard | Product | P1 | Planned | [roadmap, Order](roadmap.md#order) |
| Separate dev cloud project | Infra | P1 | Planned | [decision 17](decisions.md#17-no-park-and-the-orchestration-experiment) |
| M2: bronze lake | Product | P1 | Planned | [roadmap, Order](roadmap.md#order) |
| M1: ingestion and alerting | Product | P1 | Running | [roadmap, M1](roadmap.md#m1-definition-of-done) |
| M3: contracts | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Transitions and gold marts | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Manual report | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M4: semantic layer | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M5: NL to SQL agent and evals | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M6: MCP server | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Report agent | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| M7: agent tracing and cost | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Launch | Product | P3 | Planned | [roadmap, Order](roadmap.md#order) |
| Exposure findings: with the owner, outside the repository | Owner | P2 | Open | [scan, Exposure](audits/readiness-scan-2026-12.md#1-exposure) |
| G1: no mechanical secret scan of committed content | Guard | P2 | Open | [scan, Guards](audits/readiness-scan-2026-12.md#2-guards-and-verification) |
| G2: commit message hook is inactive | Guard | P3 | Open | [scan, Guards](audits/readiness-scan-2026-12.md#2-guards-and-verification) |
| G4: CI run steps lack `--frozen` | Guard | P3 | Open | [scan, Guards](audits/readiness-scan-2026-12.md#2-guards-and-verification) |
| G5: confirm the required checks on `main` | Owner | P3 | Open | [scan, Guards](audits/readiness-scan-2026-12.md#2-guards-and-verification) |
| R4: kit copies link to origin-only files | Docs | P2 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| R6: state whether M1 is closed | Owner | P3 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| R7: no record covers the dashboard host | Owner | P3 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| R8: rule when the data-rule test convention binds | Owner | P3 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| R9: setup script calls a verified label unverified | Docs | P3 | Open | [scan, Records](audits/readiness-scan-2026-12.md#3-record-consistency) |
| W3, W5: dashes in frozen records or outside the brief's owned paths, and a tool name in a `.gitignore` comment | Docs | P3 | Open | [scan, Wording](audits/readiness-scan-2026-12.md#4-public-wording) |
| Kit: `policies/conform-review.md` section 8 links the absent `code-review-rules.md` (part of R4) | Guard | P3 | Open | [decision 25](decisions.md#25-arc-execution-one-control-room-subagents-in-worktrees) |
| Roadmap: add the dev cloud project row and update the pause point text | Docs | P3 | Open | [decision 17](decisions.md#17-no-park-and-the-orchestration-experiment) |
| When the separate hardware arrives, and its isolation mode | Owner | P2 | Open | [decision 20](decisions.md#20-isolation-acknowledged-unguarded-for-now) |
| Whether an unattended run may act on the dev cloud project | Owner | P2 | Open | [decision 23](decisions.md#23-infra-boundary) |
