"""Read-only dashboard entrypoint: stale status and operator data-quality scorecard.

Fetches the public dynamic feed at view time, and the static file once a day for its publish
flags and connector power types. Nothing is stored and no credentials are used.
Run: uv run --project dashboard streamlit run dashboard/app.py
"""

from __future__ import annotations

import streamlit as st
from loader import LiveFeed
from scorecard_page import render as render_scorecard
from stale_page import render as render_stale

st.set_page_config(page_title="ChargeWatch GR", layout="centered")

source = LiveFeed()


def _stale() -> None:
    render_stale(source)


def _scorecard() -> None:
    render_scorecard(source)


pg = st.navigation(
    [
        st.Page(_stale, title="Stale status", url_path="stale", default=True),
        st.Page(_scorecard, title="Operator scorecard", url_path="scorecard"),
    ]
)
pg.run()
