# Silver corrections spec

*Status: approved by owner (2026-12-22). Implemented, and proven on five real days, first in a local catalog and then in dev (section 7). Amends `docs/specs/m3-contracts.md` sections 6.2 and 7, and `docs/specs/transitions-gold.md` sections 4, 6 and 7. Where they differ, this spec wins. Gold (Increment B) does not start until sections 3 to 5 are merged and proven in dev.*

## 1. Goal

Make Silver safe to publish uptime from. A review on 2026-12-22 found ten defects. Findings 1 to 7, 9 and 10 were reproduced against the code with small inputs. Finding 8 follows from the approved spec. No published figure is affected, because no uptime figure is published yet.

| # | Finding | Effect | Fixed in |
|---|---|---|---|
| 1 | A passed validation stays valid after Bronze is reloaded | Silver builds from data that was never validated | Increment 1 |
| 2 | Only the first and last dynamic files of a day are checked | A broken file in between hides a fault, which then counts as up | Increment 1 |
| 3 | The result depends on the order in which days are built | 600 seconds and one transition appear or disappear | Increment 2 |
| 4 | The 20-minute continuity rule does not hold across midnight | A gap and a direct transition cover the same time | Increment 2 |
| 5 | A gap has one cause for its whole length | Lost snapshots are charged to the operator | Increment 2 |
| 6 | An operator change inside a day is ignored | All the time goes to the first operator seen | Increment 2 |
| 7 | Validation and Silver treat `available` differently | A status is reported as unknown and also counted as up | Increment 1 |
| 8 | A charge point absent for a whole day has no intervals | Coverage rises when chargers disappear | Increment 2 |
| 9 | Region polygons are drawn by hand | Porto Heli, Ermioni and Agioi Theodoroi become Attica, Kymi becomes unknown | Increment 3 |
| 10 | Three-phase power is calculated as if the voltage were line to line | A 22 kW charger becomes 12.75 kW, or moves to the 22-50 kW band | Increment 3 |

## 2. Decisions

1. **A broken snapshot becomes a lost slot, not a lost day.** Raw files never change, so a rule that fails the whole day would block that day for good. A day still fails when more than 6 dynamic snapshots (one hour) are broken.
2. **A day is provisional until the next day is loaded.** The last minutes of a day depend on the first snapshots of the next one. Silver marks each day as final or provisional, and Gold carries the mark.
3. **The static file names the operator for the day.** A charge point has one operator per day, which keeps the Gold grain. A different operator in the dynamic feed is recorded in quarantine. A handover is therefore dated to the day, not to the minute.
4. **Region boundaries wait for a source with a suitable licence.** The Eurostat administrative boundaries exclude commercial use, so they cannot be committed here. Increment 3 corrects the known errors by hand and adds a test set of border towns. Official boundaries follow when a licence is confirmed.

## 3. Increment 1: validation gate (findings 1, 2, 7)

**Bronze revision.** The revision of a day is the SHA-256 of its `ingest_manifest` rows, sorted by feed and object, over `feed`, `source_object`, `row_count`, `contract_status` and `ingested_at_utc`.

- `validate_day` stores it in the new column `validation_runs.bronze_revision`, for every status including `skipped_empty`.
- `build_silver_day` recomputes it and raises `SilverPrerequisiteError` when it differs or is `NULL`. Rows written before this change therefore need a new validation.
- A day whose files were loaded before every file was checked is loaded again, without `--force`. Until then `validate_day` raises `ContractViolationError`.

**Every snapshot is checked.** `load_day` already reads every file. It now runs `validate_raw_envelope` on each one and records the result in two new `ingest_manifest` columns, `contract_status` (`passed` or `failed`) and `contract_error`.

- A dynamic snapshot without a single charge point fails too.
- A failed dynamic snapshot, including one that cannot be unzipped or parsed, writes no Bronze rows. It keeps its manifest row, with `row_count = 0`.
- Silver treats a failed slot as missing from the archive, so its time is an `archive_gap`.
- `validate_day` raises `ContractViolationError` when more than 6 dynamic snapshots failed, or when no static file of the day passed.
- `validate_day` no longer reads raw files. `--raw-dir` and `--bronze-only` are removed from `validate`.
- The new column `validation_runs.failed_slot_count` reports the number of failed snapshots.

**One status rule.** `contracts.py` holds one function that strips and upper-cases a status. Validation and Silver both call it. A status that is valid only after that step is recorded as `status_format`, not `unknown_status`, and is used normally.

## 4. Increment 2: intervals (findings 3, 4, 5, 6, 8)

**Midnight.** The interval builder receives observations from both sides of the day, read from Bronze and never from Silver:

- the last observation of the previous day at or after 23:40Z
- the first observation of the next day at or before 00:10Z

The continuity rule is then the same everywhere: two observations at most 20 minutes apart are continuous. Intervals are still clipped to the day. A status change is recorded on the day of the later observation. An observation from a neighbouring day counts only if that day passed validation and the charge point was published on it.

**Final and provisional days.** `silver_runs` gains two columns:

- `input_revision`: the Bronze revisions of the previous day, the day and the next day
- `is_final`: true when the day and both neighbours have a current validation, and their dynamic files were loaded late enough to hold every slot the day depends on, 20 minutes after it ends. An empty neighbour does not count, because Bronze cannot tell a day without files from a day that was not loaded. The first day of the archive therefore stays provisional.

After building a day, `chargewatch-lake silver` rebuilds the previous and the next day when they have a Silver run whose `input_revision` no longer matches. Building the same days in any order gives the same rows. When the requested day is refused, its earlier build loses the final mark and its neighbours are still rebuilt. A build also stops when Bronze changes while it runs.

**Gaps.** An unobserved span is split at each 10-minute slot. A slot that is in the archive is `evse_absent`. A slot that is not, or that failed its check, is `archive_gap`. Adjacent slots with the same cause are merged. Total unobserved time does not change.

**Operator.** Every interval takes `party_id` from the static file of the day, or, when that file names none, the last one in the day's dynamic feed. When the two feeds name different operators, `validate_day` records an `operator_mismatch` violation.

**Full-day absence.** A published charge point with no observation on the day gets intervals for the full 86,400 seconds, split by the gap rule. `in_dynamic_on_dt` stays false. `active_charge_points` keeps its meaning, charge points with at least one observation.

**Gold.** Every daily Gold table gains `is_final`. Nothing else in section 7 of `docs/specs/transitions-gold.md` changes.

## 5. Increment 3: regions and power (findings 9, 10)

**Regions.** Correct the polygons for the four known errors and add a test set of at least 40 towns, weighted to regional borders, coasts and islands, with its source. The set in `packages/lake/tests/fixtures/greek_towns.csv` has 290 places, with coordinates from English Wikipedia (one from Wikidata), read on 2026-12-22. A first set of 89 exposed two more errors, Domokos and Deskati. A second set of 109 exposed nine more along other borders. A third set of 71 had none. The postal codes of the real charge points then exposed seven more border errors, one of them caused by an earlier correction, and 20 places were added around them (section 7). Small settlements near a border can still be wrong. `CHANGELOG.md` states coverage as coverage, not as accuracy.

**Power.** First measure, in dev Bronze, which `max_voltage` values `AC_3_PHASE` connectors carry when `max_electric_power` is missing. Then calculate:

- up to 260 V: line to neutral, as OCPI 2.2.1 defines it, so `3 * V * A`
- from 360 V to 440 V: line to line, so `sqrt(3) * V * A`
- any other voltage: no rating

Band limits gain a 2% tolerance, so 22.08 kW and 22.17 kW both fall in `7.4-22kW`. Band names do not change. If the measurement shows other voltages in use, stop and report before writing the rule.

## 6. Tests

All tests run offline. Each finding gets a test that fails on the current code.

| # | Input | Expected |
|---|---|---|
| 1 | Validate, load one more snapshot, build Silver | `SilverPrerequisiteError`, no rows written |
| 2 | 00:00 and 00:20 `AVAILABLE`, the 00:10 file has `EVSES` in place of `evses` | 00:10 is recorded as failed, and the day passes with one failed slot |
| 2 | 7 failed snapshots in one day | `ContractViolationError` |
| 3 | 23:50 `AVAILABLE`, then 00:10 `OUTOFORDER`, days built in both orders | Identical rows: 600 seconds up, one transition at 00:10 |
| 4 | 23:40 `AVAILABLE`, then 00:00 `OUTOFORDER` | Up until midnight, no gap, one transition at 00:00 |
| 4 | 23:40, then 00:10 | 600 seconds unobserved on each side of midnight, no transition |
| 5 | Seen at 00:00 and 00:40, slots 00:10 and 00:20 lost, 00:30 captured | 1,200 seconds `archive_gap`, then 600 seconds `evse_absent` |
| 6 | Static file says AAA, dynamic feed says BBB from 00:10 | One operator, AAA, and one `operator_mismatch` violation |
| 7 | `available` | `status_format` violation and bucket `up` |
| 8 | Two published charge points, one absent all day | 172,800 seconds in total, 86,400 of them unobserved |
| 9 | The four towns in section 1 and the border set | The correct region for each |
| 10 | 32 A at 230 V and at 400 V, no stated power | 22.08 kW and 22.17 kW, both `7.4-22kW` |

In finding 2, the 00:10 slot is one missed slot, so the charge point stays continuous under the 20-minute rule. The fault in that file cannot be recovered, but it is now counted and visible.

The existing tests stay, except those that assert the behaviour replaced here. The real fixture runs through the full path in every increment.

## 7. Dev proof

Load, validate and build 2026-12-14 to 2026-12-18 in dev. Report for each day, before and after:

- up, down, unknown and unobserved time, transitions, and both kinds of gap
- failed snapshots, `status_format` and `operator_mismatch` counts
- charge points whose region or power band changed

Every charge point must sum to 86,400 seconds. Building the five days in reverse order must give identical rows. The proof covers the first real midnight carry-over.

**Result, 2026-12-22.** The proof ran on a local copy of the raw files with a local catalog, so that the old and the new code could be compared without changing dev.

- All 720 dynamic snapshots passed their check. There were no `status_format` or `operator_mismatch` violations.
- Time per bucket, transitions and gaps are identical before and after on all five days. These days have no lost snapshots, no charge point absent for a whole day, and were built in order, so the corrected cases do not occur in them. The tests in section 6 cover those cases.
- Every charge point sums to 86,400 seconds. More than 10,100 charge points a day carry their status over midnight. Reverse build order gives identical rows. The three middle days are final.
- 109 of 10,242 charge points changed region, and 209 changed power band. Of the 209, 202 are 22 kW chargers that had been placed in `22-50kW`.
- Three-phase connectors without a stated power carry 220, 230, 240 or 400 V, all inside the two ranges of section 5.
- Postal codes give an independent check of the regions: 4,261 of 4,284 locations agree. In 21 of the other 23 the feed contradicts itself, for example a Chios location with a postal code from Achaea. The last two, both in Ampeliona, could not be confirmed.

**Dev rebuild, 2026-12-23.** The new columns were added to the existing Neon catalog, and the five days were loaded, validated and built again.

- 720 dynamic snapshots, none failed, no contract violations.
- Every charge point sums to 86,400 seconds. 2026-12-15, 2026-12-16 and 2026-12-17 are final. The first and the last day are provisional, because their outer neighbours are not loaded.
- Uptime is 89.76% to 89.86% a day, with 96.54% to 96.83% coverage. 2026-12-17 keeps its earlier 89.81% and 96.54%.
- 2026-12-17 has 11,591 transitions, 9 more than when it was built alone on 2026-12-18. The build now knows the day before.

## 8. Out of scope

- The logger, the raw bucket and production resources
- Gold, SQLMesh, `agent_ro`, metric definitions and any model
- A snapshot that is valid but contains fewer charge points than usual. `row_count` in the manifest already allows such a check later.
- The kit, `models.yaml` and scheduling
