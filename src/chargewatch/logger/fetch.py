"""Fetch one feed file. Bytes in, bytes out — nothing is inspected."""

import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx


class FetchDeadlineExceeded(httpx.TimeoutException):
    """The whole fetch took longer than its total deadline."""


@dataclass(frozen=True)
class FetchResult:
    body: bytes
    etag: str
    last_modified: str
    status: int

    @property
    def ok(self) -> bool:
        return self.status == 200 and len(self.body) > 0


def fetch(
    url: str,
    timeout: float,
    *,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> FetchResult:
    """GET `url`. Follows redirects, sends no conditional headers (a 304 would be a gap
    in the archive).

    `timeout` bounds each phase (connect, each read) and also the whole fetch: the
    deadline is checked as the body streams in, so a slow trickle that never trips a
    single phase still ends. A run therefore takes at most about twice `timeout`, which
    keeps it inside the Cloud Run and Scheduler deadlines.

    Transport errors (timeout, connection refused, ...) and `FetchDeadlineExceeded`
    propagate as `httpx.HTTPError`; a non-200 status is returned, not raised.
    """
    deadline = clock() + timeout
    with (
        httpx.Client(timeout=timeout, follow_redirects=True, transport=transport) as client,
        client.stream("GET", url) as response,
    ):
        chunks: list[bytes] = []
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            if clock() > deadline:
                raise FetchDeadlineExceeded(
                    f"fetch exceeded its total deadline of {timeout:g} s",
                    request=response.request,
                )
    return FetchResult(
        body=b"".join(chunks),
        etag=response.headers.get("etag", ""),
        last_modified=response.headers.get("last-modified", ""),
        status=response.status_code,
    )
