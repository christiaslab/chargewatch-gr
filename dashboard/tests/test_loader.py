"""Feed loader tests: FixtureFeed, all five failure kinds, LiveFeed caching and download bounds.

No test touches the network: urllib and loader._download are replaced in memory.
"""

import http.client
import urllib.error

import loader
import pytest
import streamlit as st
from feeds import NOW, REAL_NOW, dynamic_zip, real_dynamic_zip, real_static_zip, static_zip
from loader import (
    FAILURE_MESSAGES,
    FEED_URL,
    STATIC_URL,
    USER_AGENT,
    DownloadError,
    FixtureFeed,
    LiveFeed,
    Loaded,
    ViewFailure,
    format_failure,
    load,
)
from snapshot import read_static


@pytest.fixture(autouse=True)
def _clear_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


class _ChunkedResponse:
    def __init__(
        self,
        chunks: list[bytes],
        on_read=None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._chunks = list(chunks)
        self._on_read = on_read
        self.headers = headers or {}

    def read(self, size: int = -1) -> bytes:
        if self._on_read is not None:
            self._on_read()
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def __enter__(self) -> "_ChunkedResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


# FixtureFeed: happy paths and all five failure kinds


def test_fixture_feed_loads_synthetic_feed_at_fixed_clock():
    source = FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=static_zip(), fetched_at=NOW)
    result = load(source)

    assert isinstance(result, Loaded)
    assert result.fetched_at == NOW
    assert result.measures.national.charge_points == 9
    assert result.measures.national.stale == 3
    assert result.measures.national.unknown == 2
    assert result.measures.national.stale_share == pytest.approx(3 / 7)
    assert result.measures.unpublished_locations == 1
    assert result.measures.unmatched_locations == 0
    assert result.measures.static_only_locations == 1


def test_fixture_feed_loads_real_fixture_with_exact_figures():
    source = FixtureFeed(
        dynamic_zip=real_dynamic_zip(), static_zip=real_static_zip(), fetched_at=REAL_NOW
    )
    result = load(source)

    assert isinstance(result, Loaded)
    assert result.fetched_at == REAL_NOW
    assert result.measures.national.charge_points == 125
    assert result.measures.national.stale == 26
    assert result.measures.national.stale_share == pytest.approx(0.208)
    assert [row.operator for row in result.measures.operators] == [
        "PPC",
        "NRG",
        "LDL",
        "JLT",
        "WAV",
    ]
    assert result.measures.unpublished_locations == 2
    assert result.measures.unmatched_locations == 1
    assert result.measures.static_only_locations == 0


def test_fixture_feed_returns_all_five_failure_kinds_without_raising():
    feed_fetch = load(
        FixtureFeed(
            dynamic_error=urllib.error.URLError("down"),
            static_zip=static_zip(),
        )
    )
    assert feed_fetch == ViewFailure("feed_fetch", "URLError")

    feed_deadline = load(
        FixtureFeed(
            dynamic_error=DownloadError("download exceeded deadline"),
            static_zip=static_zip(),
        )
    )
    assert feed_deadline == ViewFailure("feed_fetch", "download exceeded deadline")

    missing_dynamic = load(FixtureFeed(dynamic_zip=None, static_zip=static_zip()))
    assert missing_dynamic == ViewFailure("feed_fetch", "MissingFixture")

    static_fetch = load(
        FixtureFeed(
            dynamic_zip=dynamic_zip(),
            static_error=TimeoutError("slow"),
        )
    )
    assert static_fetch == ViewFailure("static_fetch", "TimeoutError")

    static_oversized = load(
        FixtureFeed(
            dynamic_zip=dynamic_zip(),
            static_error=DownloadError("response exceeded 10 bytes"),
        )
    )
    assert static_oversized == ViewFailure("static_fetch", "response exceeded 10 bytes")

    missing_static = load(FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=None))
    assert missing_static == ViewFailure("static_fetch", "MissingFixture")

    static_unreadable = load(FixtureFeed(dynamic_zip=dynamic_zip(), static_zip=b"not a zip"))
    assert isinstance(static_unreadable, ViewFailure)
    assert static_unreadable.kind == "static_unreadable"

    feed_unreadable = load(FixtureFeed(dynamic_zip=b"not a zip", static_zip=static_zip()))
    assert isinstance(feed_unreadable, ViewFailure)
    assert feed_unreadable.kind == "feed_unreadable"

    disjoint = load(
        FixtureFeed(
            dynamic_zip=dynamic_zip(),
            static_zip=static_zip([{"id": "ELSEWHERE", "publish": True}]),
        )
    )
    assert isinstance(disjoint, ViewFailure)
    assert disjoint.kind == "files_disjoint"


def test_format_failure_covers_every_kind_and_disjoint_names_static_file():
    expected_kinds = {
        "feed_fetch",
        "static_fetch",
        "static_unreadable",
        "feed_unreadable",
        "files_disjoint",
    }
    assert set(FAILURE_MESSAGES) == expected_kinds
    for kind in expected_kinds - {"files_disjoint"}:
        message = format_failure(ViewFailure(kind, "details-here"))
        assert "details-here" in message
    disjoint_message = format_failure(ViewFailure("files_disjoint", "no overlap"))
    assert "static file" in disjoint_message.lower()
    assert disjoint_message.lower().count("share no locations") == 1


# LiveFeed two-tier caching


def test_live_feed_caches_both_files_across_repeated_loads(monkeypatch):
    calls: list[str] = []

    def fake_download(url: str, **kwargs) -> bytes:
        calls.append(url)
        return static_zip() if url == STATIC_URL else dynamic_zip()

    monkeypatch.setattr(loader, "_download", fake_download)
    source = LiveFeed()

    first = load(source)
    second = load(source)

    assert isinstance(first, Loaded)
    assert isinstance(second, Loaded)
    assert first == second
    assert calls == [STATIC_URL, FEED_URL]


def test_snapshot_cache_invalidates_when_static_digest_changes(monkeypatch):
    calls: list[str] = []

    def fake_download(url: str, **kwargs) -> bytes:
        calls.append(url)
        return dynamic_zip()

    monkeypatch.setattr(loader, "_download", fake_download)
    static_a = read_static(static_zip())
    static_b = read_static(static_zip())

    loader._fetch_snapshot_checked(FEED_URL, static_a, "digest-a")
    loader._fetch_snapshot_checked(FEED_URL, static_a, "digest-a")
    loader._fetch_snapshot_checked(FEED_URL, static_b, "digest-b")

    assert calls == [FEED_URL, FEED_URL]


def test_live_feed_caches_static_fetch_failure_for_ten_minutes_not_in_24h_tier(monkeypatch):
    calls: list[str] = []
    should_fail = True

    def fake_download(url: str, **kwargs) -> bytes:
        calls.append(url)
        if should_fail:
            raise DownloadError("URLError")
        return static_zip()

    monkeypatch.setattr(loader, "_download", fake_download)
    source = LiveFeed()

    first = load(source)
    second = load(source)

    assert first == ViewFailure("static_fetch", "URLError")
    assert second == first
    assert calls == [STATIC_URL]

    # The 24-hour tier did not cache the failure: once the source recovers, calling it succeeds.
    should_fail = False
    parsed, digest = loader._fetch_static_ok(STATIC_URL)
    assert parsed == read_static(static_zip())
    assert len(digest) == 64
    assert calls == [STATIC_URL, STATIC_URL]


def test_live_feed_caches_static_unreadable_and_dynamic_failures(monkeypatch):
    calls: list[str] = []

    def bad_static(url: str, **kwargs) -> bytes:
        calls.append(url)
        return b"not a zip"

    monkeypatch.setattr(loader, "_download", bad_static)
    source = LiveFeed()

    first = load(source)
    second = load(source)
    assert isinstance(first, ViewFailure)
    assert first.kind == "static_unreadable"
    assert second == first
    assert calls == [STATIC_URL]

    st.cache_data.clear()
    calls.clear()

    def bad_dynamic(url: str, **kwargs) -> bytes:
        calls.append(url)
        if url == STATIC_URL:
            return static_zip()
        raise DownloadError("TimeoutError")

    monkeypatch.setattr(loader, "_download", bad_dynamic)

    first = load(source)
    second = load(source)
    assert first == ViewFailure("feed_fetch", "TimeoutError")
    assert second == first
    assert calls == [STATIC_URL, FEED_URL]


def test_live_feed_caches_feed_unreadable_failure(monkeypatch):
    calls: list[str] = []

    def bad_dynamic_body(url: str, **kwargs) -> bytes:
        calls.append(url)
        return static_zip() if url == STATIC_URL else b"not a zip"

    monkeypatch.setattr(loader, "_download", bad_dynamic_body)
    source = LiveFeed()

    first = load(source)
    second = load(source)
    assert isinstance(first, ViewFailure)
    assert first.kind == "feed_unreadable"
    assert second == first
    assert calls == [STATIC_URL, FEED_URL]


def test_live_feed_caches_disjoint_feeds_failure(monkeypatch):
    calls: list[str] = []

    def disjoint_feeds(url: str, **kwargs) -> bytes:
        calls.append(url)
        if url == STATIC_URL:
            return static_zip([{"id": "OTHER", "publish": True}])
        return dynamic_zip()

    monkeypatch.setattr(loader, "_download", disjoint_feeds)
    source = LiveFeed()

    first = load(source)
    second = load(source)
    assert isinstance(first, ViewFailure)
    assert first.kind == "files_disjoint"
    assert second == first
    assert calls == [STATIC_URL, FEED_URL]


# _download: user-agent, max bytes, wall-clock deadline, error wrapping


def test_download_streams_chunks_and_sets_user_agent(monkeypatch):
    seen_headers: dict[str, str] = {}

    def fake_urlopen(request, timeout):
        seen_headers.update(request.header_items())
        return _ChunkedResponse([b"abc", b"def"])

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    payload = loader._download("https://example.invalid/feed.zip", timeout=10.0, max_bytes=10)

    assert payload == b"abcdef"
    assert seen_headers.get("User-agent") == USER_AGENT


def test_download_enforces_max_bytes_cap(monkeypatch):
    def fake_urlopen(request, timeout):
        return _ChunkedResponse([b"a" * 6, b"b" * 6])

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(DownloadError, match="exceeded 10 bytes"):
        loader._download("https://example.invalid/feed.zip", timeout=10.0, max_bytes=10)


def test_download_rejects_oversized_content_length_without_reading(monkeypatch):
    def fail_if_read() -> None:
        pytest.fail("should not read chunks when Content-Length exceeds max_bytes")

    def fake_urlopen(request, timeout):
        return _ChunkedResponse(
            [b"a" * 6],
            on_read=fail_if_read,
            headers={"Content-Length": "100"},
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(DownloadError, match="exceeded 10 bytes"):
        loader._download("https://example.invalid/feed.zip", timeout=10.0, max_bytes=10)


def test_download_enforces_total_deadline(monkeypatch):
    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def advance() -> None:
        clock[0] += 6.0

    def fake_urlopen(request, timeout):
        return _ChunkedResponse([b"a", b"b", b"c"], on_read=advance)

    monkeypatch.setattr(loader.time, "monotonic", fake_monotonic)
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)

    with pytest.raises(DownloadError, match="deadline"):
        loader._download("https://example.invalid/feed.zip", timeout=10.0, max_bytes=100)


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("down"),
        urllib.error.HTTPError("https://example.invalid/feed.zip", 503, "Unavailable", {}, None),
        TimeoutError("timed out"),
        OSError("reset"),
        http.client.IncompleteRead(b"partial"),
    ],
)
def test_download_wraps_network_errors(monkeypatch, error):
    def fake_urlopen(request, timeout):
        raise error

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    with pytest.raises(DownloadError, match=type(error).__name__):
        loader._download("https://example.invalid/feed.zip")
