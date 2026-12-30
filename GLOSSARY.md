# Glossary

Domain terms for chargewatch-gr. Code, docs and reviews use these names.

- **Dynamic feed**: the live status file, `GR.IDRO.dynamic.data.latest.json.zip`, replaced every ten minutes. It has no `publish` flag. _Avoid_: live data, status feed.
- **Static file**: the daily file, `GR.IDRO.static.data.latest.json.zip`. The only source of `publish` and `power_type`; its `status` is ignored. _Avoid_: registry (UI copy only), static feed.
- **Raw snapshot**: one immutable `.json.zip` file captured for a single UTC slot under `raw/<feed>/dt=YYYY-MM-DD/`.
- **Snapshot (dashboard)**: one dynamic feed file read against one static file in `dashboard/snapshot.py`: the published charge points and the counts the publish filter reports.
- **Publish filter**: drops every location the static file marks `publish == false`; keeps a dynamic location the static file lacks and counts it. Fails closed when no static location carries a `publish` key.
- **Unpublished location**: a dynamic location the static file marks `publish == false`.
- **Unmatched location**: a dynamic location the static file lacks; kept and counted.
- **Static-only location**: a static location the dynamic feed lacks; counted.
- **Grain**: `(location_id, evse_uid)`, never `evse_uid` alone; ids stripped. In Bronze daily tables the time-series grain is `(slot_utc, location_id, evse_uid)`.
- **Charge point**: one EVSE at one location; one row at the grain. _Avoid_: charger, EVSE alone (note: Bronze table names `bronze.dynamic_evse_snapshots` and `bronze.static_evse_snapshots` preserve the OCPI field name `evse` in SQL).
- **Connector**: one plug of a charge point; carries tariff presence and `power_type`.
- **Operator**: the location's `party_id`. _Avoid_: CPO, network, brand.
- **Stale**: a charge point whose `last_updated` is more than the threshold (24 hours) older than the snapshot's fetch time. A data quality signal, not reported uptime.
- **Unknown**: a charge point whose `last_updated` is missing or unreadable; counted, left out of the share.
- **Slot**: the UTC ten-minute boundary a logger run belongs to; it names the raw object.
- **Raw archive**: `gs://chargewatch-raw-gr/raw/`, the files exactly as served, never changed.
- **Source object**: canonical relative object path inside the raw bucket (`raw/<feed>/dt=YYYY-MM-DD/YYYYMMDDTHHMMZ.json.zip`).
- **Bronze**: daily structured Parquet tables in DuckLake (`bronze.dynamic_evse_snapshots`, `bronze.static_evse_snapshots`, `bronze.static_locations`, `bronze.ingest_manifest`), recomputable from the raw archive and feeding M3 contracts and Silver transitions.
- **Quarantine**: daily DuckLake tables (`quarantine.unmatched_charge_points`, `quarantine.contract_violations`, `quarantine.validation_runs`) recording outer-join orphans, Tier 2 contract defects, and per-day M3 validation summaries without dropping records silently.
- **Ingest manifest**: `bronze.ingest_manifest`, recording one row per loaded `(feed, slot_utc)` source object with row, duplicate, and dropped-key counts for idempotency, and whether the file passed the raw contract.
- **Bronze revision**: a digest of a day's ingest manifest. A validation holds only for the revision it checked.
- **Silver**: daily DuckLake tables (`silver.evse_status_intervals`, `silver.dim_charge_points`, `silver.silver_runs`) built from validated Bronze: status intervals, cleaned charge-point dimensions, and one run summary per day.
- **Status interval**: an unbroken run of one status for one charge point, clipped to the UTC day. Time without observations is its own interval, never counted as up or down.
- **Archive gap**, **EVSE absent**: the two causes of time without observations. The snapshot is missing or broken, or the snapshot exists and the charge point is not in it.
- **Final day**: a Silver day that nothing still to be loaded can change: it and its two neighbours are loaded in full and validated.
- **Gold**: three Postgres tables built from Silver, `gold.daily_evse_uptime` (one row per charge point and day), `gold.dim_charge_points` (the latest charge points) and `gold.days` (the days it holds), and the views over them. The only layer readers reach, through the role `agent_ro`.
- **Reported uptime**: the time a charge point reports a working status, divided by the time it reports a working or a broken one (`OUTOFORDER`, `INOPERATIVE`, `BLOCKED`). It is what the operator reports, not a test of the charger, and always comes with coverage and the stale share beside it. _Avoid_: bare "uptime" in public texts.
- **Coverage**: the share of the day for which a charge point reports a working or a broken status.
