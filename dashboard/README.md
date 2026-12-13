# ChargeWatch GR dashboard

An optional, read-only Streamlit app with two pages wired through `st.navigation`:

1. **Stale status** (default, `stale_page.py`): per operator, what share of charge points
   report a status older than one day?
2. **Operator scorecard** (`scorecard_page.py`): per operator, separate data-quality
   measurements over the same live snapshot, with no composite score and with DC share
   shown beside each operator as hardware context.

It is separate from the logger. It has its own uv project (`dashboard/pyproject.toml`
and `dashboard/uv.lock`), adds nothing to the root dependency set, and does not read
from GCS, the lake or Postgres.

## What it shows

### Stale status (`stale_page.py`)

- The national stale share as the headline figure, with its denominator and snapshot time.
- Ranked horizontal bars of the stale share per operator, with a reference line at the
  national share. Operators with fewer than 20 charge points are left out of the chart,
  because a handful of chargers makes their share swing; they stay in the table. Bar order
  is preserved from `stale.by_stale_share` (`sort: None` in Vega-Lite), so ties break by
  larger network and then by operator name.
- A table of every operator, largest network first: stale share, charge points, stale
  count, and the count whose `last_updated` is missing or unparseable ("unknown").
- A caption under the headline with two counts: unpublished locations excluded, and live
  locations missing from the registry file (kept).

### Operator scorecard (`scorecard_page.py`)

- States clearly that staleness and the other columns measure **data quality, not uptime**,
  that each column is a separate measurement with no composite score, and that DC share is
  hardware context, not a quality measure.
- An `All operators` national summary strip showing stale share (>24h), median and p90 age,
  stamps per EVSE, tariff coverage, duplicate and conflicting UIDs, and DC share.
- A caption reporting all three location-join counts: unpublished locations excluded, live
  locations missing from the static file (kept), and locations appearing only in the static
  file.
- A sortable operator table, largest network first, with `Operator`, `Charge points`,
  `DC share`, `Stale share`, `Median age (h)`, `p90 age (h)`, `Stamps / EVSE`,
  `Tariff coverage`, `Duplicate UIDs`, `Conflicting UIDs`, `Unknown`, and
  `Unmatched connectors`.
- Light and dark colour tokens follow the viewer's theme; text never uses the bar colour.

## Data rules and loader

A charge point is an EVSE at a location. The project's data rules apply: locations with
`publish == false` are dropped, the grain is `(location_id, evse_uid)` (the same uid at
two locations counts twice), and the operator is the location's `party_id`. A status is
stale when its `last_updated` is strictly more than 24 hours before the fetch time.
Unknown charge points are counted but left out of the share's denominator.

The feed-reading rules live in one module, `snapshot.py`, behind two calls that follow the
two cache lifetimes: `read_static(static_zip)` reads the static file (about daily) into an
opaque, picklable `StaticFile`, and `read_snapshot(dynamic_zip, static)` reads one dynamic
feed file against it into a `Snapshot` (the published charge points and the location
counts). When the live feed and the static file share no location id, `read_snapshot`
raises `DisjointFeedsError(SnapshotError)`. `measures.py` and `stale.py` only measure and
arrange; neither reads a feed. The reasons are in decision 27 of `docs/decisions.md`, the
terms in `GLOSSARY.md`.

### Feed loader and caching (`loader.py`)

Both pages read through a `FeedSource` seam:

- `LiveFeed` fetches the public dynamic and static archives with a 30-second total
  wall-clock deadline and a 25 MB download cap (`DownloadError` on timeout, size overflow,
  or network failure).
- Valid static parses are cached for 24 hours together with their SHA-256 digest. Snapshots
  are cached for 10 minutes keyed on `(feed_url, static_digest)`, so a refreshed static
  file invalidates the snapshot cache immediately.
- Failures are converted into `ViewFailure` values across five kinds (`feed_fetch`,
  `static_fetch`, `static_unreadable`, `feed_unreadable`, `files_disjoint`) and cached for
  10 minutes. Static failures are never stuck in the 24-hour cache. When the two files share
  no location id, the viewer message explicitly names the static file.
- `FixtureFeed` serves in-memory zip bytes with a fixed UTC clock and no cache for
  deterministic page and loader tests.

The dynamic feed has no `publish` field. The flag comes from the static file, which is
fetched once a day and joined to the live feed on the location `id`. A live location that
the static file does not list is kept and counted as missing in the caption; a static
location the live feed does not list is counted and shown on the scorecard page. If the
static file cannot be fetched or read, the page shows an error and no figures. The static
file supplies `publish` and `power_type` only, and its `status` is ignored. Only a boolean
`false` or the text "false" (any case) marks a location unpublished; any other value, or no
value, counts as published, and one unpublished entry wins over any number of published
ones. The filter fails closed: a static file in which no location carries a `publish` key
is an error, not a file where everything is published. Location id, `uid` and connector id
are matched as text with surrounding spaces removed; a location with no usable id and an
EVSE with no usable `uid` are dropped, and the counts are over distinct location ids. A
static file that lists no locations, or none of the live ones, is treated as an error.

## Operator measures (`measures.py`)

Pure functions. `measure(snapshot, now)` takes one `Snapshot` and the fetch time, and
returns `Measures`: one `OperatorMeasures` row per operator (`party_id` only, largest
network first), a national row named `All operators` computed by the same code over all
points, and the unpublished, unmatched and static-only location counts. Both pages read
their figures from it. The publish filter and the `(location_id, evse_uid)` grain are those
of `snapshot.py`. Each column is its own measurement; there is no composite score.
`stale.py` only orders the operators by stale share for the chart and splits off the small
ones.

The national stale share is total stale over total known, not a mean of the operators'
shares. Its median, p90 and distinct stamps run over all points, and a duplicate uid is
keyed by `(operator, uid)`, so the same uid at two operators is not a national duplicate.

- **Freshness:** stale share over 24 hours, with median and p90 age in hours. A missing or
  unreadable `last_updated` is counted as unknown and left out of the share and the ages.
- **Bulk stamping:** distinct `last_updated` values over charge points with a readable one.
  Near 1 means per-EVSE stamps; near 0 means one stamp for many EVSEs (finding 2).
- **Tariff coverage:** share of dynamic connectors whose `_openapiTariffs` is non-empty.
- **Duplicate uids:** uids at two or more published locations of the same operator, and
  how many of those report a different dynamic status across them (finding 4). A uid shared
  across operators is a collision of short ids and does not count.
- **DC share, context only:** `power_type` from the static file, joined on
  `(location_id, evse_uid, connector id)`. Connectors the static file does not match are
  counted as unmatched and left out of the share, never guessed. A connector with no usable
  id is kept and counts as unmatched. Read the other columns against it (finding 5); it is
  not a quality measure.

## Run

From the repository root:

```sh
uv run --project dashboard streamlit run dashboard/app.py
uv run --project dashboard pytest dashboard/tests
```

The data-rule tests (`test_snapshot.py`) and the stale-page order tests use in-memory
synthetic feeds built in `tests/feeds.py`; the measures tests, real-fixture data-rule
tests, loader tests (`test_loader.py`) and deterministic page tests (`test_app.py`) use
synthetic feeds and the small fixture trimmed from one real capture
(`tests/fixtures/SOURCE.md`). No test touches the network.

### Hosting

Live at <https://chargewatch-gr.streamlit.app> (Streamlit Community Cloud, redeployed on every push to `main`).

On Streamlit Community Cloud, point a new app at this repository, branch `main`, main
file `dashboard/app.py`. It installs from `dashboard/requirements.txt`, which mirrors the
runtime dependency in `pyproject.toml`.

## Data source

The dynamic feed of the Greek national access point, fetched live when the page is
viewed and cached in memory for ten minutes:

`https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip`

The static file of the same registry, which supplies `publish` per location and
`power_type` per connector. Its uncompressed JSON is about 38 MB, changes about daily, and
is cached in memory for 24 hours (only the read result is kept: the location ids, the
unpublished ids and the power types by connector, never the archive):

`https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.static.data.latest.json.zip`

The feeds have no stated licence. Nothing is stored: the page writes no snapshot to disk,
and the repository holds only the trimmed test fixture, 32 locations from one capture.

## Caveat

Freshness here is the `last_updated` value each operator reports, not an independent
measurement. Some operators bulk-stamp it with the time they pushed the file rather than
the time the status changed, so a low stale share does not prove a live feed. See
`docs/data-notes.md`, findings 1 and 2.
