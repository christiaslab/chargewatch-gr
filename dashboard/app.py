"""Read-only view: per operator, the share of charge points reporting a status older than a day.

Fetches the public dynamic feed at view time. Nothing is stored and no credentials are used.
Run: uv run --project dashboard streamlit run dashboard/app.py
"""

from __future__ import annotations

import urllib.request
from datetime import UTC, datetime

import streamlit as st
from stale import (
    DEFAULT_THRESHOLD,
    SnapshotError,
    national_stale_share,
    parse_snapshot,
    stale_share_by_operator,
)

FEED_URL = (
    "https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip"
)
FETCH_TIMEOUT_SECONDS = 30
USER_AGENT = "chargewatch-dashboard"


@st.cache_data(ttl=600, show_spinner="Fetching the live snapshot...")
def fetch_snapshot(url: str = FEED_URL) -> tuple[bytes, datetime]:
    """The feed's bytes and the UTC time they were fetched. Failures are not cached."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        payload = response.read()
    return payload, datetime.now(UTC)


def _percent(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.1%}"


st.set_page_config(page_title="ChargeWatch GR: stale status", layout="wide")
st.title("Stale charge-point status by operator")
st.write(
    "Share of charge points per operator whose reported status is older than one day, "
    "from the latest snapshot of the national dynamic feed."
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
    records = parse_snapshot(payload)
except SnapshotError as exc:
    st.error(f"The feed responded, but the snapshot could not be read: {exc}.")
    st.stop()

summaries = stale_share_by_operator(records, fetched_at, DEFAULT_THRESHOLD)
national = national_stale_share(records, fetched_at, DEFAULT_THRESHOLD)

left, middle, right = st.columns(3)
left.metric("National stale share", _percent(national.share))
middle.metric("Charge points", f"{national.charge_points:,}")
right.metric("Snapshot fetched (UTC)", fetched_at.strftime("%Y-%m-%d %H:%M"))
if national.unknown:
    st.caption(
        f"{national.unknown:,} charge points have no readable last-updated time and are "
        "left out of the shares."
    )

rows = [
    {
        "Operator": s.operator,
        "Charge points": s.charge_points,
        "Stale": s.stale,
        "Stale share": None if s.share is None else round(s.share * 100, 1),
        "Unknown": s.unknown,
    }
    for s in summaries
]
chart_rows = [row for row in rows if row["Stale share"] is not None]

if chart_rows:
    st.vega_lite_chart(
        {
            "data": {"values": chart_rows},
            "mark": {"type": "bar"},
            "height": {"step": 22},
            "encoding": {
                "y": {
                    "field": "Operator",
                    "type": "nominal",
                    "sort": "-x",
                    "title": None,
                },
                "x": {
                    "field": "Stale share",
                    "type": "quantitative",
                    "title": "Stale share (%)",
                    "scale": {"domain": [0, 100]},
                },
                "tooltip": [
                    {"field": "Operator", "type": "nominal"},
                    {"field": "Stale share", "type": "quantitative", "title": "Stale share (%)"},
                    {"field": "Stale", "type": "quantitative"},
                    {"field": "Charge points", "type": "quantitative"},
                ],
            },
        },
        width="stretch",
    )

st.dataframe(
    rows,
    hide_index=True,
    width="stretch",
    column_config={
        "Stale share": st.column_config.NumberColumn("Stale share (%)", format="%.1f"),
    },
)

st.caption(
    "Source: Greek national access point dynamic feed (electrokinisi.yme.gov.gr), fetched live "
    "at view time and cached for ten minutes; nothing is stored. Freshness is the last-updated "
    "time each operator reports, which some operators stamp in bulk."
)
