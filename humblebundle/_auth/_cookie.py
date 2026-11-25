"""Sign in with a session cookie obtained elsewhere.

This is the zero-password path: the user signs in with their own browser, copies
the session cookie, and hands the value to the library. Nothing sensitive is
typed into the application, which makes it the right option for a shared
service, a CI job or any environment where a password prompt is not acceptable.

The cookie is validated with ``/sessions/whoami`` before it is trusted, so a
stale export fails immediately with a clear message instead of producing
confusing page-parse errors later.

Cookie names
------------
Ory names this cookie after the deployment: ``ory_session_<project-slug>`` on
Ory Network (``ory_session_stoiccohens510ht9xek`` for Humble Bundle) and
``ory_kratos_session`` when self-hosted. The *name* is load-bearing -- a valid
token under the wrong name is refused with ``401`` -- so a pasted ``name=value``
is honoured verbatim, and a bare token is tried against
:data:`~humblebundle._auth._ory.SESSION_COOKIE_NAMES` until one is accepted.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from ..exceptions import AuthenticationError
from ._models import AuthMethod, AuthSession, Secret, session_from_payload
from ._ory import (
    AUTH_BASE_URL,
    COOKIE_DOMAIN,
    DEFAULT_TIMEOUT,
    SESSION_COOKIE_NAMES,
    cookies_from,
    open_session,
    revoke,
    session_token_from,
    whoami,
)

__all__ = ["CookieAuthenticator"]

logger = logging.getLogger(__name__)

_INVALID = (
    "the Humble Bundle session is not valid or has expired; sign in again and copy "
    "a fresh session cookie (ory_session_... on this site) out of your browser"
)

_UNKNOWN_NAME = (
    "that session token is valid, but this deployment answered under none of the known "
    "cookie names ({names}). Paste the whole name=value line from devtools -> "
    "application -> cookies, or pass cookie_name=..."
)


class CookieAuthenticator:
    """Build a session from a cookie exported from a signed-in browser.

    Args:
        cookie: A bare session token, a ``name=value`` pair, or a whole
            ``Cookie`` header such as
            ``"ory_session_abc=xyz; csrf_token_q=1"``. The bare form is
            convenient but ambiguous, so the deployment's cookie names are
            tried until one is accepted.
        cookie_name: Use this name for a bare token instead of probing. Only
            needed when a deployment picks a new name that is not in
            :data:`~humblebundle._auth._ory.SESSION_COOKIE_NAMES`.
        timeout: Per-request timeout in seconds.
        base_url: Ory deployment root, for tests or a mirror.
        session: An existing :class:`requests.Session` to use as transport.

    Example:
        >>> auth = CookieAuthenticator.from_header("ory_session_abc=xyz")
        >>> manager = SessionManager(auth)   # doctest: +SKIP
    """

    def __init__(
        self,
        cookie: str,
        *,
        cookie_name: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        base_url: str = AUTH_BASE_URL,
        session: Any = None,
    ) -> None:
        value = str(cookie or "").strip()
        if value.lower().startswith("cookie:"):
            value = value.split(":", 1)[1].strip()
        if not value:
            raise ValueError("a session cookie value is required")

        self._bare: str | None = None
        if "=" not in value:
            self._bare = value
            self._pairs: tuple[tuple[str, str], ...] = ()
        else:
            self._pairs = _parse_cookie(value)
        self.cookie_name = str(cookie_name or "").strip() or None
        self.timeout = float(timeout)
        self.base_url = base_url.rstrip("/")
        self._session = session

    def __repr__(self) -> str:
        names = [self.cookie_name] if self._bare and self.cookie_name else []
        names = names or [name for name, _ in self._pairs]
        if not names:
            return "CookieAuthenticator(token=***)"
        return f"CookieAuthenticator(cookies={names!r})"

    @property
    def token(self) -> Secret | None:
        """The session token, when one can be identified."""
        if self._bare is not None:
            return Secret(self._bare)
        value = session_token_from(self._pairs)
        return Secret(value) if value is not None else None

    @classmethod
    def from_header(cls, header: str, **options: Any) -> CookieAuthenticator:
        """Build an authenticator from a full ``Cookie`` header value."""
        return cls(header, **options)

    def authenticate(
        self,
        *,
        method: AuthMethod = AuthMethod.COOKIE,
        provider: str | None = None,
    ) -> AuthSession:
        """Validate the cookie and return the resulting session.

        Args:
            method: How to record the session. Defaults to
                :attr:`AuthMethod.COOKIE`. Pass :attr:`AuthMethod.OIDC` when the
                cookie was issued by a third-party sign-in you performed in a
                browser, so the session records where it came from.
            provider: Provider name, when the browser session you copied the
                cookie out of used one.

        Returns:
            The session, with the identity and expiry the site reports.

        Raises:
            AuthenticationError: If the cookie is missing, revoked or expired.
            FetchError: If the deployment cannot be reached.
        """
        session = open_session(self._session)
        if self._bare is not None:
            pairs, status, body = self._probe(session)
        else:
            pairs = self._pairs
            for name, value in pairs:
                session.cookies.set(name, value, domain=COOKIE_DOMAIN, path="/")
            status, body = whoami(session, base_url=self.base_url, timeout=self.timeout)

        if status >= 400 or body.get("active") is False:
            raise AuthenticationError(_INVALID)

        token = session_token_from(pairs)
        auth_session = session_from_payload(
            body,
            cookies_from(session),
            method=method,
            token=token,
            provider=provider,
        )
        logger.debug(
            "restored a session for %s (expires %s)", auth_session.email, auth_session.expires_at
        )
        return auth_session

    def logout(self, token: str) -> bool:
        """Revoke ``token`` server-side.

        Args:
            token: The session token or cookie value.

        Returns:
            ``True`` when the deployment accepted the revocation.
        """
        return revoke(
            open_session(self._session), token, base_url=self.base_url, timeout=self.timeout
        )

    # -- helpers -----------------------------------------------------------

    def _probe(self, session: Any) -> tuple[tuple[tuple[str, str], ...], int, Mapping[str, Any]]:
        """Find the cookie name this deployment accepts for a bare token.

        A valid token under the wrong name is refused, so the only way to use a
        bare token is to learn the name. The candidates are tried in order and
        the first accepted answer wins. When none is accepted the token is
        re-checked with :data:`~humblebundle._auth._ory.SESSION_TOKEN_HEADER`,
        which Ory honours without any cookie at all -- that separates "expired"
        from "renamed cookie" in the error the caller finally sees.

        Args:
            session: Transport to validate against.

        Returns:
            The resolved pairs, and the status and body of the accepted answer.

        Raises:
            AuthenticationError: If the token is rejected, or is valid but no
                known cookie name matches it.
            FetchError: If the deployment cannot be reached.
        """
        token = self._bare or ""
        names = (self.cookie_name,) if self.cookie_name else SESSION_COOKIE_NAMES
        for name in names:
            jar = getattr(session, "cookies", None)
            if jar is not None and hasattr(jar, "clear"):
                jar.clear()
            session.cookies.set(name, token, domain=COOKIE_DOMAIN, path="/")
            status, body = whoami(session, base_url=self.base_url, timeout=self.timeout)
            if status < 400 and body.get("active") is not False:
                logger.debug("the bare token was accepted as %s", name)
                return ((name, token),), status, body

        status, body = whoami(session, token=token, base_url=self.base_url, timeout=self.timeout)
        if status < 400 and body.get("active") is not False:
            raise AuthenticationError(_UNKNOWN_NAME.format(names=", ".join(names)))
        raise AuthenticationError(_INVALID)


def _parse_cookie(value: str) -> tuple[tuple[str, str], ...]:
    """Split a ``Cookie`` header value into ``(name, value)`` pairs.

    Values keep everything after the first ``=``, so a token containing ``=``
    survives, and the caller's cookie name is preserved exactly because the name
    is part of what Ory validates.
    """
    if "=" not in value:
        raise ValueError("a bare token has no name; pass it as name=value")

    pairs: list[tuple[str, str]] = []
    for part in value.split(";"):
        chunk = part.strip()
        if not chunk or "=" not in chunk:
            continue
        name, _, cookie_value = chunk.partition("=")
        name = name.strip()
        if not name or name in dict(pairs):
            continue
        pairs.append((name, cookie_value.strip().strip('"')))
    if not pairs:
        raise ValueError("could not read any cookies from the supplied value")
    return tuple(pairs)
