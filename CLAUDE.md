@AGENTS.md

# ChargeWatch GR

Analytics over Greek EV-charging open data. Status and work order: `docs/BACKLOG.md`.
The stack and the reason for every choice: `docs/decisions.md`. Change a locked choice only
with a new entry there.

Mechanical rules are checks, not prose: `uv run pytest`, `uv run ruff check`, the commit-msg
hook (`git config core.hooksPath .githooks`) and `python3 scripts/verify_kit.py`. This file
holds only what they cannot catch.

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

## Commits

The body says only why. The author is whoever did the work (decision 18).
