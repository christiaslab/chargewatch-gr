# Glossary

Domain terms for chargewatch-gr. Code, docs and reviews use these names.

- **Dynamic feed**: the live status file, `GR.IDRO.dynamic.data.latest.json.zip`, replaced every ten minutes. It has no `publish` flag. _Avoid_: live data, status feed.
- **Static file**: the daily file, `GR.IDRO.static.data.latest.json.zip`. The only source of `publish` and `power_type`; its `status` is ignored. _Avoid_: registry (UI copy only), static feed.
- **Snapshot**: one dynamic feed file read against one static file: the published charge points and the counts the publish filter reports.
- **Publish filter**: drops every location the static file marks `publish == false`; keeps a dynamic location the static file lacks and counts it. Fails closed when no static location carries a `publish` key.
- **Unpublished location**: a dynamic location the static file marks `publish == false`.
- **Unmatched location**: a dynamic location the static file lacks; kept and counted.
- **Static-only location**: a static location the dynamic feed lacks; counted.
- **Grain**: `(location_id, evse_uid)`, never `evse_uid` alone; ids stripped.
- **Charge point**: one EVSE at one location; one row at the grain. _Avoid_: charger, EVSE alone.
- **Connector**: one plug of a charge point; carries tariff presence and `power_type`.
- **Operator**: the location's `party_id`. _Avoid_: CPO, network, brand.
- **Stale**: a charge point whose `last_updated` is more than the threshold (24 hours) older than the snapshot's fetch time. A data quality signal, not uptime.
- **Unknown**: a charge point whose `last_updated` is missing or unreadable; counted, left out of the share.
- **Slot**: the UTC ten-minute boundary a logger run belongs to; it names the raw object.
- **Raw archive**: `gs://chargewatch-raw-gr/raw/`, the files exactly as served, never changed.
