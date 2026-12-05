# Stale-status dashboard

An optional, read-only Streamlit view that answers one question: **per operator, what
share of charge points report a status older than one day?**

It is separate from the logger. It has its own uv project (`dashboard/pyproject.toml`
and `dashboard/uv.lock`), adds nothing to the root dependency set, and does not read
from GCS, the lake or Postgres.

## What it shows

- The national stale share as the headline figure, with its denominator and snapshot time.
- Ranked horizontal bars of the stale share per operator, with a reference line at the
  national share. Operators with fewer than 20 charge points are left out of the chart,
  because a handful of chargers makes their share swing; they stay in the table.
- A table of every operator, largest network first: stale share, charge points, stale
  count, and the count whose `last_updated` is missing or unparseable ("unknown").
- A caption under the headline with two counts: unpublished locations excluded, and live
  locations missing from the registry file (kept).
- Light and dark colour tokens follow the viewer's theme; text never uses the bar colour.

A charge point is an EVSE at a location. The project's data rules apply: locations with
`publish == false` are dropped, the grain is `(location_id, evse_uid)` (the same uid at
two locations counts twice), and the operator is the location's `party_id`. A status is
stale when its `last_updated` is strictly more than 24 hours before the fetch time.
Unknown charge points are counted but left out of the share's denominator.

The dynamic feed has no `publish` field. The flag comes from the static file, which is
fetched once a day and joined to the live feed on the location `id`. A live location that
the static file does not list is kept and counted as missing in the caption. If the static
file cannot be fetched or read, the page shows an error and no figures. Nothing else from
the static file is used, and its `status` is ignored. Only a boolean `false` or the text
"false" (any case) marks a location unpublished; any other value, or no value, counts as
published. Ids are matched as text with surrounding spaces removed, and the two counts
are over distinct location ids. A static file that lists no locations, or none of the live
ones, is treated as unreadable.

## Run

From the repository root:

```sh
uv run --project dashboard streamlit run dashboard/app.py
uv run --project dashboard pytest dashboard/tests
```

The tests use in-memory synthetic snapshots and static files and never touch the network.

### Hosting

Live at <https://chargewatch-gr.streamlit.app> (Streamlit Community Cloud, redeployed on every push to `main`).

On Streamlit Community Cloud, point a new app at this repository, branch `main`, main
file `dashboard/app.py`. It installs from `dashboard/requirements.txt`, which mirrors the
runtime dependency in `pyproject.toml`.

## Data source

The dynamic feed of the Greek national access point, fetched live when the page is
viewed and cached in memory for ten minutes:

`https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip`

The static file of the same registry, which supplies `publish` per location. It is about
38 MB, changes about daily, and is cached in memory for 24 hours (only the id and flag map
is kept):

`https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.static.data.latest.json.zip`

The feeds have no stated licence. Nothing is stored: no snapshot is written to disk or
committed to this repository.

## Caveat

Freshness here is the `last_updated` value each operator reports, not an independent
measurement. Some operators bulk-stamp it with the time they pushed the file rather than
the time the status changed, so a low stale share does not prove a live feed. See
`docs/data-notes.md`, findings 1 and 2.
