# Daily run spec

*Status: approved by the owner on 2026-12-23. Changed after two reviews and verified in dev on the same day, on 2026-12-14 to 2026-12-18. Follows `docs/specs/transitions-gold.md` and replaces its rule that a `gold` command writes the neighbours of its day.*

## 1. Goal

One command brings Bronze, Silver and Gold up to date with the raw archive, and repairs the days that an earlier run missed or could not finish. The same command loads the archive from its first day.

## 2. The problem

Today each command handles one named day, and Silver and Gold also handle its neighbours. Seven simulated daily runs, repeated offline on 2026-12-23, show what that costs:

| Failure | After every later run succeeds |
|---|---|
| `gold` fails once, on the run for day 9 | Day 8 is final in Silver and stays provisional in Gold |
| The whole run for day 9 is missed | Day 9 is missing everywhere, and days 8 and 10 never become final |

Nothing reports either case. A change to the Silver rules has a similar effect: old days keep the old rules, with no mark.

## 3. The command

`chargewatch-lake daily --days N` covers the last `N` complete UTC days (default 10). Each step goes through all of them, oldest first, before the next step starts, because a Silver day also reads its neighbours:

1. **Load** static, then dynamic files. The loader already skips a day that is up to date. A day whose dynamic files were loaded less than 20 minutes after it ended is loaded again once those 20 minutes have passed, because it could never become final.
2. **Validate** each day whose validation does not cover its current Bronze revision.
3. **Silver** for each day in the window, and each built day next to it, whose `input_revision` is not the current one.
4. **Gold** for each day that differs from Silver (section 4).

A day that fails a step is reported and is not built further. The other days continue. A day whose inputs changed loses its final mark before it is built again, and Gold follows. If the build then fails, the old figures stay, marked as provisional.

Each day that a step changes prints one JSON line. The last line covers every day from the first one in Gold, so a day that has left the window is still reported. It lists:

- `missing`: days without rows in Gold, also when they have no raw files
- `provisional`: days that are not final. The first and the last day in Gold are always among them
- `older_rules`: days built by an earlier `SILVER_RULES` (section 5)
- `failed`: days that failed in this run, with the step

A larger `--days` repairs days that have left the window. The exit code is 1 when a step failed, or when the newest day is not in Gold. A wrong or empty raw bucket is therefore a failure.

The settings of both databases are read first, and a missing or malformed one stops the command before any work. Gold itself is opened at step 4. If it cannot be reached, Bronze and Silver are already up to date, and the command stops with that error, without the last line.

## 4. Gold records what it holds

New table `gold.days`, one row per day: `dt`, `status`, `is_final`, `charge_points`, `archive_slot_count`, `silver_built_at_utc`, `silver_rules`. It is written in the same transaction as the rows of that day.

- `chargewatch-lake gold` writes every day whose row in `gold.days` differs from `cw.silver.silver_runs`, each day in its own transaction. `--day` writes one day in any case.
- `gold.dim_charge_points` is replaced together with the latest built day.
- When Silver refuses a day, its run loses the final mark, and Gold follows.
- Readers can tell a day that is missing from a day that is provisional, and see which Silver rules a day follows.
- A change to the Gold SQL marks no day as old. Empty `gold.days`, and the next `gold` writes every day again.

## 5. A version for the Silver rules

`SILVER_RULES` is a number in `silver.py` and part of `input_revision`. A change to regions, power, intervals or the publish filter that alters a figure raises it, and `daily` then rebuilds the days in its window. The last line names the older days until a run with a larger `--days` covers them. The first run with this number rebuilds them once, because older runs do not hold it. A test holds a fingerprint of the Silver rows of the real fixture, with both midnights, beside the number, so a changed figure without a new number fails.

## 6. Gold in its own database

`CHARGEWATCH_GOLD_SECRET_RESOURCE` names the secret with the Gold connection string. With a catalog in Postgres it is required, because a silent fallback to the database of the catalog would leave the real Gold to age while every run looks healthy. The checks and the redaction of the catalog connection apply to it as well. With a local catalog the setting is ignored, so that a local run cannot write to the shared Gold.

Gold grows by 1.2 GB a year, and the Neon free plan stops writes to a project at 1 GB. In a shared project a full Gold would also stop Bronze and Silver. In its own project, `agent_ro` is in a database that holds no DuckLake catalog.

## 7. Time

Measured per day in dev: load about 2 minutes, validate about 22 seconds, Silver 40 to 53 seconds, Gold about 40 seconds for a whole command. A normal run loads one day and builds Silver for two, about 5 minutes. A catch-up of ten days takes about 40 minutes, and the archive of 90 days about 6 hours. A run that is killed loses nothing: the next one goes on from the state in the tables.

Dev proof, run from a laptop: rebuilding Silver and Gold for five days took 9.6 minutes, and a run with nothing to do 2.7 minutes. Most of the second is waiting for the catalog, which answers thousands of small queries, so a job close to the database should need less.

## 8. Tests

All offline, on a local lake with a small window:

- Both failures of section 2 end with every day built, and final where it can be.
- A second run writes nothing.
- A day that fails one step does not stop the others, is named in the last line, and gives exit code 1.
- A day loaded too early is loaded again and becomes final.
- A new `SILVER_RULES` rebuilds the window in Silver and Gold.
- A day refused by Silver, or whose rebuild fails, loses its final mark in Gold.
- Days that left the window missing, provisional or with older rules are in the last line.
- A run without the newest day gives exit code 1.
- A missing Gold setting is an error, and no error shows a password.

Dev proof: run `daily` once, which rebuilds the five days (section 5). Then delete one of them from `gold.days` and `gold.daily_evse_uptime`, run `daily` again, and compare Gold with Silver. A third run writes nothing. At the end, drop the old `gold` schema in the catalog's project.

## 9. Not in this increment

The schedule, the job image and its time limit, read access to the production raw bucket, an alert for a failed run, and the load of the archive since 2026-09-23. They follow in an infrastructure increment.
