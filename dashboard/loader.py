"""Feed loading seam, two-tier Streamlit caching, and plain-English failure handling.

``LiveFeed`` fetches the public registry feeds with bounded download size and total deadline:
valid static parses cache for 24 hours, snapshots cache for 10 minutes keyed on
``(feed_url, static_digest)``, and failures cache for 10 minutes as values so a broken source
is not hammered on every viewer reload. ``FixtureFeed`` serves in-memory bytes with a fixed
clock and no cache for deterministic tests.
"""

from __future__ import annotations

import hashlib
import http.client
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, Protocol

import streamlit as st
from measures import Measures, measure
from snapshot import (
    DisjointFeedsError,
    Snapshot,
    SnapshotError,
    StaticFile,
    read_snapshot,
    read_static,
)
from view import TOKENS

FEED_URL = (
    "https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.dynamic.data.latest.json.zip"
)
STATIC_URL = (
    "https://electrokinisi.yme.gov.gr/public/static_files/GR.IDRO.static.data.latest.json.zip"
)
FETCH_TIMEOUT_SECONDS = 30.0
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
USER_AGENT = "chargewatch-dashboard"
STATIC_TTL_SECONDS = 86400
DYNAMIC_TTL_SECONDS = 600
_CHUNK_BYTES = 65536


class DownloadError(RuntimeError):
    """A feed download failed, exceeded the total deadline, or exceeded the size cap."""


def _content_length_exceeds(response: object, max_bytes: int) -> bool:
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return False
    raw_length = getter("Content-Length")
    if raw_length is None:
        return False
    try:
        length = int(str(raw_length).strip())
    except ValueError:
        return False
    return length > max_bytes


def _set_socket_timeout(response: object, remaining: float) -> None:
    fp = getattr(response, "fp", None)
    raw = getattr(fp, "raw", None)
    sock = getattr(raw, "_sock", None)
    setter = getattr(sock, "settimeout", None)
    if callable(setter):
        setter(max(0.001, remaining))


def _fetch_error_detail(exc: Exception) -> str:
    if isinstance(exc, DownloadError):
        return str(exc) or type(exc).__name__
    return type(exc).__name__


def _download(
    url: str,
    *,
    timeout: float = FETCH_TIMEOUT_SECONDS,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> bytes:
    """Download ``url`` in chunks, bounding total wall-clock time and total size."""
    deadline = time.monotonic() + timeout
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    chunks: list[bytes] = []
    total = 0
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if _content_length_exceeds(response, max_bytes):
                raise DownloadError(f"response exceeded {max_bytes} bytes")
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DownloadError("download exceeded deadline")
                _set_socket_timeout(response, remaining)
                chunk = response.read(_CHUNK_BYTES)
                if time.monotonic() > deadline:
                    raise DownloadError("download exceeded deadline")
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise DownloadError(f"response exceeded {max_bytes} bytes")
                chunks.append(chunk)
    except DownloadError:
        raise
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise DownloadError(type(exc).__name__) from exc
    return b"".join(chunks)


FailureKind = Literal[
    "feed_fetch",
    "static_fetch",
    "static_unreadable",
    "feed_unreadable",
    "files_disjoint",
]


@dataclass(frozen=True)
class ViewFailure:
    """A fetch or read error turned into a value so pages never raise on bad feeds."""

    kind: FailureKind
    detail: str


@dataclass(frozen=True)
class Loaded:
    """The measured snapshot and its UTC fetch time, ready for a page to render."""

    measures: Measures
    fetched_at: datetime


class FeedSource(Protocol):
    """Seam between pages and where the two feed files come from."""

    def static(self) -> tuple[StaticFile, str] | ViewFailure: ...

    def snapshot(
        self, static: StaticFile, static_digest: str
    ) -> tuple[Snapshot, datetime] | ViewFailure: ...


@st.cache_data(ttl=STATIC_TTL_SECONDS, show_spinner="Fetching the registry file...")
def _fetch_static_ok(url: str) -> tuple[StaticFile, str]:
    """Download and parse the static file. Raises on failure so failures are not cached 24h."""
    raw = _download(url)
    digest = hashlib.sha256(raw).hexdigest()
    return read_static(raw), digest


@st.cache_data(ttl=DYNAMIC_TTL_SECONDS, show_spinner=False)
def _fetch_static_checked(url: str) -> tuple[StaticFile, str] | ViewFailure:
    """Return the parsed static file and digest, or a failure cached for ten minutes."""
    try:
        return _fetch_static_ok(url)
    except SnapshotError as exc:
        return ViewFailure("static_unreadable", str(exc))
    except DownloadError as exc:
        return ViewFailure("static_fetch", _fetch_error_detail(exc))
    except Exception as exc:
        return ViewFailure("static_fetch", type(exc).__name__)


@st.cache_data(ttl=DYNAMIC_TTL_SECONDS, show_spinner="Fetching the live snapshot...")
def _fetch_snapshot_checked(
    url: str, _static: StaticFile, static_digest: str
) -> tuple[Snapshot, datetime] | ViewFailure:
    """Download and parse the live feed against ``_static``, keyed on ``(url, static_digest)``."""
    del static_digest  # part of the Streamlit cache key
    try:
        payload = _download(url)
    except DownloadError as exc:
        return ViewFailure("feed_fetch", _fetch_error_detail(exc))
    except Exception as exc:
        return ViewFailure("feed_fetch", type(exc).__name__)
    try:
        snap = read_snapshot(payload, _static)
    except DisjointFeedsError as exc:
        return ViewFailure("files_disjoint", str(exc))
    except SnapshotError as exc:
        return ViewFailure("feed_unreadable", str(exc))
    return snap, datetime.now(UTC)


@dataclass(frozen=True)
class LiveFeed:
    """Production feed source backed by the national registry URLs and Streamlit caching."""

    feed_url: str = FEED_URL
    static_url: str = STATIC_URL

    def static(self) -> tuple[StaticFile, str] | ViewFailure:
        return _fetch_static_checked(self.static_url)

    def snapshot(
        self, static: StaticFile, static_digest: str
    ) -> tuple[Snapshot, datetime] | ViewFailure:
        return _fetch_snapshot_checked(self.feed_url, static, static_digest)


@dataclass(frozen=True)
class FixtureFeed:
    """In-memory feed source for deterministic tests. Pure: no network, no Streamlit cache."""

    dynamic_zip: bytes | None = None
    static_zip: bytes | None = None
    fetched_at: datetime = field(default_factory=lambda: datetime(2026, 9, 19, 12, 0, tzinfo=UTC))
    dynamic_error: Exception | None = None
    static_error: Exception | None = None

    def static(self) -> tuple[StaticFile, str] | ViewFailure:
        if self.static_error is not None:
            return ViewFailure("static_fetch", _fetch_error_detail(self.static_error))
        if self.static_zip is None:
            return ViewFailure("static_fetch", "MissingFixture")
        try:
            parsed = read_static(self.static_zip)
        except SnapshotError as exc:
            return ViewFailure("static_unreadable", str(exc))
        digest = hashlib.sha256(self.static_zip).hexdigest()
        return parsed, digest

    def snapshot(
        self, static: StaticFile, static_digest: str
    ) -> tuple[Snapshot, datetime] | ViewFailure:
        del static_digest
        if self.dynamic_error is not None:
            return ViewFailure("feed_fetch", _fetch_error_detail(self.dynamic_error))
        if self.dynamic_zip is None:
            return ViewFailure("feed_fetch", "MissingFixture")
        try:
            snap = read_snapshot(self.dynamic_zip, static)
        except DisjointFeedsError as exc:
            return ViewFailure("files_disjoint", str(exc))
        except SnapshotError as exc:
            return ViewFailure("feed_unreadable", str(exc))
        return snap, self.fetched_at


def load(source: FeedSource) -> Loaded | ViewFailure:
    """Fetch and measure one snapshot from ``source``. Never raises on feed or read errors."""
    static_result = source.static()
    if isinstance(static_result, ViewFailure):
        return static_result
    static, static_digest = static_result
    snap_result = source.snapshot(static, static_digest)
    if isinstance(snap_result, ViewFailure):
        return snap_result
    snap, fetched_at = snap_result
    return Loaded(measures=measure(snap, fetched_at), fetched_at=fetched_at)


FAILURE_MESSAGES: dict[FailureKind, str] = {
    "feed_fetch": (
        "Could not fetch the live feed ({detail}). The source may be unavailable; try again later."
    ),
    "static_fetch": (
        "Could not fetch the static registry file ({detail}). "
        "Without its publish flags no figures are shown; try again later."
    ),
    "static_unreadable": (
        "The static registry file responded, but could not be read: {detail}. No figures are shown."
    ),
    "feed_unreadable": "The feed responded, but the snapshot could not be read: {detail}.",
    "files_disjoint": (
        "The live feed and the static file share no locations. "
        "Wait for the next refresh or try again later."
    ),
}


def format_failure(failure: ViewFailure) -> str:
    """Plain-English error message for a ``ViewFailure``."""
    return FAILURE_MESSAGES[failure.kind].format(detail=failure.detail)


def require(result: Loaded | ViewFailure) -> Loaded:
    """Return ``result`` or show its error and stop the Streamlit run."""
    if isinstance(result, ViewFailure):
        st.error(format_failure(result))
        st.stop()
    return result


def theme_tokens() -> dict[str, str]:
    """The viewer's light or dark token set; light until the browser reports its theme."""
    theme = getattr(st.context, "theme", None)
    mode = getattr(theme, "type", None)
    return TOKENS["dark" if mode == "dark" else "light"]
