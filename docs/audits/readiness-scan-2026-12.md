# Readiness scan, 2026-12

Status: scan of `chore/kit-54-upgrade` at `c637653`, 2026-12-05, increment 2 of the warm-up arc (brief `tasks/kit-54-upgrade.json`). Read-only: no file other than this one was changed, and no cloud or forge call was made. Fixes are proposed here and applied by later increments or by the owner.

Categories: the owner ruling of 2026-12-04 fixes four categories but does not name them. The owner confirmed the four used below on 2026-12-05 (decision 21).

## Scope and method

- Tracked files at HEAD (90 files) and the full history of `chore/kit-54-upgrade` at `c637653` (48 commits), including author and committer metadata and commit messages. Refs outside that branch were not scanned.
- Sweeps by pattern (`git grep`, `git log -p -G`, `git log -S`), link and path resolution against `git ls-files`, and direct reading of the records named in each category.
- The `done_means` commands of the brief, run at `c637653` before this file was written: brief validation VALID, tests 29 passed, lint and format clean, verifier PASS (10 of 10 checks).

Severity: **high** means a live secret or credential, or a record that leads an operator into a wrong action on the logger or the archive. **Medium** means a wrong or dead statement a reader will act on, or a guard gap on a stated rule. **Low** means minor staleness, cosmetic wording, or an accepted risk.

## Summary

| Category | High | Medium | Low |
|---|---|---|---|
| 1. Exposure | 0 | 2 | 9 |
| 2. Guards and verification | 0 | 1 | 4 |
| 3. Record consistency | 0 | 4 | 7 |
| 4. Public wording | 0 | 1 | 4 |

## 1. Exposure

**Method.** Pattern sweeps over HEAD and over every commit diff for provider key prefixes, private key blocks, service-account key fields, connection strings with credentials, bearer tokens, credential-like assignments, personal email domains, phone numbers, local home paths, IPv4 addresses, cloud project numbers, service-account addresses, service URLs and database hostnames; author and committer metadata of every commit; the ignore rules and the untracked files they cover. Detector patterns and test fixtures in the kit were read to tell them apart from real values.

**Findings.** 11 in total: 0 high, 2 medium, 9 low.

**Status.** No live secret or credential was found at HEAD or in history, so nothing needs rotation. The 2 medium findings are open with the owner, outside the repository. The 9 low findings are closed with no action proposed. By the owner ruling of 2026-12-04, locations and details of exposure findings are not recorded in the repository.

## 2. Guards and verification

**Method.** Read the editor settings and hook wiring, the git hooks directory and git configuration, the three CI workflows, the verifier and its report, the push script, the brief validator, `adapters/project-spec.yaml`, and the working rules in `AGENTS.md` and `policies/`.

**Enforced mechanically.**

| Guard | What it enforces |
|---|---|
| Verifier, `scripts/verify_kit.py` | Settings (deny list, no wildcard allow, bypass disabled), hook wiring, project specification, skill shape, commit-history rule over `HEAD`, staged-content rules, task briefs, kit digests, kit files committed, kit tests (221). PASS at `c637653`. |
| Tool-call hooks | A read-only session banner at start; a secrets guard before every shell, read, write, edit and search call. |
| Permission settings | Deny list for push, remote changes, recursive forced delete and two download commands; bypass mode disabled; commit and review attribution switched off. |
| CI on pull requests to `main` and pushes to `main` | Lint, format check and tests; dashboard tests on dashboard paths; the verifier with full history. Actions pinned by commit, read-only token, no persisted credentials. |
| Push script, `scripts/push_increment.py` | Refuses `main`, a branch not shaped `type/slug`, a dirty tree, a second remote and a failing verification; never merges. |
| Brief validator, `scripts/task_contract.py` | Brief shape and limits, and owned-path overlap with other active briefs. |

**Documented guidance only.** Bounded tasks; write scope (owned paths are not compared with the diff); report style; the conform review and the second review lane; the overnight rule; the context figures (no context guard runs in this repository).

**Isolation.** `acknowledged-unguarded`, acknowledged by the maintainer on 2026-12-04 (`adapters/project-spec.yaml`). There is no sandbox; the secrets guard is the only guard against secret-file reads by shell.

**Findings.**

| ID | Location | Finding | Severity | Proposed fix |
|---|---|---|---|---|
| G1 | `scripts/commit_guard.py`, the three CI workflow files | No mechanical secret scan covers committed content: the staged-content scan runs only when called by hand, no pre-commit hook calls it, the verifier sees an empty index at push time and in CI, and CI does not scan the pull request diff. | Medium | Add a CI step that scans the files a pull request changes; a kit-level change, through the kit origin. |
| G2 | `.githooks/commit-msg` | The hook is inactive: nothing sets `core.hooksPath` and no document tells a contributor to; the verifier's commit-history check covers the same trailers at review time. | Low | Document the one-time activation in `CONTRIBUTING.md`, or remove the hook. |
| G3 | Verifier, commit-history check | The check reads message lines, not the author field, so commits authored under a coding tool's identity pass it (see W4). | Low | Decide in the attribution decision entry (increment 4) whether author identity is in scope; if so, extend the check upstream. |
| G4 | CI workflow `ci.yml`, lines 29, 32, 35 | After a frozen install, the lint, format and test steps call `uv run` without `--frozen`, while the brief proves with `--frozen`; a lock that no longer matches `pyproject.toml` would be updated in CI instead of failing it. | Low | Add `--frozen` to the three run steps. |
| G5 | Forge settings | Whether the CI and verify jobs are required checks on `main` is not visible in the repository, and this scan made no forge call. | Low | Owner confirms the branch protection of `main`. |

Accepted, not a finding: the deny list is prefix-matched, so under `acknowledged-unguarded` a wrapped command is not stopped mechanically. The owner accepted this on 2026-12-04; revisit when a verified sandbox exists.

**Checked and clean.** Both hooks resolve to existing scripts; the deny list and bypass setting match the verifier's expectations; every workflow pins its actions by commit and runs with read-only permissions; the verification command in `AGENTS.md` matches the project specification; all 3 briefs validate.

## 3. Record consistency

**Method.** Compared the guidance files, `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/roadmap.md`, `docs/operations.md`, `docs/decisions.md`, `docs/data-notes.md`, `docs/specs/m1-logger.md`, `docs/KIT_BOOK.md`, `adapters/`, `models.yaml`, `pyproject.toml`, the `Dockerfile`, the workflows, the deploy, setup, monitoring and cleanup scripts, the logger source and the tests with each other and with `git log`. Every relative link and every backticked repository path in the project-owned documents was resolved.

**Findings.**

| ID | Location | Finding | Severity | Proposed fix |
|---|---|---|---|---|
| R1 | `README.md:171-172` | States the kit files are under MIT, while `adapters/KIT_NOTICE.md` lines 6 and 9 grant Apache-2.0 for exports from kit 51 on. | Medium | Say Apache-2.0, or point to the notice without naming a licence. |
| R2 | `AGENTS.md:3` | Names kit origin commit `84648bdfb9eb`; the notice records `35ef64fe7a5e` for kit 54. | Medium | Update the status line, or point to the notice instead of a hash. |
| R3 | `docs/decisions.md:164` | Decision 15 says the alert watches the raw prefix; the specification section 8 and `scripts/monitoring/dead-man.json` watch the whole bucket, and `39b3e1a` corrected only the roadmap. | Medium | Append a dated note to decision 15; its text stays (increment 4). |
| R4 | `policies/child-session.md`, `policies/conform-review.md`, `policies/contribution.md`, `docs/KIT_BOOK.md` | The kit copies link to or name origin-only files absent here: an orchestration audit and a decision file (dead links), a review rules file (dead link), a publish executor, a token meter, a maintenance scan and a repository verifier. | Medium | Note in `AGENTS.md` that origin-only paths are expected to be absent, and report the dead links to the kit origin; the copies are digest-checked and stay as they are. |
| R5 | `docs/roadmap.md:110`, `:112` | Two open risks are answered: the alert was proven by the real outage of 2026-11-23, and run time was measured at p50 310 ms (specification section 11). | Low | Mark both risks closed with their evidence. |
| R6 | `docs/roadmap.md:15`, the project guidance file line 13, `docs/specs/m1-logger.md` section 11 | M1 reads "Running" and "Current milestone" while its checklist is 9 of 9 ticked; no record says whether M1 is closed and the pause point reached. | Low | Owner states M1's state in the roadmap. |
| R7 | `docs/roadmap.md:16`, `README.md:21` | The live dashboard is linked from the README, but the roadmap lists the scorecard as Planned and no decision entry covers the dashboard host, which is not in the locked stack. | Low | Add a decision entry or a roadmap note for the dashboard. |
| R8 | The project guidance file line 85, `tests/`, `dashboard/README.md` | The convention says every data rule gets a test with a real fixture; no data-rule test exists yet, and the dashboard tests use a synthetic snapshot although the dashboard applies data rules. | Low | Owner rules whether the convention binds from M3, or a trimmed real fixture is added. |
| R9 | The cloud setup script in `scripts/`, line 175 | Calls the `WriteObject` label unverified; specification section 11 records it verified. | Low | Reword the comment as verified (outside this brief). |
| R10 | `docs/data-notes.md:36-39` | Gives sizes as gzip, while the archive stores `.json.zip` as served (decision 5, specification section 9). | Low | Say the measurement used gzip and the archive stores the served format. |
| R11 | `AGENTS.md:16` | The hand-off row reads "(none yet)", while hand-offs were committed earlier (`e8a51ea`, `d4e139f`) and are now ignored by rule (`913f9d0`). | Low | Reword as: hand-offs are private and ignored by git; no pointer. |

**Checked and clean.** Every relative link in the project-owned documents resolves. Region, bucket, schedules and retry settings agree across the guidance, roadmap, specification and scripts. Decision numbers cited elsewhere exist. The specification matches the logger code (slot flooring, object naming, timeouts, metadata, error stages, log fields) and the deploy flags. The five runtime dependencies match the README, the specification and `tests/test_write_path_guard.py`. `models.yaml` pins exact versions with no `-latest` alias. The project specification's limits match the guidance's hard rules. The operations record's object counts match its gap list. The specification is a frozen record; its dated statements were accurate at their dates.

## 4. Public wording

**Method.** Swept tracked files and every commit message for em and en dashes, Greek script, coding tool, model and vendor names, attribution trailers, author identities and subject length; read the opening sections of `README.md` and `docs/operations.md` for plain words.

**Findings.**

| ID | Location | Finding | Severity | Proposed fix |
|---|---|---|---|---|
| W1 | `docs/roadmap.md` (20 lines), `docs/data-notes.md` (15), `README.md` (1), `SECURITY.md` (1) | 37 lines with em or en dashes in owned documents; the brief's dash check fails on them. | Medium | Replace them in increment 3. |
| W2 | The project guidance file (13 lines) | Em and en dashes; the brief allows punctuation fixes only in this file. | Low | Replace them in increment 3, punctuation only. |
| W3 | `docs/decisions.md` (18), `docs/specs/m1-logger.md` (11), the cloud setup script (8), `scripts/deploy.sh` (5), `.gitignore` (3), three logger source files (1 each), `models.yaml` (1), the arc brief (1) | Dashes in frozen records or outside the brief's owned paths. | Low | Frozen records keep their text; list the rest for a later arc. |
| W4 | History | 3 commits before this arc are authored under a coding tool's identity; this arc's commits use the session's identity, as the arc prompt asks. | Low | Settle in the attribution decision entry (increment 4); no history rewrite. |
| W5 | `.gitignore:35` | A comment names a coding tool. | Low | Use a neutral comment such as "editor session files" (outside this brief). |

**Checked and clean.** Repository text is English; Greek script appears only in the registry's own acronym and in quoted data values. All 48 commit subjects are within 72 characters; no commit message contains a dash; the only trailers are sign-offs on the 10 dependency-bot commits, exempt under decision 16. Model and vendor names in decisions 9 and 14, `models.yaml` and the roadmap's risk table name the runtime model choice, which is project subject matter, not attribution. File and directory names that a tool requires cannot change and are not findings. No filler or unclear wording was found in the sections read.

## Fix routing

| Increment or owner | Findings |
|---|---|
| 3, lexis rule and dash cleanup | W1, W2; R10 and R11 may ride along as plain-word fixes in owned files |
| 4, decision entries | R3, G3, W4; R7 if the owner wants a decision for the dashboard |
| 5, backlog | G1, G2, G4, R4, R5, R9, W3, W5 as backlog items |
| Owner | Exposure items (outside the repository), G5, R6, R8, and R1, R2 if not taken by increment 3 |

## Closed, 2026-12-05

| Findings | Closed by |
|---|---|
| W1, W2 | `36147fe`, `201ad88` |
| G3, W4 | Decision 18 (`f6925f4`, refined in `3430892`) |
| R3 | The note on #15 under decision 21 (`3430892`) |
| R1, R2, R5, R10, R11 | `9e9f18d` |

## Closed, 2026-12-16

| Findings | Resolution |
|---|---|
| G1, G2, G4 | Closed by `tools/pr_secret_scan.py` + `security.yml` (`5c695a1`), `CONTRIBUTING.md` hook note, and `--frozen` CI steps (`fb1f129`) |
| R6 | Closed: M1 marked `Closed (running)` in `docs/roadmap.md` (9/9 DoD verified) |
| R7 | Closed: Streamlit Community Cloud hosting recorded in `docs/roadmap.md` and `dashboard/README.md` |
| R8 | Closed: real trimmed fixture added (decision #26) and tested across `dashboard/tests/` and `packages/lake/tests/test_extract.py` |
| R9, W3, W5 | Closed: `WriteObject` verified in `scripts/setup-gcp.sh`, neutral `.gitignore` comment, and 13 em/en dashes removed from `scripts/deploy.sh` and `scripts/setup-gcp.sh` (frozen records keep their text) |

Remaining open: `R4` (origin-only links inside digest-pinned kit copies; noted in `AGENTS.md` and queued upstream) and `G5` (GitHub ruleset `24646256` verified 2026-12-16: `test` is required; adding `verify` and `security` stays with the owner). Exposure findings stay private with the owner per decision #21.
