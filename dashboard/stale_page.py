"""Stale-status page: per operator, the share of charge points older than one day."""

from __future__ import annotations

import streamlit as st
from loader import FeedSource, load, require, theme_tokens
from stale import MIN_CHARTED_POINTS, by_stale_share, split_by_size
from view import DATA_NOTES_URL, REPO_URL, chart_spec, hero, registry_note, table_rows


def render(source: FeedSource) -> None:
    """Render the stale-status page from ``source``."""
    tokens = theme_tokens()

    st.title("How stale is Greece's live charging data?")
    st.markdown(
        "The national registry publishes the status of every public charge point every ten "
        "minutes. This page measures how old those statuses really are, per operator, from the "
        "current snapshot. A status older than a day cannot tell a driver whether a charger "
        "is free right now."
    )

    loaded = require(load(source))
    measures = loaded.measures
    fetched_at = loaded.fetched_at
    national = measures.national
    charted, small = split_by_size(by_stale_share(measures.operators), MIN_CHARTED_POINTS)

    st.markdown(hero(national, len(measures.operators), fetched_at, tokens), unsafe_allow_html=True)
    st.caption(registry_note(measures.unpublished_locations, measures.unmatched_locations))

    st.subheader("Stale share by operator")
    if charted and national.stale_share is not None:
        st.vega_lite_chart(
            chart_spec(charted, national.stale_share, tokens), theme=None, width="stretch"
        )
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
        table_rows(measures.operators),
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
