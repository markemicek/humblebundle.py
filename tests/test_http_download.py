"""Tests for chunked byte streaming in the HTTP transport.

Separate from ``test_http.py`` only to keep the download path's fakes (which
need ``stream=True`` and ``iter_content``) out of the page-content fakes.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any, cast

import pytest
import requests
from requests.exceptions import ChunkedEncodingError

from humblebundle import FetchError, RateLimitError
from humblebundle._http import HttpClient, iter_session_bytes


class StreamResponse:
    """The slice of a streaming response the transport touches."""

    def __init__(
        self,
        status_code: int = 200,
        payloads: Iterable[bytes] = (b"",),
        *,
        headers: dict[str, str] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers
        self.payloads = list(payloads)
        self.error = error
        self.closed = False
        self.chunk_sizes: list[int] = []

    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        self.chunk_sizes.append(chunk_size)
        yield from self.payloads
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed = True


class StreamSession:
    """A session whose ``get`` accepts ``stream`` and ``headers``."""

    def __init__(self, *responses: StreamResponse | BaseException) -> None:
        self.headers: dict[str, str] = {}
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, **options: Any) -> StreamResponse:
        self.calls.append({"url": url, **options})
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item

    def close(self) -> None:
        pass


def build(session: StreamSession, **options: Any) -> tuple[HttpClient, list[float]]:
    sleeps: list[float] = []
    options.setdefault("backoff", 0.5)
    client = HttpClient(session=cast(requests.Session, session), sleep=sleeps.append, **options)
    return client, sleeps


# -- HttpClient.iter_bytes -------------------------------------------------


def test_iter_bytes_yields_every_chunk_and_closes_the_response() -> None:
    response = StreamResponse(200, [b"a", b"bc"])
    session = StreamSession(response)
    client, _ = build(session, timeout=5)

    assert list(client.iter_bytes("https://cdn/x", chunk_size=8)) == [b"a", b"bc"]

    assert session.calls == [
        {
            "url": "https://cdn/x",
            "stream": True,
            "timeout": 5.0,
            "headers": None,
        }
    ]
    assert response.chunk_sizes == [8]
    assert response.closed


def test_iter_bytes_skips_empty_chunks() -> None:
    client, _ = build(StreamSession(StreamResponse(200, [b"", b"data", b""])))

    assert list(client.iter_bytes("https://cdn/x")) == [b"data"]


def test_iter_bytes_forwards_headers_and_resolves_relative_paths() -> None:
    session = StreamSession(StreamResponse(200, [b"x"]))
    client, _ = build(session)

    list(client.iter_bytes("files", headers={"Referer": "https://www.humblebundle.com"}))

    assert session.calls[0]["url"] == "https://www.humblebundle.com/files"
    assert session.calls[0]["headers"] == {"Referer": "https://www.humblebundle.com"}


def test_iter_bytes_maps_a_client_error_to_fetch_error() -> None:
    response = StreamResponse(403, [b"denied"])
    client, _ = build(StreamSession(response), retries=0)

    with pytest.raises(FetchError) as caught:
        list(client.iter_bytes("https://cdn/x"))

    assert caught.value.status_code == 403
    assert caught.value.url == "https://cdn/x"
    assert response.closed


@pytest.mark.parametrize("status", [500, 502, 503, 504, 429])
def test_iter_bytes_retries_a_transient_status(status: int) -> None:
    first = StreamResponse(status)
    second = StreamResponse(200, [b"payload"])
    client, sleeps = build(StreamSession(first, second), retries=1)

    assert list(client.iter_bytes("https://cdn/x")) == [b"payload"]

    assert first.closed
    assert sleeps == [0.5]


def test_iter_bytes_honours_retry_after() -> None:
    first = StreamResponse(503, headers={"Retry-After": "3"})
    second = StreamResponse(200, [b"ok"])
    client, sleeps = build(StreamSession(first, second), retries=1)

    assert list(client.iter_bytes("https://cdn/x")) == [b"ok"]
    assert sleeps == [3.0]


def test_iter_bytes_raises_rate_limit_when_retries_are_exhausted() -> None:
    client, _ = build(StreamSession(StreamResponse(429)), retries=0)

    with pytest.raises(RateLimitError):
        list(client.iter_bytes("https://cdn/x"))


def test_iter_bytes_retries_a_failure_to_start() -> None:
    client, sleeps = build(
        StreamSession(requests.ConnectionError("reset"), StreamResponse(200, [b"ok"])),
        retries=1,
    )

    assert list(client.iter_bytes("https://cdn/x")) == [b"ok"]
    assert sleeps == [0.5]


def test_iter_bytes_wraps_a_mid_stream_failure() -> None:
    response = StreamResponse(200, [b"half"], error=ChunkedEncodingError("cut"))
    client, _ = build(StreamSession(response), retries=0)

    with pytest.raises(FetchError, match="interrupted"):
        list(client.iter_bytes("https://cdn/x"))

    assert response.closed


def test_iter_bytes_gives_up_after_the_configured_retries() -> None:
    error = requests.ConnectionError("down")
    client, sleeps = build(StreamSession(error, error, error), retries=2)

    with pytest.raises(FetchError) as caught:
        list(client.iter_bytes("https://cdn/x"))

    assert caught.value.status_code is None
    assert sleeps == [0.5, 1.0]


# -- iter_session_bytes ----------------------------------------------------


def test_iter_session_bytes_streams_through_a_bare_session() -> None:
    response = StreamResponse(200, [b"one", b"two"], headers=None)
    session = StreamSession(response)

    assert list(iter_session_bytes(session, "https://cdn/x", timeout=4.0)) == [b"one", b"two"]
    assert session.calls == [{"url": "https://cdn/x", "stream": True, "timeout": 4.0}]


def test_iter_session_bytes_tolerates_a_response_without_headers() -> None:
    class BareResponse:
        status_code = 200

        def iter_content(self, chunk_size: int) -> Iterator[bytes]:
            return iter([b"payload"])

        def close(self) -> None:
            pass

    class BareSession:
        def get(self, url: str, **options: Any) -> BareResponse:
            return BareResponse()

    assert list(iter_session_bytes(BareSession(), "https://cdn/x")) == [b"payload"]


def test_iter_session_bytes_retries_a_transient_status() -> None:
    sleeps: list[float] = []
    first = StreamResponse(503, headers={"Retry-After": "2"})
    second = StreamResponse(200, [b"ok"])

    chunks = list(
        iter_session_bytes(
            StreamSession(first, second),
            "https://cdn/x",
            retries=1,
            sleep=sleeps.append,
        )
    )

    assert chunks == [b"ok"]
    assert sleeps == [2.0]


def test_iter_session_bytes_maps_an_error_status() -> None:
    with pytest.raises(FetchError) as caught:
        list(iter_session_bytes(StreamSession(StreamResponse(404, [b""])), "https://cdn/x"))

    assert caught.value.status_code == 404
