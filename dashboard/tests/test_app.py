"""The app renders from a synthetic snapshot and registry file, and shows a plain error
when either fetch fails.

The network is never touched: ``urllib.request.urlopen`` is replaced for each run.
"""

import urllib.error
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from test_stale import make_registry_zip, make_zip, registry_locations, snapshot

APP = Path(__file__).resolve().parent.parent / "app.py"


class _Response:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _serve(monkeypatch, dynamic: object, static: object) -> None:
    """Answer each feed URL with the bytes given, or raise the exception given."""

    def urlopen(request, *args, **kwargs):
        body = static if "static.data" in request.full_url else dynamic
        if isinstance(body, Exception):
            raise body
        return _Response(body)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)


@pytest.fixture(autouse=True)
def _clear_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def test_fetch_failure_shows_error_not_traceback(monkeypatch):
    _serve(monkeypatch, urllib.error.URLError("unreachable"), make_registry_zip([]))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert len(app.error) == 1
    assert "Could not fetch the live feed" in app.error[0].value
    assert len(app.dataframe) == 0


def test_unreadable_payload_shows_error(monkeypatch):
    _serve(monkeypatch, b"not a zip", make_registry_zip(registry_locations()))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert "could not be read" in app.error[0].value


def test_renders_table_and_national_share(monkeypatch):
    _serve(monkeypatch, make_zip(snapshot()), make_registry_zip(registry_locations()))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert len(app.error) == 0
    # The app measures age from the real fetch time, so only time-independent columns are
    # checked here; shares and ordering are covered against a fixed clock in test_stale.py.
    table = app.dataframe[0].value.set_index("Operator")
    assert set(table.index) == {"NRG", "PPC"}
    assert table.loc["NRG", "Charge points"] == 4
    assert table.loc["PPC", "Charge points"] == 5
    assert table.loc["PPC", "Unknown"] == 2
    hero = next(m.value for m in app.markdown if "National stale share" in m.value)
    assert "BLK" not in table.index
    assert "9 charge points" in hero
    # Both synthetic operators are below the chart's size floor: a note replaces the chart.
    assert len(app.info) == 1


def test_registry_fetch_failure_shows_error_and_no_figures(monkeypatch):
    _serve(monkeypatch, make_zip(snapshot()), urllib.error.URLError("unreachable"))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert len(app.error) == 1
    assert "Could not fetch the registry file" in app.error[0].value
    assert len(app.dataframe) == 0
    assert not any("National stale share" in m.value for m in app.markdown)
    assert len(app.info) == 0


def test_unreadable_registry_shows_error_and_no_figures(monkeypatch):
    _serve(monkeypatch, make_zip(snapshot()), b"not a zip")
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert "registry file responded" in app.error[0].value
    assert len(app.dataframe) == 0


def test_caption_reports_unpublished_and_unmatched_counts(monkeypatch):
    document = snapshot()
    document["Locations"].append(
        {"id": "NEW-L1", "party_id": "NEW", "evses": [{"uid": "NEW-1", "status": "AVAILABLE"}]}
    )
    _serve(monkeypatch, make_zip(document), make_registry_zip(registry_locations()))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    captions = [c.value for c in app.caption]
    assert (
        "1 unpublished location excluded; 1 location in the live feed is missing from "
        "the registry file and is kept." in captions
    )
