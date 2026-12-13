"""Operator data-quality scorecard page: separate measurements per operator, no composite score."""

from __future__ import annotations

import streamlit as st
from loader import FeedSource, load, require, theme_tokens
from view import (
    DATA_NOTES_URL,
    REPO_URL,
    scorecard_national_summary,
    scorecard_registry_note,
    scorecard_table_rows,
)


def render(source: FeedSource) -> None:
    """Render the operator data-quality scorecard page from ``source``."""
    tokens = theme_tokens()

    st.title("Operator data-quality scorecard")
    st.markdown(
        "Staleness and the other columns below measure **data quality, not uptime**, computed "
        "from the current national registry snapshot. Each column is a separate measurement; "
        "there is no composite score. DC share is shown beside each operator as hardware "
        "context, not a quality measure."
    )

    loaded = require(load(source))
    measures = loaded.measures
    fetched_at = loaded.fetched_at

    st.markdown(
        scorecard_national_summary(measures.national, len(measures.operators), fetched_at, tokens),
        unsafe_allow_html=True,
    )
    st.caption(
        scorecard_registry_note(
            measures.unpublished_locations,
            measures.unmatched_locations,
            measures.static_only_locations,
        )
    )

    st.subheader("All operators")
    st.dataframe(
        scorecard_table_rows(measures.operators),
        hide_index=True,
        width="stretch",
        column_config={
            "Operator": st.column_config.TextColumn(pinned=True),
            "Charge points": st.column_config.NumberColumn("Charge points", format="%d"),
            "DC share": st.column_config.NumberColumn("DC share", format="%.1f%%"),
            "Stale share": st.column_config.NumberColumn("Stale share", format="%.1f%%"),
            "Median age (h)": st.column_config.NumberColumn("Median age (h)", format="%.1f"),
            "p90 age (h)": st.column_config.NumberColumn("p90 age (h)", format="%.1f"),
            "Stamps / EVSE": st.column_config.NumberColumn("Stamps / EVSE", format="%.2f"),
            "Tariff coverage": st.column_config.NumberColumn("Tariff coverage", format="%.1f%%"),
            "Duplicate UIDs": st.column_config.NumberColumn("Duplicate UIDs", format="%d"),
            "Conflicting UIDs": st.column_config.NumberColumn("Conflicting UIDs", format="%d"),
            "Unknown": st.column_config.NumberColumn("Unknown", format="%d"),
            "Unmatched connectors": st.column_config.NumberColumn(
                "Unmatched connectors", format="%d"
            ),
        },
    )
    st.caption(
        "Largest networks first. DC share is hardware context, not a quality measure. "
        "Sort by any column by tapping its header."
    )

    with st.expander("How each column is measured"):
        st.markdown(
            f"""
- **Charge points:** published EVSEs keyed on `(location_id, evse_uid)`. Locations marked
  `publish: false` in the static file are excluded; live locations absent from the static
  file are kept.
- **DC share (context only):** share of matched connectors whose static-file `power_type` is
  `DC`. Shown as hardware context, not a quality measure. Connectors without a static match
  are left out of the denominator and counted under unmatched connectors.
- **Stale share:** share of charge points with a readable `last_updated` older than 24 hours
  at fetch time. Measures reporting freshness, not charger uptime.
- **Median age (h) and p90 age (h):** median and 90th percentile age in hours of readable
  `last_updated` timestamps.
- **Stamps / EVSE:** distinct `last_updated` instants divided by charge points with a
  readable timestamp. Near 1 means per-EVSE updates; near 0 means bulk stamping (one
  timestamp pushed across many EVSEs).
- **Tariff coverage:** share of dynamic connectors carrying a non-empty `_openapiTariffs`
  field.
- **Duplicate UIDs and Conflicting UIDs:** `evse_uid` values appearing at two or more
  published locations of the same operator, and how many of those report differing statuses
  across locations. Short UIDs shared across different operators are not counted.
- **Unknown:** charge points with a missing or unreadable `last_updated` timestamp (excluded
  from stale share, ages, and stamps per EVSE).
- **Unmatched connectors:** dynamic connectors with no usable `power_type` in the static
  file (including connectors without a usable id or with conflicting static power types).
- Background findings and caveats are in the [data notes]({DATA_NOTES_URL}).
"""
        )

    st.caption(
        "Source: Μ.Υ.Φ.Α.Η. national registry, dynamic feed, fetched live at view time and cached "
        "for ten minutes; the static file that carries the publish flag and power types is "
        f"cached for a day. Nothing is stored. Part of [ChargeWatch GR]({REPO_URL})."
    )
