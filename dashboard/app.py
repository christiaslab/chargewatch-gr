"""Read-only view: per operator, the share of charge points reporting a status older than a day.

Fetches the public dynamic feed at view time, and the static file once a day for its publish
flags. Nothing is stored and no credentials are used.
Run: uv run --project dashboard streamlit run dashboard/app.py
"""

from __future__ import annotations

import urllib.request
from datetime import UTC, datetime

import streamlit as st
from stale import (
    DEFAULT_THRESHOLD,
    MIN_CHARTED_POINTS,
    SnapshotError,
    national_stale_share,
    parse_registry,
    parse_snapshot,
    split_by_size,
    stale_share_by_operator,
)
from view import DATA_NOTES_URL, REPO_URL, TOKENS, chart_spec, hero, registry_note, table_rows

FEED_URL = (
    "https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip"
)
REGISTRY_URL = (
    "https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.static.data.latest.json.zip"
)
FETCH_TIMEOUT_SECONDS = 30
USER_AGENT = "chargewatch-dashboard"


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        return response.read()


@st.cache_data(ttl=600, show_spinner="Fetching the live snapshot...")
def fetch_snapshot(url: str = FEED_URL) -> tuple[bytes, datetime]:
    """The feed's bytes and the UTC time they were fetched. Failures are not cached."""
    return _download(url), datetime.now(UTC)


@st.cache_data(ttl=86400, show_spinner="Fetching the registry file...")
def fetch_registry(url: str = REGISTRY_URL) -> dict[str, bool]:
    """Location id to publish flag from the static file, which changes about daily.

    The parsed map is cached, not the 38 MB archive. Failures are not cached."""
    return parse_registry(_download(url))


def theme_tokens() -> dict[str, str]:
    """The viewer's light or dark token set; light until the browser reports its theme."""
    theme = getattr(st.context, "theme", None)
    mode = getattr(theme, "type", None)
    return TOKENS["dark" if mode == "dark" else "light"]


st.set_page_config(page_title="ChargeWatch GR: stale status", layout="centered")
tokens = theme_tokens()

st.title("How stale is Greece's live charging data?")
st.markdown(
    "The national registry publishes the status of every public charge point every ten "
    "minutes. This page measures how old those statuses really are, per operator, from the "
    "current snapshot. A status older than a day cannot tell a driver whether a charger "
    "is free right now."
)

try:
    payload, fetched_at = fetch_snapshot()
except Exception as exc:  # any network failure is shown to the viewer, never raised
    st.error(
        f"Could not fetch the live feed ({type(exc).__name__}). "
        "The source may be unavailable; try again later."
    )
    st.stop()

try:
    registry = fetch_registry()
except SnapshotError as exc:
    st.error(f"The registry file responded, but could not be read: {exc}. No figures are shown.")
    st.stop()
except Exception as exc:  # the publish flag lives only here, so without it nothing is shown
    st.error(
        f"Could not fetch the registry file ({type(exc).__name__}). "
        "Without its publish flags no figures are shown; try again later."
    )
    st.stop()

try:
    parsed = parse_snapshot(payload, registry)
except SnapshotError as exc:
    st.error(f"The feed responded, but the snapshot could not be read: {exc}.")
    st.stop()

records = parsed.points
summaries = stale_share_by_operator(records, fetched_at, DEFAULT_THRESHOLD)
national = national_stale_share(records, fetched_at, DEFAULT_THRESHOLD)
charted, small = split_by_size(summaries, MIN_CHARTED_POINTS)

st.markdown(hero(national, len(summaries), fetched_at, tokens), unsafe_allow_html=True)
st.caption(registry_note(parsed.unpublished_locations, parsed.unmatched_locations))

st.subheader("Stale share by operator")
if charted and national.share is not None:
    st.vega_lite_chart(chart_spec(charted, national.share, tokens), theme=None, width="stretch")
    st.caption(
        f"Operators with at least {MIN_CHARTED_POINTS} charge points, by OCPI party ID. "
        "The vertical line is the national share."
        + (
            f" {len(small)} smaller operators are listed in the table only: with a handful "
            "of chargers, one stale record swings their share."
            if small
            else ""
        )
    )
else:
    st.info("No operator has enough charge points with a readable timestamp to chart.")

st.subheader("All operators")
st.dataframe(
    table_rows(summaries),
    hide_index=True,
    width="stretch",
    column_config={
        "Operator": st.column_config.TextColumn(pinned=True),
        "Stale share": st.column_config.ProgressColumn(
            "Stale share",
            format="%.0f%%",
            min_value=0,
            max_value=100,
            color=tokens["bar"],
        ),
        "Charge points": st.column_config.NumberColumn("Points", format="%d"),
    },
)
st.caption("Largest networks first. Sort by any column by tapping its header.")

with st.expander("How this is measured"):
    st.markdown(
        f"""
- **Charge point:** one EVSE at one location, keyed on `(location_id, evse_uid)`. The same
  uid at two locations counts twice, because the registry lists both.
- **Stale:** the EVSE's `last_updated` is more than 24 hours before the snapshot was fetched.
- **Unknown:** `last_updated` is missing or unreadable. These are counted but left out of
  the share. {national.unknown:,} charge points are unknown in this snapshot.
- Locations the registry's static file marks `publish: false` are excluded. The live feed
  has no such flag, so locations are matched by id; one the static file lacks is kept.
- Freshness is what each operator reports. Some operators stamp every record with the time
  they pushed the file, so a low share does not prove a live feed
  ([data notes]({DATA_NOTES_URL}), findings 1 and 2).
"""
    )

st.caption(
    "Source: Μ.Υ.Φ.Α.Η. national registry, dynamic feed, fetched live at view time and cached "
    "for ten minutes; the static file that carries the publish flag is cached for a day. "
    f"Nothing is stored. Part of [ChargeWatch GR]({REPO_URL})."
)
