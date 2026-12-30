# Decision record

Every locked choice, with the reason and what would reverse it. Add an entry rather than
silently changing a line above.

*Locked 2026-09-19/20.*

*Note, 2026-12-22: `docs/roadmap.md` and `docs/operations.md` were moved out of the public
repository on 2026-12-18. Entries here and in `docs/specs/` that name them keep their text.*

---

### 1. GCP, not AWS
Since July 2025 the AWS Free Plan **closes the account after 6 months** and deletes
resources. GCP's Always Free tier does not expire and the account survives credit
expiry. For a portfolio project that must stay live indefinitely, this is decisive.

*Reverses if:* nothing foreseeable.

### 2. Cloud Run **Service**, not Job
The always-free allowance is request-based and applies to Services. Jobs bill
differently and do not benefit. Estimated load: 144 runs/day × ~15s × 1 vCPU ≈ 65,000
vCPU-sec/month against 180,000 free.

*Reverses if:* a single run exceeds ~60s, at which point revisit.

### 3. DuckLake v1.0 as the lake format
DuckDB alone is single-writer and file-based, which breaks in a stateless runtime — a
problem already hit on another project. DuckLake puts the catalog in Postgres and data
in object storage, giving ACID, snapshots/time travel, schema evolution and safe
concurrent access. Reached v1.0 April 2026.

Supersedes an earlier plan to add Apache Iceberg later — DuckLake provides the same
lakehouse properties with far less machinery.

*Reverses if:* Spark/Trino interop becomes necessary → Iceberg.

*Known caveats:* deletion vectors are still experimental; smaller ecosystem than Iceberg.

### 4. Catalog in Neon Postgres
DuckLake requires a catalog database. Neon is free, scales to zero, and the same
instance also serves the gold schema.

*Amended 2026-12-23 by #31:* Gold moves to a Neon project of its own.

### 5. Raw in GCS, never deleted
Single source of truth. Every model is recomputable from raw. Volume is ~35 GB/year
as served (`.json.zip`); a lifecycle rule moves objects to Coldline after 30 days.

### 6. Only transitions in the lake, not every snapshot
Raw volume is 3.75 GB/day (26 MB × 144 snapshots). Storing every snapshot as rows
would be ~525M rows/year for data that barely changes. Storing state transitions is
50-100× smaller and is the correct model for uptime analytics, which needs durations
rather than samples.

This is SCD Type 2 applied to a streaming snapshot feed.

### 7. Gold served from plain Postgres
The NL→SQL agent needs a small, stable, well-named schema and a hard read-only
boundary. A Postgres role gives that cleanly. Pointing an LLM at the whole lake is both
unsafe and bad for accuracy.

### 8. Polars for diffing, SQLMesh for models
The diff is a ~10,000-row set comparison every 10 minutes — Polars is ideal.
SQLMesh's `incremental_by_time_range` is built for time-partitioned feeds; in dbt the
same behaviour is hand-rolled. SQLMesh also brings column-level lineage and virtual
data environments, which pair well with Neon branches.

*Superseded in part 2026-12-23 by #30:* Polars stays for diffing. SQLMesh is not used; Gold
is plain SQL.

### 9. All models via Vertex AI
Vertex Model Garden serves both Gemini and Claude, so one auth, one billing, one SDK.

*Open item:* confirm Claude model availability in `europe-west1` before building the
anomaly agent. Gemini is available there, so setup was not blocked.

### 10. Flash-Lite for NL→SQL, Sonnet for the rest
The frequently-run agent is the cheap one; the expensive agents run rarely (the report
writer ~4×/month). Cost optimisation therefore only matters for NL→SQL.

*Reverses if:* eval accuracy on the golden set falls below ~85% → step up a tier, and
keep the chart that shows why.

### 11. No Kafka, Kubernetes, vector DB, or fine-tuning
A 10-minute feed needs a cron, not a streaming platform. One container needs Cloud Run,
not an orchestrator. The data is tabular, so RAG adds nothing. Each would add running
cost and failure modes with no matching benefit.

*Reverses if:* AFIR regulatory texts are added as a corpus → then RAG earns its place.

### 12. Shell scripts now, OpenTofu later
IaC is the right end state, but costs roughly a week for zero benefit while there is
one environment.

*Reverses if:* a second environment (staging) is needed. That is the trigger — at which
point it solves a real problem and makes a better story.

*Note, 2026-12-30:* the isolated dev GCP project (`infra/dev/`) already uses OpenTofu
(provisioned 2026-12-13); production stays on shell scripts until a later change.

---

*#13-15 added 2026-09-21 (roadmap revision). They change the order of work and the shape
of the agent layer; #1-12 above are untouched.*

### 13. Semantic layer: lightweight, no new service
The NL→SQL agent should answer against *metrics*, not tables. "Uptime by operator" has
one correct definition — AC/DC normalised, on the `(location_id, evse_uid)` grain,
`publish == false` excluded — and that definition belongs in one place, versioned, not
re-derived by a model on every question.

Metric and dimension definitions live **in the repo**, over the existing gold schema in
Neon. Permissions stay exactly where #7 put them: the read-only `agent_ro` role. No new
database, no new deployment, no new surface to secure.

Two candidate implementations, to be decided at M4 on evidence:
- **Boring Semantic Layer** — Ibis-based, compiles metrics to SQL, already speaks MCP,
  which makes #14 close to free.
- **Plain YAML definitions + Postgres views** — fewer moving parts, no dependency, but
  MCP exposure is then hand-rolled.

*Rejected:* Cube and similar server-shaped semantic layers. They mean a second
long-running service, its own container, its own cost and its own failure mode, for a
project whose whole cost argument is one Cloud Run service inside the free tier.

*Consequence, and the reason this lands at M4 rather than after the agent:* the NL→SQL
agent (M5) targets metrics, and the golden set of 50 is written **against metric
definitions**. Building the agent first would mean rewriting every eval once the
semantic layer arrived — and evals that get rewritten to match the system stop being
evals (see #10).

*Reverses if:* the metric surface outgrows what a repo of definitions can express —
realistically, multiple consumers needing caching and pre-aggregation. Not before there
are paying consumers.

### 14. MCP server over the semantic layer, in place of the anomaly investigator
The M6 slot previously held a multi-step anomaly-investigation agent. It now holds an
MCP server that exposes the semantic layer to *any* agent.

Reasons:
- **It is near-free once #13 exists.** The semantic layer already resolves a metric
  request to safe SQL under `agent_ro`. MCP is a protocol wrapper over that, not new
  capability — and if the Boring Semantic Layer option wins, it is largely built in.
- **It is the natural shape of Phase 3.** The monetisation ladder's paid-API rung
  assumed a REST API and a dashboard nobody asked for. The realistic version is that
  the customer brings their own agent and points it at this archive. An MCP endpoint
  is that product, and it is also the most legible demonstration of the archive's
  value: the data is the moat, the interface is thin.
- The anomaly investigator needs *months of transitions* before there are anomalies
  worth investigating. It was scheduled before the data to feed it would exist.

The anomaly investigator moves to "later" in the roadmap. Its `anomaly_investigator`
role stays pinned in `models.yaml` — unused, but pinned, so that reviving it does not
start with a model-selection argument.

*Note on #9's open item:* that entry ties the "confirm Claude availability in
`europe-west1`" check to building the anomaly agent. With the anomaly agent deferred,
the first Claude consumer is the **report agent**, so the check must happen before that
instead. #9 itself is left as written.

*Reverses if:* MCP loses adoption as an integration standard, in which case the same
semantic layer gets a thin HTTP API instead — the layer is the asset, the protocol is
not.

### 15. Ingestion isolation and observability belong to M1
Observability was previously one line item late in the plan, bundled with Langfuse. That
conflated two unrelated things: *is the archive still being written* and *what did an
agent cost*. The first is existential and must exist on day one; the second is a nicety
that matters only once agents run.

M1 therefore owns ingestion isolation and ingestion observability:

- **A dead-man's switch.** Cloud Monitoring alerts when no new object has landed in the
  raw prefix for ~30 minutes. The failure mode of a logger is *silence*, not an error —
  a crashed container raises nothing, and nothing is exactly what an error-based alert
  reports. The alert must fire on absence, and must be verified once by pausing the
  Scheduler job and waiting for the email.
- **GCS is the only dependency in the write path.** No Neon, no DuckLake, no validation
  before the write. The logger fetches bytes and stores bytes. This is why contracts sit
  at M3, downstream of raw: when the feed's schema changes — and it will — validation
  fails in a batch job that can be re-run over retained raw data, while ingestion keeps
  capturing. A validator in the write path converts a schema change into permanent data
  loss.
- **Scheduler retries, with idempotent object names** derived from the fetch timestamp,
  so a retried run is a no-op for its slot (create-if-absent) rather than producing a
  duplicate snapshot.
- **A ~5 €/month budget alert on gross spend.** Alert only, never a spend cap: GCP's cap
  enforcement *pauses services*, and a paused logger is permanently lost snapshots. Gross
  rather than net, or trial credits mask all spend until they run out.
- **ENTSO-E is out of scope for M1.** Wholesale prices are backfillable from the
  Transparency Platform at any time. Only the Μ.Υ.Φ.Α.Η. dynamic feed is perishable, and
  M1 should contain nothing that is not perishable.

**M7 keeps only agent tracing and cost** — Langfuse, cost per agent run, eval-accuracy
history. Nothing in M7 watches the logger.

*Reverses if:* nothing. This is the direct application of the project's first rule — when
in doubt, favour keeping the logger running.

### 16. Dependabot's sign-off is exempt from the commit-history rule
The kit's commit-history rule rejects every `Signed-off-by` line. GitHub adds
`Signed-off-by: dependabot[bot] <support@github.com>` to every Dependabot commit, and
`dependabot.yml` has no setting to drop it, so every dependency PR failed `verify`
(first seen on PR 13). Rewriting each bot commit by hand is the kind of chore that ends with
security updates left unmerged, which is worse for the logger than a trailer.

The exemption is narrow: that exact line, in a commit whose author email is Dependabot's
noreply address. Any other trailer or signature in a Dependabot commit still fails, and
human commits are unaffected. Author email is not authenticated, which is acceptable
because the rule is history hygiene, not access control. `scripts/commit_hygiene.py` and
`policies/contribution.md` are therefore target-owned (`skipped` in
`adapters/KIT_NOTICE.md`), and a kit upgrade leaves them alone.

*Reverses if:* Dependabot allows the sign-off to be disabled, or the kit gains its own
bot exemption — then return both files to the kit's copies.

*Reversed 2026-10-08:* the kit gained its own bot exemption in version 14 (`bot_authors` in
`adapters/project-spec.yaml`). With the upgrade to kit version 17 both files returned to the
kit's copies and Dependabot's author email is listed under `bot_authors`; the behaviour is the
same, now digest-checked by the kit. The project's own test of the exemption
(`scripts/test_commit_hygiene_bots.py`) was removed in 2026-12: it targeted the retired
project copy, no longer ran, and the kit's `scripts/test_commit_hygiene.py` covers `bot_authors`.

---


*Entries #17-25 and #28 covered internal workflow rulings and were moved out of the public repository on 2026-12-18.*

---

*#26 added 2026-12-06. It records the owner ruling of 2026-12-06 on the scorecard
fixture.*

### 26. A trimmed real test fixture in the public repository
Ruled 2026-12-06: the repository holds one small fixture trimmed from a real capture of
both feeds, under `dashboard/tests/fixtures/`, with its source in `SOURCE.md` there.

Reason: `CLAUDE.md` requires a test with a real fixture for every data rule. The publisher
calls the files public open data but states no licence, and `docs/data-notes.md` already
quotes real records. The fixture is 32 locations with business names removed, and from
the static file it keeps only the fields the code reads.

*Consequence:* the archive itself stays private. Revisit this when the terms question in
`docs/roadmap.md` gets an answer.

### 27. The dashboard encodes the data rules itself, in one module
Ruled 2026-12-06. The dashboard reads the live feed, not gold, so it cannot answer through
the semantic layer of #13. Its publish filter, grain and static join live in one module,
`dashboard/snapshot.py`, behind two calls: `read_static`, then `read_snapshot`. The split
follows the two cache lifetimes: the static file changes about daily, the dynamic feed
every ten minutes.

The grain key is normalised once: location id, `uid` and connector id are stripped, and
only a string or an integer is an id. A record with an empty or unusable location id or
`uid` is dropped; a connector without a usable id is kept, with no id and no power type.

The publish filter fails closed: a static file in which no location carries a `publish`
key is an error, never a file where everything is published.

The dashboard has no quarantine table, so it applies the outer-join rule this way: a
dynamic location the static file lacks is kept and counted as unmatched, and a static
location the dynamic feed lacks is counted. Nothing is dropped without a count. Both
counts assume the two files share at least one location id; if they share none,
`read_snapshot` raises instead of reporting every location as an orphan.

*Consequence:* from M4 the rules exist twice, here and in the semantic layer. The trimmed
real fixture of #26 is the check that both agree.

*Reverses if:* the dashboard moves to reading gold.

### 29. Bronze holds daily structured Parquet per feed; transitions remain the long-term silver lake
Ruled 2026-12-16 (M2 spec, `docs/specs/m2-bronze-lake.md`). Entry #6 says the lake stores state
transitions rather than every snapshot so long-term storage does not retain ~525M raw snapshot
rows per year. M2 clarifies the boundary between Bronze and Silver:

- **Bronze (M2)** stores daily structured Parquet per feed in DuckLake
  (`bronze.dynamic_evse_snapshots`, `bronze.static_evse_snapshots`, and `bronze.ingest_manifest`),
  keyed at `(slot_utc, location_id, evse_uid)`. Bronze is the typed, queryable landing zone over
  `raw/` that feeds M3 contracts and the downstream SCD-2 diff job.
- **Silver (Transitions milestone)** diffs consecutive Bronze snapshots into compact SCD-2 state
  transitions, preserving the storage argument of #6 for multi-year analytical history.
- Because every Bronze partition is recomputable from `raw/` (#5), Bronze retention is bounded
  once downstream transitions are running rather than accumulating raw snapshot rows indefinitely.

M2 ships first as a local CLI batch runner in `packages/lake/` verified against the dev GCP
project and dev Neon catalog on a bounded 1 to 2 recent-day backfill from production Standard
storage. Cloud Run Job packaging and scheduling follow in a separate increment outside the
logger's 256 MiB / 60s service shape (#2, #15).

*Reverses if:* daily Bronze Parquet proves unnecessary and the Polars diff reads raw `.json.zip`
directly into SCD-2 transitions without a Bronze DuckLake table.

---

*#30 added 2026-12-23. It replaces the SQLMesh half of #8.*

### 30. Gold is two tables and plain SQL views, without SQLMesh
Ruled 2026-12-23, before any Gold code existed. Gold stores two tables in Neon,
`gold.dim_charge_points` and `gold.daily_evse_uptime`. Uptime by operator, region and city,
and the AC/DC normalised comparison, are Postgres views over them. A `chargewatch-lake gold`
command writes one day at a time. The design is section 7 of `docs/specs/transitions-gold.md`.

Reasons:
- **There is little to model.** The incremental part is one table replaced by day, the same
  delete and insert that Silver already does. The rest is a handful of aggregates.
- **SQLMesh would cost more than it saves here.** It adds a second project with its own
  dependencies, a state schema in Neon, and a new copy of a table for each version of its
  model, inside a free plan of 1 GB per project.
- **Views have one definition and no refresh.** A figure per operator cannot disagree with the
  charge points it comes from.

*Given up:* column-level lineage and virtual data environments. Checks run in the command,
before the write, in place of SQLMesh audits.

*Amended 2026-12-23, after the dev proof:* the AC/DC normalised comparison is not part of Gold
yet. It called an operator comparable by its number of charge points alone, even with 15 known
minutes in a day. It returns with the metric definitions of M4 and a coverage floor. Until then
operators are compared for AC and DC separately.

*Consequence:* the views have no history of their own. If old days ever leave
`daily_evse_uptime`, the views must become stored tables first.

*Reverses if:* models start to depend on each other in several layers, or the views become too
slow or too large to compute on read. Then compare SQLMesh and dbt again.

---

*#31 added 2026-12-23. It amends #4.*

### 31. One daily command that repairs, and Gold in its own database
Ruled 2026-12-23. `chargewatch-lake daily` brings the last ten complete days up to date in
Bronze, Silver and Gold. Every step compares what it holds with its input and does only what
is missing. Gold records in `gold.days` which Silver run each day came from. Gold lives in a
Neon project of its own. The design is `docs/specs/daily-run.md`.

Reasons:
- **A run that fails must not leave a mark.** With one command per named day, a missed run left
  days missing or provisional for good, and nothing reported it. Now the next run repairs them.
- **No orchestrator is needed.** The state is in the tables, so a repeat is safe and needs no
  record of earlier runs. A tool such as Dagster or Airflow would be one more service to run.
- **A full Gold must not stop the lake.** Gold grows by 1.2 GB a year, and the free plan stops
  writes to a project at 1 GB. In its own project it cannot stop Bronze and Silver.
- **`agent_ro` gets a stronger boundary.** Its database holds no DuckLake catalog.

*Given up:* one connection string for everything. Gold needs a second secret.

*Reverses if:* the steps need different machines or schedules, or a run no longer fits in one job.
