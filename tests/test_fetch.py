"""The fetch's total deadline: a body that trickles in under every per-phase timeout
must still end, as a timeout the service turns into a 502."""

from collections.abc import Iterator

import httpx
import pytest

from chargewatch.logger.fetch import FetchDeadlineExceeded, fetch

URL = "https://feed.test/dynamic.json.zip"


class FakeClock:
    """Advances by `step` seconds on every reading, so each streamed chunk costs time."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def chunked(*parts: bytes) -> httpx.MockTransport:
    def body() -> Iterator[bytes]:
        yield from parts

    return httpx.MockTransport(lambda request: httpx.Response(200, content=body()))


def test_streamed_body_within_deadline_is_joined():
    result = fetch(URL, 45, transport=chunked(b"PK", b"\x03\x04", b"rest"), clock=FakeClock(1))

    assert result.ok
    assert result.body == b"PK\x03\x04rest"


def test_trickle_past_total_deadline_raises_a_timeout():
    transport = chunked(*([b"x"] * 10))

    with pytest.raises(FetchDeadlineExceeded) as raised:
        fetch(URL, 45, transport=transport, clock=FakeClock(10))

    assert isinstance(raised.value, httpx.TimeoutException)
    assert "total deadline of 45 s" in str(raised.value)
