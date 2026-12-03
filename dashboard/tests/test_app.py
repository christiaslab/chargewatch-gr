"""The app renders from a synthetic snapshot and shows a plain error when the fetch fails.

The network is never touched: ``urllib.request.urlopen`` is replaced for each run.
"""

import urllib.error
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from test_stale import make_zip, snapshot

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


@pytest.fixture(autouse=True)
def _clear_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def test_fetch_failure_shows_error_not_traceback(monkeypatch):
    def refuse(*args, **kwargs):
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr("urllib.request.urlopen", refuse)
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert len(app.error) == 1
    assert "Could not fetch the live feed" in app.error[0].value
    assert len(app.dataframe) == 0


def test_unreadable_payload_shows_error(monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Response(b"not a zip"))
    app = AppTest.from_file(str(APP), default_timeout=30).run()

    assert not app.exception
    assert "could not be read" in app.error[0].value


def test_renders_table_and_national_share(monkeypatch):
    payload = make_zip(snapshot())
    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: _Response(payload))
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
    assert "9 charge points" in hero
    # Both synthetic operators are below the chart's size floor: a note replaces the chart.
    assert len(app.info) == 1
