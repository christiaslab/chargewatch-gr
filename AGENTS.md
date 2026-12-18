# Working guidance for chargewatch-gr

Status: installed from the PAES portable kit (`adapters/KIT_NOTICE.md`), unified with
project rules; edit freely, this file belongs to chargewatch-gr. `CLAUDE.md` imports this
file via `@AGENTS.md` so every agent reads the same rules.

Analytics over Greek EV-charging open data. Status and work order: `docs/BACKLOG.md`.
The stack and the reason for every choice: `docs/decisions.md`. Change a locked choice only
with a new entry there. Domain terms: `GLOSSARY.md`.

## Read first

| Need | Canonical record |
| --- | --- |
| Commit-history and staged-content rules | [policies/contribution.md](policies/contribution.md) |
| One increment, one worktree, one branch | [policies/worktree-flow.md](policies/worktree-flow.md) |
| Review against the written rules | [policies/conform-review.md](policies/conform-review.md) |
| Task brief fields | [contracts/task-contract.yaml](contracts/task-contract.yaml) |
| Publishing an increment through the one allowed push path | [.claude/skills/publish-increment/SKILL.md](.claude/skills/publish-increment/SKILL.md) |
| Kit origin and digests | [adapters/KIT_NOTICE.md](adapters/KIT_NOTICE.md) |
| Project specification: roles, verification command, integration path, limits | [adapters/project-spec.yaml](adapters/project-spec.yaml) |
| Latest session hand-off and open items | Private and ignored by git; no pointer |

## Verification

Run before reporting any task as complete:

```sh
python3 scripts/verify_kit.py
```

It must print `"result": "PASS"`. Also run the code and security checks:
`uv run --frozen --no-sync ruff check`, `uv run --frozen --no-sync ruff format --check`,
`uv run --frozen --no-sync pytest`, `uv run --frozen --project dashboard pytest dashboard/tests`,
and `python3 tools/pr_secret_scan.py --all`. Do not weaken a check to make it pass; report
the conflict instead.

## The archive comes first

The dynamic feed is a snapshot, not a history: whatever the logger misses is lost for good.
Nothing may compromise the continuity of ingestion; when in doubt, keep the logger running.
Raw is immutable: never change or delete anything in the raw bucket, by code or by hand.
Read `docs/operations.md` before analysing raw: its gaps are permanent.

## Hard rules

- No secrets in the repo. Connection strings and keys live in Secret Manager.
- Agents, the semantic layer and the MCP server reach data only through `agent_ro` on the
  gold schema: never the lake, never write access.
- No model in ingestion or diffing; both stay deterministic.
- Evals decide the model. Write the golden set before tuning.

## Data rules for every new code path

Each comes from a defect in the live feed (`docs/data-notes.md`). Give each a test with a
real fixture.

- Drop locations the static file marks `publish == false`. The dynamic feed has no flag.
- Grain is `(location_id, evse_uid)`, never `evse_uid` alone.
- Outer join static and dynamic; orphans go to quarantine, not away.
- Status comes from the dynamic feed only. `state` is junk: never a region.
- Normalise city names to Latin before grouping: `Athens`, `Αθήνα`, `Athina` are one city.
- Never compare uptime across operators without normalising for AC/DC.
- Detect transitions by diffing snapshots, never from `last_updated`.

## Working rules

- **Language.** Repository content is in English, in plain words, point first, no filler and no em or en dash as punctuation. Frozen records keep their text.
- **Bounded tasks.** A task names its goal, the files it may write, what is out of scope, and the commands that prove it is done. Work that grows beyond that stops and reports.
- **Explicit write scope.** Write only inside the declared files and directories.
- **Verification before completion.** A claim that work was done is not evidence. Run the verification commands above and quote the results.
- **Concise reports.** Lead with the outcome and the verification result, then what changed and what remains.
- **Commits.** The body says only why. The author is whoever did the work (decision 18). No attribution trailers or generated-by lines; technical provenance goes in the body. Enable hooks with `git config core.hooksPath .githooks`.

## Enforcement

Mechanically enforced by `scripts/verify_kit.py`: the permission deny list and no-bypass setting, hook wiring, the project specification and its verification command, the shape of every skill, the commit-history rule over `HEAD`, the staged-content rules, task briefs under `tasks/`, and the kit digests. Code and text invariants are enforced by `tests/test_guardrails.py`, `tests/test_write_path_guard.py`, `tests/test_infra_guard.py`, and `tests/test_agent_text.py`. Digest-pinned kit copies under `policies/` and `docs/KIT_BOOK.md` occasionally name PAES origin-only files (such as code-review-rules.md); those paths are expected to be absent in this checkout.
