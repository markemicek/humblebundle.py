"""Tests for the HTTP transport (no real sockets involved)."""

from __future__ import annotations

from typing import Any, cast

import pytest
import requests

import humblebundle._http as humblebundle_http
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
        self.calls: list[tuple[str, float | None]] = []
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


def build_client(session: FakeSession, **options: Any) -> tuple[HttpClient, list[float]]:
    sleeps: list[float] = []
    options.setdefault("backoff", 0.5)
    client = HttpClient(session=cast(requests.Session, session), sleep=sleeps.append, **options)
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
    HttpClient(session=cast(requests.Session, session))
    assert session.headers["User-Agent"] == DEFAULT_USER_AGENT

    session = FakeSession()
    HttpClient(session=cast(requests.Session, session), user_agent="custom-agent")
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

    with HttpClient(session=cast(requests.Session, session)) as client:
        assert client.session is cast(requests.Session, session)

    assert session.closed is True


class FakeCookies:
    def __init__(self) -> None:
        self.set_calls: list[tuple[str, str, str | None]] = []

    def set(self, name: str, value: str, domain: str | None = None) -> None:
        self.set_calls.append((name, value, domain))


class CookieSession(FakeSession):
    def __init__(self, *responses: object) -> None:
        super().__init__(*responses)
        self.cookies = FakeCookies()


def test_set_cookie_writes_to_the_session() -> None:
    session = CookieSession()
    client, _ = build_client(session)

    client.set_cookie("age_gate_verified_birthdate", "1990-01-01")

    assert session.cookies.set_calls == [
        ("age_gate_verified_birthdate", "1990-01-01", ".humblebundle.com")
    ]


class FakePostConnection:
    """Stand-in for :class:`http.client.HTTPSConnection`."""

    instances: list[FakePostConnection] = []
    status = 200
    payload = b"payload"

    def __init__(self, host: str, timeout: float | None = None) -> None:
        self.host = host
        self.timeout = timeout
        self.method: str | None = None
        self.path: str | None = None
        self.request_body: bytes = b""
        self.headers: dict[str, str] = {}
        self.closed = False
        FakePostConnection.instances.append(self)

    def request(self, method, path, body=None, headers=None) -> None:
        self.method = method
        self.path = path
        self.request_body = body or b""
        self.headers = dict(headers or {})

    def getresponse(self):
        connection = self

        class Response:
            status = connection.status

            def getheader(self, name, default=None):
                return None

            def read(self) -> bytes:
                return connection.payload

        return Response()

    def close(self) -> None:
        self.closed = True


def patch_connection(monkeypatch) -> None:
    FakePostConnection.instances = []
    FakePostConnection.status = 200
    monkeypatch.setattr(humblebundle_http.http.client, "HTTPSConnection", FakePostConnection)


def test_post_text_sends_ordered_multipart_fields(monkeypatch) -> None:
    patch_connection(monkeypatch)
    client, _ = build_client(FakeSession())

    body = client.post_text(
        "search?query=cult",
        [("_1_query", "cult"), ("_1_page", "2")],
        headers={"next-action": "abc", "Accept": "text/x-component"},
    )

    assert body == "payload"
    connection = FakePostConnection.instances[0]
    assert (connection.method, connection.path) == ("POST", "/search?query=cult")
    assert connection.headers["next-action"] == "abc"
    assert connection.headers["User-Agent"] == DEFAULT_USER_AGENT
    content_type = connection.headers["Content-Type"]
    boundary = content_type.split("boundary=", 1)[1]
    text = connection.request_body.decode("utf-8")
    assert f"--{boundary}" in text
    assert text.index('name="_1_query"') < text.index('name="_1_page"')
    assert '_1_query"\r\n\r\ncult\r\n' in text
    assert text.endswith(f"--{boundary}--\r\n")
    assert connection.closed is True


def test_post_text_maps_status_codes(monkeypatch) -> None:
    patch_connection(monkeypatch)
    FakePostConnection.status = 429
    client, _ = build_client(FakeSession(), retries=0)

    with pytest.raises(RateLimitError):
        client.post_text("search", {"_1_query": "x"})

    FakePostConnection.status = 503
    client, _ = build_client(FakeSession(), retries=0)

    with pytest.raises(FetchError):
        client.post_text("search", {"_1_query": "x"})


def test_post_text_retries_transient_status(monkeypatch) -> None:
    patch_connection(monkeypatch)
    FakePostConnection.status = 500
    client, sleeps = build_client(FakeSession(), retries=1)

    with pytest.raises(FetchError):
        client.post_text("search", {"_1_query": "x"})

    assert sleeps == [0.5]
    assert len(FakePostConnection.instances) == 2
