"""Tests for the authentication layer.

Nothing here touches the network. :class:`FakeTransport` stands in for
:class:`requests.Session` and replays a scripted Ory sign-in flow, so the tests
cover the whole handshake -- identifier, password, optional TOTP, ``whoami`` --
without a single socket.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
import requests
from requests.cookies import RequestsCookieJar

from humblebundle import (
    ORY_SESSION_COOKIE,
    AccountLockedError,
    AuthenticationError,
    AuthMethod,
    AuthSession,
    AuthStatus,
    Cookie,
    CookieAuthenticator,
    Credentials,
    HumbleBundleClient,
    InvalidCredentialsError,
    KratosAuthenticator,
    MemorySessionStore,
    ProviderSignInRequiredError,
    SecondFactorRequiredError,
    Secret,
    SessionExpiredError,
    SessionManager,
)
from humblebundle._auth._models import session_from_payload
from humblebundle._auth._refresh import extend_session, page_csrf_token
from humblebundle._auth._store import DEFAULT_KEY
from humblebundle.exceptions import FetchError, HumbleBundleError

ACTION = "https://auth.humblebundle.com/self-service/login?flow=flow-1"
FLOW_URL = "self-service/login/browser"
WHOAMI_URL = "/sessions/whoami"
EMAIL = "me@example.com"
PASSWORD = "hunter2"

#: The cookie name the live deployment actually uses (read off
#: ``auth.humblebundle.com`` on 2026-11-24). Ory Network names it after the
#: project slug, so testing with ``ORY_SESSION_COOKIE`` would test the wrong thing.
LIVE_COOKIE_NAME = "ory_session_stoiccohens510ht9xek"


def _expires(seconds: float = 3600.0) -> str:
    """Return an ISO-8601 timestamp ``seconds`` from now."""
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _whoami_body(*, active: bool = True) -> dict[str, Any]:
    """Return a ``/sessions/whoami`` payload for a valid session."""
    return {
        "active": active,
        "id": "session-1",
        "expires_at": _expires(),
        "issued_at": _expires(-60.0),
        "authenticator_assurance_level": "aal1",
        "identity": {"id": "identity-1", "traits": {"email": EMAIL}},
    }


def _flow(*names: str, values: dict[str, str] | None = None) -> dict[str, Any]:
    """Return a Kratos flow exposing input nodes called ``names``.

    A ``csrf_token`` node is always present, because a browser flow validates one
    on every step and the auth layer reads it from the flow when it is filled in.
    """
    values = values or {}
    names = names + (("csrf_token",) if "csrf_token" not in names else ())
    nodes = [{"attributes": {"name": name, "value": values.get(name, "csrf")}} for name in names]
    return {"id": "flow-1", "ui": {"action": ACTION, "nodes": nodes}}


def _totp_flow() -> dict[str, Any]:
    """Return a flow waiting for a one-time code."""
    return {
        "id": "flow-1",
        "ui": {
            "action": ACTION,
            "nodes": [{"group": "totp", "attributes": {"name": "totp_code", "value": ""}}],
        },
    }


def _factor_flow(group: str, field_name: str) -> dict[str, Any]:
    """Return a flow waiting for the second factor ``group``."""
    return {
        "id": "flow-1",
        "ui": {
            "action": ACTION,
            "nodes": [{"group": group, "attributes": {"name": field_name, "value": ""}}],
        },
    }


class FakeResponse:
    """The subset of :class:`requests.Response` the auth layer reads."""

    def __init__(self, status_code: int, body: Any) -> None:
        self.status_code = status_code
        self._body = body
        self.text = ""

    def json(self) -> Any:
        """Return the scripted body."""
        return self._body


class FakeTransport:
    """Replay scripted ``(url fragment, status, body[, cookies])`` steps."""

    def __init__(self, *steps: tuple[Any, ...]) -> None:
        self.cookies = RequestsCookieJar()
        self._steps = list(steps)
        self.calls: list[tuple[str, str]] = []
        self.bodies: list[Any] = []

    def get(self, url: str, **options: Any) -> FakeResponse:
        """Replay a scripted GET."""
        return self._send("GET", url, options)

    def post(self, url: str, **options: Any) -> FakeResponse:
        """Replay a scripted POST."""
        return self._send("POST", url, options)

    def _send(self, method: str, url: str, options: dict[str, Any]) -> FakeResponse:
        self.calls.append((method, url))
        self.bodies.append(options.get("json"))
        if not self._steps:
            raise AssertionError(f"unexpected request: {method} {url}")
        step = self._steps.pop(0)
        fragment, status, body = step[0], step[1], step[2]
        extra = step[3] if len(step) > 3 else {}
        assert fragment in url, f"expected {fragment!r} in {url!r}"
        for name, value in extra.items():
            self.cookies.set(name, value, domain=".humblebundle.com", path="/")
        return FakeResponse(status, body)


class FakeAuthenticator:
    """Return a fixed session and count how often it is asked for one."""

    def __init__(self, session: AuthSession) -> None:
        self.session = session
        self.calls = 0
        self.revoked: list[str] = []

    def authenticate(self) -> AuthSession:
        """Return the scripted session."""
        self.calls += 1
        return self.session

    def logout(self, token: str) -> bool:
        """Record a revocation."""
        self.revoked.append(token)
        return True


class StubManager(SessionManager):
    """A :class:`SessionManager` that records how the client drives it."""

    def __init__(self) -> None:
        self.preset = _session()
        super().__init__(FakeAuthenticator(self.preset))
        self.applied = 0
        self.invalidated = 0

    def apply(self, transport: requests.Session) -> None:
        """Record the call and copy the cookies, without signing in."""
        self.applied += 1
        self.preset.apply_to(transport)

    def invalidate(self) -> None:
        """Record the call."""
        self.invalidated += 1

    def status(self) -> AuthStatus:
        """Summarise the scripted session."""
        return AuthStatus.from_session(self.preset)


class FlakySource:
    """A page source that raises or returns each scripted result in turn."""

    def __init__(self, transport: requests.Session, *results: Any) -> None:
        self.session = transport
        self._results = list(results)
        self.calls = 0

    def get_text(self, target: str) -> str:
        """Return (or raise) the next scripted result."""
        self.calls += 1
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return str(result)


class KeylessSource:
    """A page source with no cookie jar, like a cache or proxy."""

    def get_text(self, target: str) -> str:
        """Never called: authentication fails first."""
        raise AssertionError("the transport should not have been used")


def _session(*, expires_in: float | None = 3600.0, token: str | None = "tok-1") -> AuthSession:
    """Build a session with a controllable expiry."""
    return AuthSession(
        identity_id="identity-1",
        email=EMAIL,
        expires_at=None
        if expires_in is None
        else datetime.now(timezone.utc) + timedelta(seconds=expires_in),
        method=AuthMethod.PASSWORD,
        assurance="aal1",
        cookies=(Cookie(name=ORY_SESSION_COOKIE, value=Secret("cookie-value")),),
        token=Secret(token) if token is not None else None,
    )


# -- value objects ---------------------------------------------------------


def test_secret_is_redacted_everywhere() -> None:
    """A secret never renders its value, whatever the formatting."""
    secret = Secret(PASSWORD)

    assert repr(secret) == "Secret('***')"
    assert str(secret) == "***"
    assert f"{secret}" == "***"
    assert f"{secret:>8}" == "     ***"
    assert "hunter2" not in f"{secret!r} {secret} {secret:>8}"
    assert secret.reveal() == PASSWORD


def test_secret_compares_by_value() -> None:
    """Equality and truthiness follow the wrapped value."""
    assert Secret("a") == Secret("a")
    assert Secret("a") != Secret("b")
    assert Secret("a") != "a"
    assert bool(Secret("")) is False
    assert bool(Secret("a")) is True
    assert len(Secret("abc")) == 3
    assert Secret.coerce("abc") == Secret("abc")
    assert Secret.coerce(None) is None
    assert Secret.coerce(Secret("abc")) == Secret("abc")


def test_credentials_validate_and_normalise() -> None:
    """Credentials reject empty input and strip the address."""
    credentials = Credentials.of(f"  {EMAIL} ", PASSWORD)

    assert credentials.email == EMAIL
    assert credentials.password.reveal() == PASSWORD
    assert credentials.totp is None

    with pytest.raises(ValueError, match="e-mail"):
        Credentials.of("   ", PASSWORD)
    with pytest.raises(ValueError, match="password"):
        Credentials.of(EMAIL, "")


def test_credentials_repr_hides_the_password() -> None:
    """The generated repr must not leak the password."""
    assert PASSWORD not in repr(Credentials.of(EMAIL, PASSWORD))


def test_session_dict_redacts_secrets_by_default() -> None:
    """Serialisation hides cookie values and the token unless asked."""
    payload = _session().to_dict()

    assert payload["email"] == EMAIL
    assert payload["method"] == "password"
    assert payload["cookies"][0]["value"] == "***"
    assert payload["token"] == "***"

    exposed = _session().to_dict(include_secrets=True)
    assert exposed["cookies"][0]["value"] == "cookie-value"
    assert exposed["token"] == "tok-1"


def test_session_repr_hides_the_token() -> None:
    """The session repr names the account but never the token."""
    rendered = repr(_session())
    assert EMAIL in rendered
    assert "tok-1" not in rendered


def test_session_expiry_honours_the_skew() -> None:
    """A session inside the skew window is treated as expired."""
    soon = _session(expires_in=30.0)

    assert soon.is_expired(skew=0.0) is False
    assert soon.is_expired(skew=60.0) is True
    assert _session(expires_in=3600.0).is_expired(skew=60.0) is False


def test_session_without_an_expiry_is_never_expired() -> None:
    """An unknown expiry means "valid until the site says otherwise"."""
    assert _session(expires_in=None).is_expired() is False


def test_apply_to_replaces_stale_cookies() -> None:
    """Applying a session overwrites a cookie of the same name."""
    transport = requests.Session()
    transport.cookies.set(ORY_SESSION_COOKIE, "stale", domain=".humblebundle.com", path="/")

    _session().apply_to(transport)

    assert transport.cookies.get(ORY_SESSION_COOKIE) == "cookie-value"


def test_status_summarises_a_session() -> None:
    """The status is secret-free and reports expiry."""
    valid = AuthStatus.from_session(_session())
    expired = AuthStatus.from_session(_session(expires_in=-10.0))
    empty = AuthStatus.from_session(None)

    assert valid.valid is True and valid.expired is False
    assert valid.email == EMAIL and valid.method is AuthMethod.PASSWORD
    assert "cookie-value" not in str(valid.to_dict())
    assert expired.valid is False and expired.expired is True
    assert empty.valid is False and empty.method is None


def test_cookie_dict_redacts_by_default() -> None:
    """A cookie hides its value unless asked."""
    cookie = Cookie(name=ORY_SESSION_COOKIE, value=Secret("abc"))

    assert cookie.to_dict()["value"] == "***"
    assert cookie.to_dict(include_secrets=True)["value"] == "abc"
    assert "abc" not in repr(cookie)


def test_session_from_payload_accepts_a_login_body() -> None:
    """A login body carrying ``session`` is unwrapped."""
    payload = {"session": _whoami_body(), "session_token": "tok"}
    session = session_from_payload(
        payload,
        (Cookie(name=ORY_SESSION_COOKIE, value=Secret("abc")),),
        method=AuthMethod.PASSWORD,
    )

    assert session.email == EMAIL
    assert session.identity_id == "identity-1"
    assert session.assurance == "aal1"
    assert session.expires_at is not None


def test_auth_exceptions_share_a_base() -> None:
    """Every auth failure is catchable as ``AuthenticationError``."""
    for error in (
        InvalidCredentialsError,
        SecondFactorRequiredError,
        SessionExpiredError,
        AccountLockedError,
    ):
        assert issubclass(error, AuthenticationError)
    assert issubclass(AuthenticationError, HumbleBundleError)


# -- session store ---------------------------------------------------------


def test_memory_store_round_trip() -> None:
    """A stored session comes back unchanged."""
    store = MemorySessionStore()
    session = _session()

    assert store.load(DEFAULT_KEY) is None
    store.save(session, key=DEFAULT_KEY)

    assert store.load(DEFAULT_KEY) is session
    assert len(store) == 1
    assert DEFAULT_KEY in store
    assert store.keys() == (DEFAULT_KEY,)

    store.delete(DEFAULT_KEY)
    assert store.load(DEFAULT_KEY) is None
    assert DEFAULT_KEY not in store


def test_memory_store_isolates_keys() -> None:
    """Two accounts sharing a store do not see each other's sessions."""
    store = MemorySessionStore()
    first, second = _session(), _session(token="tok-2")

    store.save(first, key="alice")
    store.save(second, key="bob")

    assert store.load("alice") is first
    assert store.load("bob") is second

    store.clear()
    assert len(store) == 0


# -- password flow ---------------------------------------------------------


def _sign_in_steps() -> tuple[tuple[Any, ...], ...]:
    """Return the scripted steps for a successful sign-in."""
    return (
        (FLOW_URL, 200, _flow("identifier", "csrf_token", values={"csrf_token": "csrf"})),
        ("self-service/login", 200, _flow("password", "csrf_token", values={"csrf_token": "c2"})),
        (
            "self-service/login",
            200,
            {"session": {"id": "session-1"}, "session_token": "tok-1"},
            {ORY_SESSION_COOKIE: "cookie-value", "__cf_bm": "cloudflare", "_ga": "analytics"},
        ),
        (WHOAMI_URL, 200, _whoami_body()),
    )


def test_kratos_authenticator_signs_in() -> None:
    """The identifier, password and ``whoami`` steps produce a session."""
    transport = FakeTransport(*_sign_in_steps())
    authenticator = KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport)

    session = authenticator.authenticate()

    assert session.email == EMAIL
    assert session.identity_id == "identity-1"
    assert session.method is AuthMethod.PASSWORD
    assert session.assurance == "aal1"
    assert session.token is not None and session.token.reveal() == "tok-1"
    # Cloudflare and analytics cookies are dropped.
    assert [cookie.name for cookie in session.cookies] == [ORY_SESSION_COOKIE]

    methods = [body.get("method") for body in transport.bodies if body]
    assert methods == ["identifier_first", "password"]
    assert transport.bodies[2]["identifier"] == EMAIL
    assert transport.bodies[2]["password"] == PASSWORD
    assert transport.bodies[1]["csrf_token"] == "csrf"


def test_kratos_authenticator_skips_identifier_when_absent() -> None:
    """A deployment that does not fingerprint the account works too."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("password", "csrf_token")),
        ("self-service/login", 200, {"session": {"id": "s"}, "session_token": "tok"}),
        (WHOAMI_URL, 200, _whoami_body()),
    )

    session = KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()

    assert session.email == EMAIL
    assert [body.get("method") for body in transport.bodies if body] == ["password"]


def test_kratos_authenticator_reports_a_rejection_generically() -> None:
    """A rejected password produces one message, whatever the site said."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier", "csrf_token")),
        ("self-service/login", 200, _flow("password")),
        (
            "self-service/login",
            400,
            {"ui": {"messages": [{"text": "The provided credentials are invalid"}]}},
        ),
    )
    authenticator = KratosAuthenticator(email=EMAIL, password="wrong", session=transport)

    with pytest.raises(InvalidCredentialsError) as excinfo:
        authenticator.authenticate()

    message = str(excinfo.value)
    assert EMAIL not in message
    assert "wrong" not in message
    assert "invalid" not in message.lower()


def test_kratos_authenticator_treats_a_locked_account_as_locked() -> None:
    """HTTP 429 and lockout wording both map to ``AccountLockedError``."""
    limited = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 429, {}),
    )
    with pytest.raises(AccountLockedError):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=limited).authenticate()

    locked = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 400, {"ui": {"messages": [{"text": "Account is locked"}]}}),
    )
    with pytest.raises(AccountLockedError):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=locked).authenticate()


def test_kratos_authenticator_stops_when_a_second_factor_is_required() -> None:
    """Without a ``totp`` callable the caller is told what is missing."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _totp_flow()),
    )

    with pytest.raises(SecondFactorRequiredError, match="totp"):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()


def test_kratos_authenticator_submits_a_one_time_code() -> None:
    """A ``totp`` callable completes the flow."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _totp_flow()),
        ("self-service/login", 200, {"session": {"id": "s"}, "session_token": "tok-2"}),
        (WHOAMI_URL, 200, _whoami_body()),
    )
    authenticator = KratosAuthenticator(
        email=EMAIL, password=PASSWORD, totp=lambda: "123456", session=transport
    )

    session = authenticator.authenticate()

    assert session.token is not None and session.token.reveal() == "tok-2"
    assert transport.bodies[3]["method"] == "totp"
    assert transport.bodies[3]["totp_code"] == "123456"


def test_kratos_authenticator_rejects_an_empty_one_time_code() -> None:
    """An empty code is reported instead of posted."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _totp_flow()),
    )
    authenticator = KratosAuthenticator(
        email=EMAIL, password=PASSWORD, totp=lambda: "", session=transport
    )

    with pytest.raises(SecondFactorRequiredError, match="empty"):
        authenticator.authenticate()


def test_kratos_authenticator_rejects_an_unfinished_flow() -> None:
    """A 200 response without a session is still a failure."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _flow("password")),
    )

    with pytest.raises(InvalidCredentialsError):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()


def test_an_intermediate_step_is_not_a_rejection() -> None:
    """Kratos answers HTTP 400 when a step merely advanced the flow.

    The live deployment returns ``400`` with the password nodes after the
    identifier step, and no message. Treating that as a failure made every
    password sign-in fail with "check the e-mail address and password".
    """
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 400, _flow("password")),
        ("self-service/login", 200, {"session": {"id": "s"}, "session_token": "tok"}),
        (WHOAMI_URL, 200, _whoami_body()),
    )

    session = KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()

    assert session.email == EMAIL
    assert [body.get("method") for body in transport.bodies if body] == [
        "identifier_first",
        "password",
    ]


def _step_up_payload() -> dict[str, Any]:
    """Return the 422 Ory answers when the account must step up to AAL2."""
    return {
        "error": {
            "id": "browser_location_change_required",
            "code": 422,
            "message": "browser location change required",
        },
        "redirect_browser_to": (
            "https://auth.humblebundle.com/self-service/login/browser?aal=aal2"
        ),
    }


def _code_flow() -> dict[str, Any]:
    """Return the AAL2 challenge: an e-mailed one-time code."""
    return {
        "id": "flow-2",
        "ui": {
            "action": ACTION,
            "nodes": [
                {"group": "code", "attributes": {"name": "code", "type": "text", "value": ""}},
                {
                    "group": "code",
                    "attributes": {"name": "method", "type": "submit", "value": "code"},
                },
                {"group": "default", "attributes": {"name": "csrf_token", "value": "csrf"}},
            ],
        },
    }


def test_kratos_authenticator_steps_up_to_the_required_assurance_level() -> None:
    """A step-up challenge is completed, not reported as bad credentials.

    This deployment refuses an AAL1 session on every account page, so the
    password alone is never enough: the flow continues into a second factor.
    """
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 400, _flow("password")),
        ("self-service/login", 422, _step_up_payload()),
        (FLOW_URL, 200, _code_flow()),
        ("self-service/login", 200, {"session": {"id": "s"}, "session_token": "tok-2"}),
        (WHOAMI_URL, 200, _whoami_body()),
    )
    authenticator = KratosAuthenticator(
        email=EMAIL, password=PASSWORD, totp=lambda: "123456", session=transport
    )

    session = authenticator.authenticate()

    assert session.token is not None and session.token.reveal() == "tok-2"
    posted = [body for body in transport.bodies if body]
    assert [body.get("method") for body in posted] == ["identifier_first", "password", "code"]
    assert posted[2]["code"] == "123456"
    # The step-up is requested for the session the password created.
    assert "aal=aal2" in transport.calls[3][1]


def test_a_step_up_without_a_code_reader_explains_itself() -> None:
    """Without a callable the caller is told a code was e-mailed."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 400, _flow("password")),
        ("self-service/login", 422, _step_up_payload()),
        (FLOW_URL, 200, _code_flow()),
    )

    with pytest.raises(SecondFactorRequiredError, match="e-mailed"):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()


def test_a_rejected_one_time_code_says_so() -> None:
    """A wrong code is reported as a wrong code, not as a missing one."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 400, _flow("password")),
        ("self-service/login", 422, _step_up_payload()),
        (FLOW_URL, 200, _code_flow()),
        (
            "self-service/login",
            400,
            {
                "ui": {
                    "messages": [{"text": "The provided code is invalid"}],
                    "nodes": [{"group": "code", "attributes": {"name": "code", "value": ""}}],
                }
            },
        ),
    )
    authenticator = KratosAuthenticator(
        email=EMAIL, password=PASSWORD, totp=lambda: "000000", session=transport
    )

    with pytest.raises(AuthenticationError, match="one-time code"):
        authenticator.authenticate()


def test_kratos_authenticator_requires_credentials() -> None:
    """Construction fails loudly without an e-mail/password pair."""
    with pytest.raises(ValueError, match="credentials"):
        KratosAuthenticator()
    with pytest.raises(ValueError, match="credentials"):
        KratosAuthenticator(email=EMAIL)


def test_kratos_authenticator_repr_hides_the_password() -> None:
    """The repr names the account only."""
    rendered = repr(KratosAuthenticator(email=EMAIL, password=PASSWORD))
    assert EMAIL in rendered
    assert PASSWORD not in rendered


def test_kratos_authenticator_revokes_a_token() -> None:
    """``logout`` posts the token to the logout endpoint."""
    transport = FakeTransport(("self-service/logout/api", 204, {}))
    authenticator = KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport)

    assert authenticator.logout("tok-1") is True
    assert transport.bodies[0] == {"session_token": "tok-1"}


# -- cookie flow -----------------------------------------------------------


def test_cookie_authenticator_restores_a_session() -> None:
    """A bare token is accepted under the deployment's real cookie name.

    Ory Network names the cookie ``ory_session_<project-slug>``, not
    ``ory_kratos_session``, and the name is load-bearing: a valid token under the
    wrong name answers ``401``.
    """
    transport = FakeTransport((WHOAMI_URL, 200, _whoami_body()))

    session = CookieAuthenticator("abc123", session=transport).authenticate()

    assert session.email == EMAIL
    assert session.method is AuthMethod.COOKIE
    assert session.token is not None and session.token.reveal() == "abc123"
    assert [cookie.name for cookie in session.cookies] == [LIVE_COOKIE_NAME]
    assert len(transport.calls) == 1


def test_cookie_authenticator_keeps_a_pasted_name() -> None:
    """A pasted ``name=value`` is used verbatim, with no probing."""
    transport = FakeTransport((WHOAMI_URL, 200, _whoami_body()))

    session = CookieAuthenticator(
        f"{LIVE_COOKIE_NAME}=abc123; csrf_token_x=yz", session=transport
    ).authenticate()

    assert session.token is not None and session.token.reveal() == "abc123"
    assert transport.cookies.get(LIVE_COOKIE_NAME) == "abc123"
    assert transport.cookies.get("csrf_token_x") == "yz"
    assert len(transport.calls) == 1


def test_cookie_authenticator_probes_past_a_stale_name() -> None:
    """A wrong name is retried, so a deployment rename does not break sign-in."""
    transport = FakeTransport(
        (WHOAMI_URL, 401, {}),
        (WHOAMI_URL, 200, _whoami_body()),
    )

    session = CookieAuthenticator("abc123", session=transport).authenticate()

    assert session.token is not None and session.token.reveal() == "abc123"
    assert len(transport.calls) == 2


def test_cookie_authenticator_honours_an_override() -> None:
    """``cookie_name=`` pins the name to one candidate."""
    transport = FakeTransport((WHOAMI_URL, 401, {}), (WHOAMI_URL, 401, {}))

    with pytest.raises(AuthenticationError, match="not valid or has expired"):
        CookieAuthenticator(
            "abc123", cookie_name="ory_session_custom", session=transport
        ).authenticate()

    # One try with the pinned name, then one diagnostic call with the token header.
    assert len(transport.calls) == 2


def test_cookie_authenticator_reports_a_renamed_cookie() -> None:
    """A token that only works as ``X-Session-Token`` means the name is unknown.

    That is a different problem from an expired session, and it is worth saying
    so: the token is fine, the library just cannot name the cookie.
    """
    transport = FakeTransport(
        (WHOAMI_URL, 401, {}),
        (WHOAMI_URL, 401, {}),
        (WHOAMI_URL, 200, _whoami_body()),
    )

    with pytest.raises(AuthenticationError, match="valid, but this deployment"):
        CookieAuthenticator("abc123", session=transport).authenticate()


def test_cookie_authenticator_rejects_a_stale_cookie() -> None:
    """An inactive session is reported as invalid, not parsed further."""
    transport = FakeTransport((WHOAMI_URL, 200, _whoami_body(active=False)))

    with pytest.raises(AuthenticationError, match="not valid or has expired"):
        CookieAuthenticator(f"{LIVE_COOKIE_NAME}=abc123", session=transport).authenticate()

    rejected = FakeTransport((WHOAMI_URL, 401, {}))
    with pytest.raises(AuthenticationError, match="not valid or has expired"):
        CookieAuthenticator(f"{LIVE_COOKIE_NAME}=abc123", session=rejected).authenticate()


def test_cookie_authenticator_parses_a_header() -> None:
    """A pasted ``Cookie`` header keeps its extra values but exposes the token."""
    authenticator = CookieAuthenticator.from_header(
        f"Cookie: {LIVE_COOKIE_NAME}=abc123; csrf_token_x=y2"
    )

    assert authenticator.token is not None
    assert authenticator.token.reveal() == "abc123"
    assert "abc123" not in repr(authenticator)


def test_cookie_authenticator_requires_a_value() -> None:
    """An empty cookie is rejected at construction."""
    with pytest.raises(ValueError, match="cookie"):
        CookieAuthenticator("   ")
    with pytest.raises(ValueError, match="cookies"):
        CookieAuthenticator("=nameless")


# -- session manager -------------------------------------------------------


def test_manager_signs_in_once() -> None:
    """Repeated calls reuse the cached session."""
    authenticator = FakeAuthenticator(_session())
    manager = SessionManager(authenticator)

    first = manager.ensure_valid()
    second = manager.ensure_valid()

    assert first is second
    assert authenticator.calls == 1
    assert manager.current is first


def test_manager_renews_an_expired_session() -> None:
    """An expired session triggers exactly one re-authentication per call."""
    authenticator = FakeAuthenticator(_session(expires_in=-10.0))
    manager = SessionManager(authenticator)

    manager.ensure_valid()
    manager.ensure_valid()

    assert authenticator.calls == 2


def test_manager_force_reauthenticates() -> None:
    """``force`` ignores the cache and the store."""
    authenticator = FakeAuthenticator(_session())
    manager = SessionManager(authenticator)

    manager.ensure_valid()
    manager.ensure_valid(force=True)

    assert authenticator.calls == 2


def test_manager_reuses_a_stored_session() -> None:
    """A second manager with the same store never signs in."""
    store = MemorySessionStore()
    first = FakeAuthenticator(_session())
    SessionManager(first, store=store).ensure_valid()

    second = FakeAuthenticator(_session(token="unused"))
    restored = SessionManager(second, store=store).ensure_valid()

    assert second.calls == 0
    assert restored.token is not None and restored.token.reveal() == "tok-1"


def test_manager_rejects_an_empty_session() -> None:
    """An authenticator that returns nothing is a bug the manager reports."""
    manager = SessionManager(FakeAuthenticator(AuthSession()))

    with pytest.raises(AuthenticationError, match="empty session"):
        manager.ensure_valid()


def test_a_failed_sign_in_keeps_the_session_that_still_works() -> None:
    """Re-authenticating must not cost the caller a session it already had."""

    class Flaky:
        """Sign in once, then start failing."""

        def __init__(self) -> None:
            self.fail = False

        def authenticate(self) -> AuthSession:
            if self.fail:
                raise InvalidCredentialsError("these credentials did not work")
            return _session()

        def logout(self, token: str) -> bool:
            return True

    authenticator = Flaky()
    manager = SessionManager(authenticator)
    first = manager.ensure_valid()
    authenticator.fail = True

    with pytest.raises(InvalidCredentialsError):
        manager.ensure_valid(force=True)

    assert manager.current is first


def test_manager_applies_cookies_to_a_transport() -> None:
    """``apply`` authenticates the transport the client already owns."""
    transport = requests.Session()
    manager = SessionManager(FakeAuthenticator(_session()))

    manager.apply(transport)

    assert transport.cookies.get(ORY_SESSION_COOKIE) == "cookie-value"
    assert manager.session().cookies.get(ORY_SESSION_COOKIE) == "cookie-value"


def test_manager_logout_revokes_and_forgets() -> None:
    """``logout`` revokes the token and clears the store."""
    authenticator = FakeAuthenticator(_session())
    store = MemorySessionStore()
    manager = SessionManager(authenticator, store=store)
    manager.ensure_valid()

    assert manager.logout() is True
    assert authenticator.revoked == ["tok-1"]
    assert manager.current is None
    assert store.load(DEFAULT_KEY) is None


def test_manager_logout_without_a_session_is_a_no_op() -> None:
    """Nothing to revoke means ``False``, not an exception."""
    assert SessionManager(FakeAuthenticator(_session())).logout() is False


def test_manager_invalidate_forces_a_new_sign_in() -> None:
    """``invalidate`` drops the cached and stored session."""
    authenticator = FakeAuthenticator(_session())
    store = MemorySessionStore()
    manager = SessionManager(authenticator, store=store)
    manager.ensure_valid()

    manager.invalidate()
    manager.ensure_valid()

    assert authenticator.calls == 2


def test_manager_status_is_secret_free() -> None:
    """The status reports the account without any credential material."""
    manager = SessionManager(FakeAuthenticator(_session()))
    manager.ensure_valid()

    status = manager.status()

    assert status.valid is True
    assert status.email == EMAIL
    assert "cookie-value" not in str(status.to_dict())
    assert "tok-1" not in str(status.to_dict())


def test_manager_rejects_a_negative_skew() -> None:
    """A negative skew would renew on every call, so it is refused."""
    with pytest.raises(ValueError, match="refresh_skew"):
        SessionManager(FakeAuthenticator(_session()), refresh_skew=-1.0)


def test_manager_is_a_context_manager() -> None:
    """Leaving the block forgets the session."""
    manager = SessionManager(FakeAuthenticator(_session()))
    with manager:
        manager.ensure_valid()

    assert manager.current is None


# -- client integration ----------------------------------------------------


def test_client_reports_anonymous_status_without_auth() -> None:
    """A plain client is anonymous, not broken."""
    client = HumbleBundleClient(source=FlakySource(requests.Session()))

    assert client.auth is None
    assert client.auth_status().valid is False


def test_client_reports_the_manager_status() -> None:
    """``auth_status`` delegates to the manager."""
    client = HumbleBundleClient(source=FlakySource(requests.Session()), auth=StubManager())

    assert client.auth_status().email == EMAIL


def test_client_needs_a_cookie_jar_for_authentication() -> None:
    """A credential-less transport cannot be authenticated."""
    client = HumbleBundleClient(source=KeylessSource(), auth=StubManager())

    with pytest.raises(AuthenticationError, match="no session"):
        client.bundles("books")


def test_client_retries_once_after_http_401() -> None:
    """A rejected session is renewed and the request is retried once."""
    manager = StubManager()
    source = FlakySource(
        requests.Session(),
        FetchError("unauthorized", status_code=401),
        "<html><body>ok</body></html>",
    )
    client = HumbleBundleClient(source=source, auth=manager)

    assert client._text("store") == "<html><body>ok</body></html>"
    assert source.calls == 2
    assert manager.invalidated == 1
    assert manager.applied == 2


def test_client_reports_a_session_that_cannot_be_renewed() -> None:
    """A second 401 means the account was signed out elsewhere."""
    manager = StubManager()
    source = FlakySource(
        requests.Session(),
        FetchError("unauthorized", status_code=401),
        FetchError("unauthorized again", status_code=401),
    )
    client = HumbleBundleClient(source=source, auth=manager)

    with pytest.raises(SessionExpiredError, match="store"):
        client._text("store")


def test_client_does_not_retry_other_failures() -> None:
    """Only a 401 is retried; everything else propagates untouched."""
    manager = StubManager()
    source = FlakySource(requests.Session(), FetchError("boom", status_code=500))
    client = HumbleBundleClient(source=source, auth=manager)

    with pytest.raises(FetchError, match="boom"):
        client._text("store")

    assert manager.invalidated == 0


# -- second factors ----------------------------------------------------------


def _factor_steps(group: str, field_name: str) -> tuple[tuple[Any, ...], ...]:
    """Script a sign-in that stops at ``group`` after the password."""
    return (
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _factor_flow(group, field_name)),
        ("self-service/login", 200, {"session": {"id": "s"}, "session_token": "tok"}),
        (WHOAMI_URL, 200, _whoami_body()),
    )


@pytest.mark.parametrize(
    ("group", "field_name"),
    [("totp", "totp_code"), ("lookup_secret", "lookup_secret"), ("code", "code")],
)
def test_every_code_based_second_factor_is_submitted(group: str, field_name: str) -> None:
    """TOTP, a backup code and an e-mailed code all use the same callable."""
    transport = FakeTransport(*_factor_steps(group, field_name))

    session = KratosAuthenticator(
        email=EMAIL, password=PASSWORD, totp=lambda: "123456", session=transport
    ).authenticate()

    assert session.email == EMAIL
    posted = transport.bodies[3]
    assert posted["method"] == group
    assert posted[field_name] == "123456"


def test_webauthn_cannot_be_scripted() -> None:
    """A security key needs a browser; the message says so."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _factor_flow("webauthn", "webauthn_login")),
    )

    with pytest.raises(SecondFactorRequiredError, match="CookieAuthenticator"):
        KratosAuthenticator(
            email=EMAIL, password=PASSWORD, totp=lambda: "123456", session=transport
        ).authenticate()


def test_naming_the_missing_factor_helps_the_caller() -> None:
    """The error says which factor is missing, not just "a factor"."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("password")),
        ("self-service/login", 200, _factor_flow("lookup_secret", "lookup_secret")),
    )

    with pytest.raises(SecondFactorRequiredError, match="lookup_secret"):
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()


# -- accounts with no password ----------------------------------------------


def test_a_passwordless_account_is_told_to_use_a_cookie() -> None:
    """Kratos never offers a password step for these accounts."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("identifier")),
    )

    with pytest.raises(ProviderSignInRequiredError) as excinfo:
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()

    assert "CookieAuthenticator" in str(excinfo.value)
    assert isinstance(excinfo.value, AuthenticationError)


def test_passwordless_message_does_not_echo_the_password() -> None:
    """The hint still never leaks the attempted secret."""
    transport = FakeTransport(
        (FLOW_URL, 200, _flow("identifier")),
        ("self-service/login", 200, _flow("identifier")),
    )

    with pytest.raises(ProviderSignInRequiredError) as excinfo:
        KratosAuthenticator(email=EMAIL, password=PASSWORD, session=transport).authenticate()

    assert PASSWORD not in str(excinfo.value)


# -- status / serialisation --------------------------------------------------


def test_status_and_session_report_the_provider() -> None:
    """A provider session is distinguishable from a password one."""
    session = AuthSession(
        email=EMAIL,
        method=AuthMethod.OIDC,
        provider="Google",
        cookies=(Cookie(name=ORY_SESSION_COOKIE, value=Secret("abc")),),
    )

    status = AuthStatus.from_session(session)

    assert status.method is AuthMethod.OIDC
    assert status.provider == "Google"
    assert session.to_dict()["provider"] == "Google"
    assert "provider='Google'" in repr(session)


# -- keeping a session alive -------------------------------------------------


class FakeHttp(requests.Session):
    """A transport that scripts ``GET``/``PATCH`` and records what was sent.

    ``get`` answers with a rendered Ory page, because that is where the token the
    deployment actually validates lives -- the ``csrf_token_...`` cookie holds a
    different string.
    """

    def __init__(
        self,
        *,
        page_token: str | None = "page-token",
        html: str | None = None,
        status: int = 200,
        body: dict[str, Any] | None = None,
        rotated: str | None = None,
    ) -> None:
        super().__init__()
        self.page_token = page_token
        self.html = html
        self.status = status
        self.body = body if body is not None else {}
        self.rotated = rotated
        self.gets: list[str] = []
        self.patches: list[tuple[str, dict[str, Any]]] = []

    def get(self, url: str, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        """Answer with the sign-in page, token and CSRF cookie included."""
        self.gets.append(url)
        if self.html is not None:
            return _response(200, text=self.html)
        self.cookies.set("csrf_token_d8a41d10", "cookie-token", domain="auth.humblebundle.com")
        page = f'<input type="hidden" name="csrf_token" value="{self.page_token}" />'
        return _response(200, text=page)

    def patch(self, url: str, **kwargs: Any) -> requests.Response:  # type: ignore[override]
        """Record the extension request and answer as scripted."""
        self.patches.append((url, dict(kwargs)))
        if self.rotated is not None:
            self.cookies.set(
                LIVE_COOKIE_NAME,
                self.rotated,
                domain=".humblebundle.com",
            )
        return _response(self.status, self.body)


def _response(
    status: int,
    body: dict[str, Any] | None = None,
    *,
    text: str = "",
) -> requests.Response:
    """Build a :class:`requests.Response` without a socket."""
    response = requests.Response()
    response.status_code = status
    response._content = text.encode() if text else json.dumps(body or {}).encode()
    response.headers["Content-Type"] = "text/html" if text else "application/json"
    return response


def _extending_payload(seconds: int = 86_400) -> dict[str, Any]:
    """Return an Ory session body whose expiry is ``seconds`` from now."""
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return {
        "session": {
            "id": "sess-1",
            "expires_at": moment.isoformat().replace("+00:00", "Z"),
            "issued_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "authenticator_assurance_level": "aal1",
            "identity": {"id": "id-1", "traits": {"email": "me@example.com"}},
        }
    }


def _live_session(seconds: int = 60) -> AuthSession:
    """Return a session expiring ``seconds`` from now."""
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return AuthSession(
        identity_id="id-1",
        email="me@example.com",
        expires_at=moment,
        method=AuthMethod.OIDC,
        provider="Google",
        cookies=(Cookie(name=LIVE_COOKIE_NAME, value=Secret("abc")),),
    )


def test_page_csrf_token_reads_the_embedded_field() -> None:
    """The token is scraped from the input, whatever the attribute order."""
    assert page_csrf_token('<input name="csrf_token" value="abc" />') == "abc"
    assert page_csrf_token('<input value="abc" name="csrf_token" />') == "abc"
    assert page_csrf_token("<html>nothing here</html>") is None


def test_extend_session_returns_the_renewed_session() -> None:
    """A 200 carries the same session with a later expiry."""
    http = FakeHttp(body=_extending_payload(86_400))
    before = _live_session(30)

    renewed = extend_session(before, http=http)

    assert renewed is not None
    assert renewed.email == "me@example.com"
    assert renewed.provider == "Google"
    assert renewed.method is AuthMethod.OIDC
    assert renewed.expires_at is not None
    assert before.expires_at is not None
    assert renewed.expires_at > before.expires_at
    url, kwargs = http.patches[0]
    assert url.endswith("/self-service/session")
    assert kwargs["headers"]["X-CSRF-Token"] == "page-token"
    assert kwargs["allow_redirects"] is False


def test_extend_session_reads_the_token_off_the_sign_in_page() -> None:
    """The cookie value is not the token, so the page is always consulted."""
    http = FakeHttp(page_token="fresh-token", body=_extending_payload(86_400))

    renewed = extend_session(_live_session(30), http=http)

    assert renewed is not None
    assert http.gets and http.gets[0].endswith("/self-service/login/browser")
    assert len(http.patches) == 1
    assert http.patches[0][1]["headers"]["X-CSRF-Token"] == "fresh-token"


def test_extend_session_gives_up_when_the_page_has_no_token() -> None:
    """No token means no request, and ``None`` rather than an exception."""
    http = FakeHttp(html="<html>nothing here</html>")

    assert extend_session(_live_session(30), http=http) is None
    assert http.patches == []


def test_extend_session_reports_a_refusal_as_none() -> None:
    """A deployment with extension switched off answers with an error."""
    http = FakeHttp(status=403, body={"error": {"reason": "security_csrf_violation"}})

    assert extend_session(_live_session(30), http=http) is None

    http = FakeHttp(status=400, body={"error": {"reason": "session_refresh_disabled"}})
    assert extend_session(_live_session(30), http=http) is None


def test_extend_session_survives_an_unreachable_deployment() -> None:
    """A dead network is a refusal too, not an exception."""
    http = FakeHttp()

    def boom(url: str, **kwargs: Any) -> requests.Response:
        raise requests.ConnectionError("no route")

    http.patch = boom  # type: ignore[method-assign]

    assert extend_session(_live_session(30), http=http) is None


def test_extend_session_keeps_the_old_cookie_when_none_is_rotated() -> None:
    """The credential survives a refresh that did not hand out a new one."""
    http = FakeHttp(body=_extending_payload(86_400))

    renewed = extend_session(_live_session(30), http=http)

    assert renewed is not None
    assert [cookie.name for cookie in renewed.cookies] == [LIVE_COOKIE_NAME]
    assert renewed.cookies[0].value.reveal() == "abc"


def test_extend_session_records_a_rotated_cookie() -> None:
    """When Ory rotates the cookie, the new value is what gets stored."""
    http = FakeHttp(body=_extending_payload(86_400), rotated="fresh")

    renewed = extend_session(_live_session(30), http=http)

    assert renewed is not None
    assert renewed.cookies[0].value.reveal() == "fresh"


class CountingAuthenticator:
    """An authenticator that reports how often it was asked to sign in."""

    def __init__(self, session: AuthSession) -> None:
        self.session = session
        self.calls = 0
        self.base_url = "https://auth.example"
        self.timeout = 5.0

    def authenticate(self) -> AuthSession:
        """Return the scripted session and count the call."""
        self.calls += 1
        return self.session


def test_manager_extends_instead_of_signing_in(monkeypatch) -> None:
    """Near expiry, a successful extension means no sign-in at all."""
    from humblebundle._auth import _manager

    renewed = _live_session(300)
    monkeypatch.setattr(_manager, "extend_session", lambda *a, **k: renewed)
    authenticator = CountingAuthenticator(_live_session(30))
    manager = SessionManager(authenticator)
    manager.ensure_valid()

    manager._maintain()

    assert authenticator.calls == 1
    assert manager.current is renewed


def test_manager_signs_in_again_when_extension_is_refused(monkeypatch) -> None:
    """An expired session that cannot be extended is replaced, not kept."""
    from humblebundle._auth import _manager

    monkeypatch.setattr(_manager, "extend_session", lambda *a, **k: None)
    authenticator = CountingAuthenticator(_live_session(300))
    manager = SessionManager(authenticator)
    manager._current = _live_session(-5)

    manager._maintain()

    assert authenticator.calls == 1
    assert manager.current is authenticator.session


def test_manager_waits_when_extension_is_refused_but_time_remains(monkeypatch) -> None:
    """A refused early extension is not a reason to sign in again yet."""
    from humblebundle._auth import _manager

    monkeypatch.setattr(_manager, "extend_session", lambda *a, **k: None)
    authenticator = CountingAuthenticator(_live_session(300))
    manager = SessionManager(authenticator)
    manager._current = _live_session(30)

    manager._maintain()

    assert authenticator.calls == 0


def test_manager_leaves_a_fresh_session_alone() -> None:
    """Nothing happens until the session is inside the refresh window."""
    authenticator = CountingAuthenticator(_live_session(300))
    manager = SessionManager(authenticator)
    manager.ensure_valid()

    manager._maintain()

    assert authenticator.calls == 1


def test_manager_keep_alive_starts_after_the_first_sign_in() -> None:
    """``keep_alive=True`` is lazy: no thread until there is a session."""
    manager = SessionManager(
        CountingAuthenticator(_live_session(300)),
        keep_alive=True,
        check_interval=0.01,
    )

    assert not manager.started
    manager.ensure_valid()
    assert manager.started

    manager.stop()
    assert not manager.started


def test_manager_keep_alive_is_opt_out_of_extension_only() -> None:
    """``extend=False`` keeps the thread but refuses HTTP extension."""
    manager = SessionManager(
        CountingAuthenticator(_live_session(30)),
        keep_alive=True,
        extend=False,
    )
    manager.ensure_valid()

    assert manager.extend() is False
    manager.stop()


def test_manager_remembers_a_refused_extension(monkeypatch) -> None:
    """An endpoint the deployment does not expose is tried once, not every tick."""
    from humblebundle._auth import _manager

    attempts: list[int] = []

    def refuse(*args: Any, **kwargs: Any) -> None:
        attempts.append(1)
        return None

    monkeypatch.setattr(_manager, "extend_session", refuse)
    manager = SessionManager(CountingAuthenticator(_live_session(300)))
    manager.ensure_valid()

    assert manager.extend() is False
    assert manager.extend() is False
    assert len(attempts) == 1


def test_manager_logout_stops_the_keeper() -> None:
    """Logging out must not be undone by the keep-alive thread signing back in."""
    manager = SessionManager(
        CountingAuthenticator(_live_session(300)),
        keep_alive=True,
        check_interval=0.01,
    )
    manager.ensure_valid()

    manager.logout()

    assert not manager.started


def test_manager_rejects_a_zero_check_interval() -> None:
    """A zero interval would spin the CPU, so it is refused."""
    with pytest.raises(ValueError, match="check_interval"):
        SessionManager(CountingAuthenticator(_live_session(300)), check_interval=0)


def test_cli_keep_alive_does_not_need_a_browser(monkeypatch) -> None:
    """A password login can be kept alive with no browser involved."""
    from humblebundle import cli

    monkeypatch.setattr(cli, "_read_password", lambda args: "hunter2")
    parser = cli.build_parser()
    authenticator = cli._build_authenticator(
        parser.parse_args(["auth", "login", "--email", "me@example.com", "--keep-alive"])
    )

    assert isinstance(authenticator, KratosAuthenticator)
