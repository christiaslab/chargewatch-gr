# Operations record

What has happened to the running logger and to the archive it writes. Read this before
analysing `raw/`: every gap and every irregular object below is known and permanent. Raw
is immutable, so none of it is ever "fixed".

## Logger revisions

Cloud Run service `chargewatch-logger`, `europe-west1`, deployed with `scripts/deploy.sh`.

| Revision | Created (UTC) | What it shipped |
|---|---|---|
| `chargewatch-logger-00001-zx8` | 2026-09-22 13:06 | First deploy; unattended from 13:10 |
| `chargewatch-logger-00002-jfz` | 2026-10-03 07:57 | Error detail kept out of the HTTP body (CodeQL `py/stack-trace-exposure`) |
| `chargewatch-logger-00003-tzf` | 2026-10-21 19:13 | Source commit not recorded |
| `chargewatch-logger-00004-8f9` | 2026-12-04 10:45 | `main` at `e46e06b`: `opentelemetry-api` 1.45.2 (Dependabot security fix) |
| `chargewatch-logger-00005-llh` | 2026-12-04 12:56 | `main` at `951f43a`: total fetch deadline, `severity` on the log line |

Each revision's image lives in the Artifact Registry repository `cloud-run-source-deploy`
(`europe-west1`). `scripts/artifact-cleanup.sh` sets the retention policy: keep the three
most recent images, delete the rest once older than 30 days. A revision whose image is
gone can no longer be rolled back to, so roll back only to one of the three newest.
The policy was set in dry-run mode on 2026-12-04 12:57 UTC; it deletes nothing until
`--apply`.

## Archive gaps

Gap scan of `gs://chargewatch-raw-gr/raw/` on 2026-12-04, from the first slot to that day:
10,491 dynamic objects (2026-09-22 13:10 → 2026-12-04 11:10 UTC) and 73 static objects
(2026-09-23 → 2026-12-04). No object is smaller than half or larger than one and a half
times the median size.

Follow-up gap scan on 2026-12-13 (2026-12-05 00:00 → 2026-12-13 16:00 UTC): 1,249 of 1,249
dynamic objects and 9 of 9 static objects (2026-12-05 → 2026-12-13) present; 0 missing
slots and 0 size outliers (dynamic range 728,326 to 853,092 bytes, median 850,387 bytes).

Follow-up 7-day health check on 2026-12-16 (`tools/logger_health.py --days 7`, `"result": "PASS"`):
1,008 of 1,008 dynamic objects (range 848,256 to 853,092 bytes, median 851,182 bytes) and
7 of 7 static objects (range 1,465,847 to 1,484,216 bytes, median 1,482,618 bytes) present;
0 missing slots, 0 size outliers, both Scheduler jobs `ENABLED`, revision
`chargewatch-logger-00005-llh` ready.

| Feed | Missing slots (UTC) | Count | Cause |
|---|---|---|---|
| dynamic | 2026-11-23 20:30 → 22:00 | 10 | Upstream outage |
| static | none | 0 | |

**2026-11-23 outage.** From the 20:30 slot (first failure logged at 20:31:14) to about
22:15 UTC the feed host did not accept connections (`ConnectTimeout`). Each slot in the gap failed four times: the first
attempt and three Scheduler retries, with 30, 60 and 120 s backoff. The third retry stored
slot 22:10 at 22:15:58. The dead-man alert opened and then resolved itself on the production
policy. These are the only failures in the 30 days of logs kept at the time of the scan.

A slot's retries end about six minutes after it starts, so any upstream outage longer than
that costs slots. This is by design: no in-process retry, three Scheduler retries
(`docs/specs/m1-logger.md` §3.5 and §7).

## Irregular objects

A manual `gcloud scheduler jobs run` sends the job's *next* schedule time, so it claims the
next slot early. That object holds data fetched a few minutes before its slot, and the
scheduled run for that slot logs `created=false`.

| Object | Fetched (UTC) | Why |
|---|---|---|
| `raw/dynamic/dt=2026-09-22/20260922T1320Z.json.zip` | 13:14 | Manual run after the first deploy |
| `raw/dynamic/dt=2026-10-03/20261003T0800Z.json.zip` | 07:57 | Manual run after redeploy |
| `raw/dynamic/dt=2026-10-21/20261021T1920Z.json.zip` | 19:14 | Manual run after redeploy |
| `raw/smoke/GR.IDRO.dynamic.data.latest.json.zip` | 2026-09-20 08:03 | Pre-launch smoke test; outside `raw/dynamic/` and `raw/static/` |

Static objects land at 03:05 under slot 03:00 by design: the job runs at 03:05 and the slot is
floored to the 10-minute grid.
