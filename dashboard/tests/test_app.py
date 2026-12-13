"""Page rendering tests using deterministic FixtureFeed instances and an app.py smoke test.

No test touches the network.
"""

import urllib.error
from pathlib import Path

import loader
import pytest
import streamlit as st
from feeds import (
    NOW,
    REAL_NOW,
    dynamic_document,
    dynamic_zip,
    real_dynamic_zip,
    real_static_zip,
    static_zip,
)
from loader import FixtureFeed
from streamlit.testing.v1 import AppTest

APP = Path(__file__).resolve().parent.parent / "app.py"


def _run_stale(source):
    from stale_page import render

    render(source)


def _run_scorecard(source):
    from scorecard_page import render

    render(source)


def _render_stale(source):
    return AppTest.from_function(_run_stale, kwargs={"source": source}, default_timeout=30).run()


def _render_scorecard(source):
    return AppTest.from_function(
        _run_scorecard, kwargs={"source": source}, default_timeout=30
    ).run()


@pytest.fixture(autouse=True)
def _clear_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


# Stale status page


def test_stale_page_renders_exact_synthetic_shares_and_table():
    source = FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=static_zip(), fetched_at=NOW)
    app = _render_stale(source)

    assert not app.exception
    assert len(app.error) == 0

    table = app.dataframe[0].value.set_index("Operator")
    assert list(table.index) == ["PPC", "NRG"]
    assert "BLK" not in table.index
    assert table.loc["NRG", "Charge points"] == 4
    assert table.loc["NRG", "Stale share"] == pytest.approx(50.0)
    assert table.loc["PPC", "Charge points"] == 5
    assert table.loc["PPC", "Stale share"] == pytest.approx(33.3)
    assert table.loc["PPC", "Unknown"] == 2

    hero_md = next(m.value for m in app.markdown if "National stale share" in m.value)
    assert "42.9%" in hero_md
    assert "7 charge points with a readable timestamp" in hero_md
    assert "9 charge points, 2 operators" in hero_md
    assert "2026-09-19 12:00 UTC" in hero_md
    # Both synthetic operators are below the chart size floor: an info note replaces the chart.
    assert len(app.info) == 1


def test_stale_page_renders_real_fixture_and_chart():
    source = FixtureFeed(
        dynamic_zip=real_dynamic_zip(), static_zip=real_static_zip(), fetched_at=REAL_NOW
    )
    app = _render_stale(source)

    assert not app.exception
    assert len(app.error) == 0
    assert len(app.info) == 0

    hero_md = next(m.value for m in app.markdown if "National stale share" in m.value)
    assert "20.8%" in hero_md
    assert "125 charge points, 5 operators" in hero_md
    assert "2026-12-06 06:08 UTC" in hero_md

    table = app.dataframe[0].value.set_index("Operator")
    assert list(table.index) == ["PPC", "NRG", "LDL", "JLT", "WAV"]
    assert table.loc["PPC", "Stale share"] == pytest.approx(10.3)
    assert table.loc["NRG", "Stale share"] == pytest.approx(61.5)
    assert table.loc["LDL", "Stale share"] == pytest.approx(0.0)
    assert table.loc["JLT", "Stale share"] == pytest.approx(100.0)

    captions = [c.value for c in app.caption]
    assert (
        "2 unpublished locations excluded; 1 location in the live feed is missing from "
        "the registry file and is kept." in captions
    )


def test_stale_page_caption_reports_unpublished_and_unmatched_counts():
    document = dynamic_document()
    document["Locations"].append(
        {"id": "NEW-L1", "party_id": "NEW", "evses": [{"uid": "NEW-1", "status": "AVAILABLE"}]}
    )
    source = FixtureFeed(
        dynamic_zip=dynamic_zip(document),
        static_zip=static_zip(),
        fetched_at=NOW,
    )
    app = _render_stale(source)

    assert not app.exception
    captions = [c.value for c in app.caption]
    assert (
        "1 unpublished location excluded; 1 location in the live feed is missing from "
        "the registry file and is kept." in captions
    )


@pytest.mark.parametrize(
    ("source", "expected_text"),
    [
        (
            FixtureFeed(dynamic_error=urllib.error.URLError("down"), static_zip=static_zip()),
            "Could not fetch the live feed",
        ),
        (
            FixtureFeed(dynamic_zip=dynamic_zip(), static_error=urllib.error.URLError("down")),
            "Could not fetch the static registry file",
        ),
        (
            FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=b"not a zip"),
            "static registry file responded",
        ),
        (
            FixtureFeed(dynamic_zip=b"not a zip", static_zip=static_zip()),
            "snapshot could not be read",
        ),
        (
            FixtureFeed(
                dynamic_zip=dynamic_zip(),
                static_zip=static_zip([{"id": "ELSEWHERE", "publish": True}]),
            ),
            "static file",
        ),
    ],
)
def test_stale_page_error_states_show_error_and_no_figures(source, expected_text):
    app = _render_stale(source)

    assert not app.exception
    assert len(app.error) == 1
    assert expected_text in app.error[0].value
    assert len(app.dataframe) == 0
    assert not any("National stale share" in m.value for m in app.markdown)


# Operator data-quality scorecard page


def test_scorecard_page_renders_real_fixture_summary_caveat_and_table():
    source = FixtureFeed(
        dynamic_zip=real_dynamic_zip(), static_zip=real_static_zip(), fetched_at=REAL_NOW
    )
    app = _render_scorecard(source)

    assert not app.exception
    assert len(app.error) == 0
    assert app.title[0].value == "Operator data-quality scorecard"

    all_markdown = "\n".join(m.value for m in app.markdown)
    assert "data quality, not uptime" in all_markdown
    assert "no composite score" in all_markdown
    assert "hardware context" in all_markdown

    assert "All operators" in all_markdown
    assert "125 charge points, 5 operators" in all_markdown
    assert "2026-12-06 06:08 UTC" in all_markdown
    assert "20.8%" in all_markdown
    assert "0.3 h" in all_markdown
    assert "473.2 h" in all_markdown
    assert "0.36" in all_markdown
    assert "23.1%" in all_markdown
    assert "8 (4 conflicting)" in all_markdown
    assert "18.9%" in all_markdown

    captions = [c.value for c in app.caption]
    assert (
        "2 unpublished locations excluded; 1 location in the live feed is missing from "
        "the static file and is kept; 0 locations appear only in the static file." in captions
    )

    table = app.dataframe[0].value.set_index("Operator")
    assert list(table.index) == ["PPC", "NRG", "LDL", "JLT", "WAV"]
    assert list(app.dataframe[0].value.columns) == [
        "Operator",
        "Charge points",
        "DC share",
        "Stale share",
        "Median age (h)",
        "p90 age (h)",
        "Stamps / EVSE",
        "Tariff coverage",
        "Duplicate UIDs",
        "Conflicting UIDs",
        "Unknown",
        "Unmatched connectors",
    ]
    assert table.loc["PPC", "Charge points"] == 78
    assert table.loc["PPC", "DC share"] == pytest.approx(9.8)
    assert table.loc["PPC", "Duplicate UIDs"] == 8
    assert table.loc["PPC", "Conflicting UIDs"] == 4
    assert table.loc["NRG", "Tariff coverage"] == pytest.approx(92.6)
    assert table.loc["LDL", "Stamps / EVSE"] == pytest.approx(0.06)
    assert table.loc["LDL", "DC share"] == pytest.approx(66.7)
    assert table.loc["LDL", "Unmatched connectors"] == 3


def test_scorecard_page_caption_reports_static_only_locations():
    source = FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=static_zip(), fetched_at=NOW)
    app = _render_scorecard(source)

    assert not app.exception
    captions = [c.value for c in app.caption]
    assert any("1 location appears only in the static file." in c for c in captions)


@pytest.mark.parametrize(
    ("source", "expected_text"),
    [
        (
            FixtureFeed(dynamic_error=urllib.error.URLError("down"), static_zip=static_zip()),
            "Could not fetch the live feed",
        ),
        (
            FixtureFeed(dynamic_zip=dynamic_zip(), static_error=urllib.error.URLError("down")),
            "Could not fetch the static registry file",
        ),
        (
            FixtureFeed(
                dynamic_zip=dynamic_zip(),
                static_zip=static_zip([{"id": "ELSEWHERE", "publish": True}]),
            ),
            "static file",
        ),
    ],
)
def test_scorecard_page_error_states_show_error_and_no_table(source, expected_text):
    app = _render_scorecard(source)

    assert not app.exception
    assert len(app.error) == 1
    assert expected_text in app.error[0].value
    assert len(app.dataframe) == 0


# Entrypoint smoke test (st.navigation)


def test_app_entrypoint_navigation_smoke(monkeypatch):
    def fake_download(url: str, **kwargs) -> bytes:
        return static_zip() if "static.data" in url else dynamic_zip()

    monkeypatch.setattr(loader, "_download", fake_download)
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert len(app.error) == 0
    assert app.title[0].value == "How stale is Greece's live charging data?"
    assert len(app.dataframe) == 1
