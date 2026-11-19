"""Tests for the HTTP transport (no real sockets involved)."""

from __future__ import annotations

import pytest
import requests

from humblebundle import FetchError, RateLimitError
from humblebundle._http import DEFAULT_USER_AGENT, HttpClient


class FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "body", headers=None) -> None:
        self.status_code = status_code
        self.text = text
        self.headers = dict(headers or {})


class FakeSession:
    def __init__(self, *responses: object) -> None:
        self.headers: dict[str, str] = {}
        self.responses = list(responses)
        self.calls: list[tuple[str, float]] = []
        self.closed = False

    def get(self, url: str, timeout: float | None = None) -> FakeResponse:
        self.calls.append((url, timeout))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        assert isinstance(item, FakeResponse)
        return item

    def close(self) -> None:
        self.closed = True


def build_client(session: FakeSession, **options) -> tuple[HttpClient, list[float]]:
    sleeps: list[float] = []
    options.setdefault("backoff", 0.5)
    client = HttpClient(session=session, sleep=sleeps.append, **options)
    return client, sleeps


def test_absolute_resolves_relative_and_absolute_paths() -> None:
    client, _ = build_client(FakeSession())

    assert client.absolute("games") == "https://www.humblebundle.com/games"
    assert client.absolute("/games/x") == "https://www.humblebundle.com/games/x"
    assert client.absolute("https://example.com/x") == "https://example.com/x"


def test_get_text_returns_body_and_passes_timeout() -> None:
    session = FakeSession(FakeResponse(200, "hello"))
    client, _ = build_client(session, timeout=7)

    assert client.get_text("games") == "hello"
    assert session.calls == [("https://www.humblebundle.com/games", 7.0)]


def test_user_agent_can_be_overridden() -> None:
    session = FakeSession()
    HttpClient(session=session)
    assert session.headers["User-Agent"] == DEFAULT_USER_AGENT

    session = FakeSession()
    HttpClient(session=session, user_agent="custom-agent")
    assert session.headers["User-Agent"] == "custom-agent"


def test_transient_status_is_retried_with_backoff() -> None:
    session = FakeSession(FakeResponse(500), FakeResponse(200, "ok"))
    client, sleeps = build_client(session, retries=2)

    assert client.get_text("games") == "ok"
    assert sleeps == [0.5]
    assert len(session.calls) == 2


def test_retry_after_header_is_honoured() -> None:
    session = FakeSession(
        FakeResponse(429, headers={"Retry-After": "3"}),
        FakeResponse(200, "ok"),
    )
    client, sleeps = build_client(session, retries=1)

    assert client.get_text("games") == "ok"
    assert sleeps == [3.0]


def test_invalid_retry_after_falls_back_to_backoff() -> None:
    session = FakeSession(
        FakeResponse(503, headers={"Retry-After": "later"}),
        FakeResponse(200, "ok"),
    )
    client, sleeps = build_client(session, retries=1, backoff=0.25)

    client.get_text("games")

    assert sleeps == [0.25]


def test_client_error_raises_fetch_error_with_status() -> None:
    session = FakeSession(FakeResponse(404))
    client, _ = build_client(session)

    with pytest.raises(FetchError) as excinfo:
        client.get_text("games")

    assert excinfo.value.status_code == 404
    assert excinfo.value.url == "https://www.humblebundle.com/games"
    assert len(session.calls) == 1


def test_persistent_rate_limit_raises_rate_limit_error() -> None:
    session = FakeSession(FakeResponse(429), FakeResponse(429))
    client, _ = build_client(session, retries=1)

    with pytest.raises(RateLimitError) as excinfo:
        client.get_text("games")

    assert excinfo.value.status_code == 429


def test_connection_errors_are_retried_then_raised() -> None:
    failure = requests.ConnectionError("boom")
    session = FakeSession(failure, failure, failure)
    client, sleeps = build_client(session, retries=2)

    with pytest.raises(FetchError, match="could not reach"):
        client.get_text("games")

    assert len(session.calls) == 3
    assert sleeps == [0.5, 1.0]


def test_zero_retries_means_one_attempt() -> None:
    session = FakeSession(requests.Timeout("slow"))
    client, sleeps = build_client(session, retries=0)

    with pytest.raises(FetchError):
        client.get_text("games")

    assert len(session.calls) == 1
    assert sleeps == []


def test_invalid_constructor_arguments() -> None:
    with pytest.raises(ValueError, match="timeout"):
        HttpClient(timeout=0)
    with pytest.raises(ValueError, match="retries"):
        HttpClient(retries=-1)


def test_context_manager_closes_session() -> None:
    session = FakeSession()

    with HttpClient(session=session) as client:
        assert client.session is session

    assert session.closed is True
