"""Value objects for the :mod:`humblebundle.auth` layer.

The models here are frozen, ``slots`` dataclasses, matching the convention used
by :mod:`humblebundle.models`. The one new idea is :class:`Secret`: a wrapper
whose ``repr`` and ``str`` are redacted, so a session token, a cookie value or a
redeemable game key can never leak into a log line, a traceback or ``--json``
output by accident.

Nothing in this module performs I/O.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Protocol

import requests

from .._values import parse_datetime, utcnow

__all__ = [
    "AuthMethod",
    "AuthSession",
    "AuthStatus",
    "Authenticator",
    "Cookie",
    "Credentials",
    "Secret",
]

#: Mask used whenever a secret is rendered in place of its value.
REDACTED = "***"


def _iso(value: datetime | None) -> str | None:
    """Return ``value`` as an ISO-8601 string, or ``None``."""
    return value.isoformat() if value is not None else None


@dataclass(frozen=True, slots=True, repr=False)
class Secret:
    """A string that must never be printed.

    ``repr()`` and ``str()`` return ``Secret('***')`` / ``***`` so the value
    cannot reach a log record or an error message. The real value is only
    available through :meth:`reveal`, which is deliberately explicit.

    Args:
        value: The sensitive string.

    Example:
        >>> secret = Secret("hunter2")
        >>> print(secret)
        ***
        >>> secret.reveal()
        'hunter2'
    """

    _value: str = field(default="", repr=False)

    def reveal(self) -> str:
        """Return the real value.

        Returns:
            The wrapped string.
        """
        return self._value

    def __repr__(self) -> str:
        return f"Secret({REDACTED!r})"

    def __str__(self) -> str:
        return REDACTED

    def __bool__(self) -> bool:
        return bool(self._value)

    def __len__(self) -> int:
        return len(self._value)

    def __format__(self, format_spec: str) -> str:
        # Even ``f"{secret:>10}"`` must not reveal the value.
        return format(REDACTED, format_spec)

    @classmethod
    def coerce(cls, value: Secret | str | None) -> Secret | None:
        """Return ``value`` as a :class:`Secret`, or ``None``."""
        if value is None:
            return None
        return value if isinstance(value, cls) else cls(str(value))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        # Constant-time compare: secret equality is never a hot path and this
        # avoids leaking timing information through equality checks.
        return hmac.compare_digest(self._value, other._value)

    def __hash__(self) -> int:
        return hash(self._value)


class AuthMethod(str, Enum):
    """How a session was obtained."""

    PASSWORD = "password"
    COOKIE = "cookie"
    OIDC = "oidc"
    DEVICE = "device"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True, repr=False)
class Cookie:
    """One cookie belonging to an authenticated session.

    Attributes:
        name: Cookie name, such as ``"ory_session_stoiccohens510ht9xek"``.
        value: Cookie value, wrapped in :class:`Secret`.
        domain: Cookie domain. Defaults to Humble Bundle's parent domain so the
            cookie is sent to both ``www`` and ``auth``.
        path: Cookie path.
        secure: Whether the cookie is HTTPS-only.
        expires: Expiry timestamp, when the server supplied one.
    """

    name: str
    value: Secret = field(repr=False)
    domain: str = ".humblebundle.com"
    path: str = "/"
    secure: bool = True
    expires: datetime | None = None

    def __repr__(self) -> str:
        return f"Cookie({self.name!r}, value=Secret({REDACTED!r}), domain={self.domain!r})"

    def to_dict(self, *, include_secrets: bool = False) -> dict[str, Any]:
        """Return the cookie as a JSON-serialisable dictionary."""
        return {
            "name": self.name,
            "domain": self.domain,
            "path": self.path,
            "secure": self.secure,
            "expires": _iso(self.expires),
            "value": self.value.reveal() if include_secrets else REDACTED,
        }


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Credentials:
    """An e-mail address and password used for a single sign-in.

    The password is held as a :class:`Secret` and is never stored beyond the
    :class:`~humblebundle.KratosAuthenticator` that consumes it. Use :meth:`of`
    to build credentials from plain strings.

    Attributes:
        email: Account e-mail address.
        password: Account password.
        totp: Callable returning a one-time code, when 2FA is enabled.
    """

    email: str
    password: Secret = field(repr=False)
    totp: Callable[[], str] | None = field(default=None, repr=False, compare=False)

    def __repr__(self) -> str:
        return f"Credentials({self.email!r}, password=Secret({REDACTED!r}))"

    @classmethod
    def of(
        cls,
        email: str,
        password: Secret | str,
        *,
        totp: Callable[[], str] | None = None,
    ) -> Credentials:
        """Build credentials from plain strings.

        Args:
            email: Account e-mail address. Surrounding whitespace is stripped.
            password: Account password, as a string or :class:`Secret`.
            totp: Callable returning a one-time code, when 2FA is enabled.

        Returns:
            The credentials.

        Raises:
            ValueError: If ``email`` or ``password`` is empty.
        """
        address = str(email).strip()
        if not address:
            raise ValueError("an account e-mail address is required")
        secret = Secret.coerce(password)
        if secret is None or not secret:
            raise ValueError("an account password is required")
        return cls(email=address, password=secret, totp=totp)


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class AuthSession:
    """An authenticated Humble Bundle session.

    This is a value object: it holds the cookies (and, for API flows, the
    session token) that prove the sign-in, together with the identity the site
    reported. It is produced by an :class:`Authenticator` and consumed by a
    :class:`~humblebundle.SessionManager`.

    Attributes:
        identity_id: Ory identity id of the account.
        email: Account e-mail address, when the site reports it.
        expires_at: Session expiry, when the site reports it.
        issued_at: When the session was created.
        method: How the session was obtained.
        assurance: Authenticator Assurance Level, such as ``"aal1"``.
        cookies: Cookies that make up the session.
        token: Ory session token, for API-style flows.
    """

    identity_id: str | None = None
    email: str | None = None
    expires_at: datetime | None = None
    issued_at: datetime | None = None
    method: AuthMethod = AuthMethod.PASSWORD
    assurance: str | None = None
    provider: str | None = None
    cookies: tuple[Cookie, ...] = ()
    token: Secret | None = field(default=None, repr=False)

    def __repr__(self) -> str:
        label = self.email or self.identity_id or "unknown"
        provider = f", provider={self.provider!r}" if self.provider else ""
        return (
            f"AuthSession({label!r}, method={self.method.value}{provider}, "
            f"expires_at={_iso(self.expires_at)!r})"
        )

    def __bool__(self) -> bool:
        """A session is truthy when it carries any credential material."""
        return bool(self.cookies or self.token)

    def is_expired(self, *, skew: float = 30.0, now: datetime | None = None) -> bool:
        """Whether the session has expired (or is about to).

        Args:
            skew: Treat the session as expired this many seconds before its
                real expiry, so a request is not started with a session that
                dies mid-flight.
            now: Reference time, defaulting to the current UTC time.

        Returns:
            ``True`` when the session should be renewed. A session without a
            known expiry is treated as valid until the site rejects it.
        """
        if self.expires_at is None:
            return False
        reference = now or utcnow()
        return (self.expires_at - reference).total_seconds() <= skew

    def apply_to(self, session: requests.Session) -> None:
        """Copy this session's cookies onto ``session``.

        Any existing cookie with the same name is replaced, so a stale
        ``ory_session_...`` cannot survive a renewal.

        Args:
            session: The session to modify.
        """
        for cookie in self.cookies:
            session.cookies.set(
                cookie.name,
                cookie.value.reveal(),
                domain=cookie.domain or None,
                path=cookie.path or "/",
            )

    def to_requests_session(self) -> requests.Session:
        """Return a new :class:`requests.Session` carrying this session."""
        session = requests.Session()
        self.apply_to(session)
        return session

    def to_dict(self, *, include_secrets: bool = False) -> dict[str, Any]:
        """Return the session as a JSON-serialisable dictionary.

        Args:
            include_secrets: When ``True``, cookie values and the session token
                are included. The default keeps them redacted.

        Returns:
            A dictionary of plain values.
        """
        return {
            "identity_id": self.identity_id,
            "email": self.email,
            "method": self.method.value,
            "assurance": self.assurance,
            "provider": self.provider,
            "issued_at": _iso(self.issued_at),
            "expires_at": _iso(self.expires_at),
            "expired": self.is_expired(skew=0.0),
            "cookies": [cookie.to_dict(include_secrets=include_secrets) for cookie in self.cookies],
            "token": (
                self.token.reveal()
                if include_secrets and self.token
                else (REDACTED if self.token else None)
            ),
        }


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class AuthStatus:
    """A secret-free summary of an authentication state.

    Attributes:
        valid: Whether a usable session is available.
        method: How the session was obtained, when there is one.
        email: Account e-mail address, when known.
        identity_id: Ory identity id, when known.
        expires_at: Session expiry, when known.
        assurance: Authenticator Assurance Level, when known.
        expired: Whether the session exists but has expired.
    """

    valid: bool = False
    method: AuthMethod | None = None
    email: str | None = None
    identity_id: str | None = None
    expires_at: datetime | None = None
    assurance: str | None = None
    provider: str | None = None
    expired: bool = False

    def __repr__(self) -> str:
        label = self.email or "anonymous"
        return f"AuthStatus({label!r}, valid={self.valid})"

    def to_dict(self) -> dict[str, Any]:
        """Return the status as a JSON-serialisable dictionary."""
        return {
            "valid": self.valid,
            "expired": self.expired,
            "method": self.method.value if self.method else None,
            "email": self.email,
            "identity_id": self.identity_id,
            "expires_at": _iso(self.expires_at),
            "assurance": self.assurance,
            "provider": self.provider,
        }

    @classmethod
    def from_session(
        cls,
        session: AuthSession | None,
        *,
        now: datetime | None = None,
    ) -> AuthStatus:
        """Summarise ``session``.

        Args:
            session: The session to describe, or ``None`` when there is none.
            now: Reference time, defaulting to the current UTC time.

        Returns:
            The status.
        """
        if session is None:
            return cls(valid=False)
        expired = session.is_expired(skew=0.0, now=now)
        return cls(
            valid=not expired,
            expired=expired,
            method=session.method,
            email=session.email,
            identity_id=session.identity_id,
            expires_at=session.expires_at,
            assurance=session.assurance,
            provider=session.provider,
        )


class Authenticator(Protocol):
    """Anything that can turn user input into an :class:`AuthSession`.

    Implementations ship with the library
    (:class:`~humblebundle.KratosAuthenticator`,
    :class:`~humblebundle.CookieAuthenticator`), and the protocol is the seam
    for adding a device-code or refresh-token flow later without touching
    :class:`~humblebundle.SessionManager`, the stores or the client.
    """

    def authenticate(self) -> AuthSession:
        """Perform the sign-in handshake and return a fresh session.

        Returns:
            A usable session.

        Raises:
            humblebundle.AuthenticationError: If the sign-in is rejected.
        """
        ...


def session_from_payload(
    payload: Mapping[str, Any],
    cookies: Iterable[Cookie],
    *,
    method: AuthMethod,
    token: str | None = None,
    provider: str | None = None,
) -> AuthSession:
    """Build an :class:`AuthSession` from a Kratos login or ``whoami`` payload.

    Args:
        payload: The ``session`` object Kratos returns, or a whole login body
            that contains one.
        cookies: Cookies observed on the transport.
        method: How the session was obtained.
        token: Ory session token, when the flow returned one.
        provider: Provider id, when the session came from a third-party sign-in.

    Returns:
        The session.
    """
    block = payload.get("session")
    session = block if isinstance(block, Mapping) else payload
    identity = session.get("identity")
    traits = identity.get("traits") if isinstance(identity, Mapping) else None
    email = traits.get("email") if isinstance(traits, Mapping) else None

    return AuthSession(
        identity_id=_opt_str(identity.get("id")) if isinstance(identity, Mapping) else None,
        email=_opt_str(email),
        expires_at=parse_datetime(session.get("expires_at")),
        issued_at=parse_datetime(session.get("issued_at")),
        method=method,
        assurance=_opt_str(session.get("authenticator_assurance_level")),
        provider=provider,
        cookies=tuple(cookies),
        token=Secret(token) if token else None,
    )


def _opt_str(value: Any) -> str | None:
    """Return ``value`` as a stripped string, or ``None`` when empty."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None
