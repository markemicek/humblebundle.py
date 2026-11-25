"""Push a live session's expiry forward, without signing in again.

An Ory session has a lifespan the server owns, and the session cookie is issued
without an expiry of its own -- the browser treats it as session-scoped, but the
*server* decides when the session dies. Once that lifespan is over the cookie is
still there and every request answers ``401``.

Ory exposes exactly one way to move that deadline without asking the human
again::

    PATCH /self-service/session

That endpoint is protected by Ory's CSRF token rather than by an interactive
flow, so an ordinary :class:`requests.Session` can call it: fetch the sign-in
page, read the ``csrf_token`` it embeds, echo that back in ``X-CSRF-Token``, and
Ory answers with the same session carrying a later ``expires_at``. That is what
lets a long-running process -- a bot, a CLI left open in a terminal -- stay
signed in with no browser at all.

Ory stores a *different* string in the ``csrf_token_<hash>`` cookie, so echoing
the cookie value is rejected; the token has to come from the page, which is why
this module reads the HTML rather than the cookie jar.

Not every deployment permits it. Session extension is a setting, and when it is
off Ory answers with an error instead of a session. Every failure here is
therefore reported as ``None`` rather than raised, so the caller can fall back to
signing in again, which always works.

Nothing in this module decides *when* to extend; that is
:class:`~humblebundle.SessionManager`'s job.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import requests

from ._models import AuthSession, Cookie, session_from_payload
from ._ory import (
    AUTH_BASE_URL,
    BROWSER_LOGIN_PATH,
    DEFAULT_TIMEOUT,
    SESSION_TOKEN_HEADER,
    cookies_from,
    is_session_cookie,
    open_session,
    page_csrf_token,
)

__all__ = ["EXTEND_PATH", "extend_session", "page_csrf_token"]

logger = logging.getLogger(__name__)

#: Endpoint that moves a session's expiry forward.
EXTEND_PATH = "/self-service/session"

_HTML_HEADERS = {"Accept": "text/html,application/xhtml+xml"}


def extend_session(
    current: AuthSession,
    *,
    base_url: str = AUTH_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    http: requests.Session | None = None,
) -> AuthSession | None:
    """Ask the deployment to extend ``current`` and return the renewed session.

    Args:
        current: The session to extend. Its cookies (and token, when it has one)
            are sent as the credential.
        base_url: Ory deployment root.
        timeout: Per-request timeout in seconds.
        http: An existing transport to reuse. A fresh one is used by default, so
            the caller's cookies are never disturbed by the CSRF seed request.

    Returns:
        The extended session, or ``None`` when the deployment refused -- because
        it does not allow extension, because the session is already dead, or
        because the request could not be made. ``None`` is not an error: it means
        "sign in again".
    """
    if not current:
        return None

    root = base_url.rstrip("/")
    transport = open_session(http)
    current.apply_to(transport)

    token = _seed_csrf(transport, root=root, timeout=timeout)
    if token is None:
        logger.debug("no CSRF token from %s; the session cannot be extended", root)
        return None

    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": token,
        "Origin": root,
        "Referer": f"{root}/",
    }
    if current.token:
        headers[SESSION_TOKEN_HEADER] = current.token.reveal()

    url = f"{root}{EXTEND_PATH}"
    try:
        response = transport.patch(
            url,
            json={},
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
        )
    except (OSError, requests.RequestException) as exc:
        logger.debug("could not reach %s: %s", url, exc)
        return None

    if response.status_code >= 400:
        logger.debug(
            "the deployment refused to extend the session (HTTP %d): %s",
            response.status_code,
            _reason(response),
        )
        return None

    payload = _json(response)
    renewed_token = payload.get("session_token")
    token_value = (
        str(renewed_token) if renewed_token else (current.token.reveal() if current.token else None)
    )

    return session_from_payload(
        payload,
        cookies=_cookies_after(current, transport),
        method=current.method,
        token=token_value,
        provider=current.provider,
    )


def _seed_csrf(http: requests.Session, *, root: str, timeout: float) -> str | None:
    """Return a CSRF token, reading it off the sign-in page.

    Args:
        http: Transport to use. Its cookie jar is updated in place, which is what
            binds the token to this transport.
        root: Ory deployment root.
        timeout: Per-request timeout in seconds.

    Returns:
        The token, or ``None`` when the page could not be read. The page load is a
        plain ``GET`` that creates a sign-in flow which is never submitted, so it
        has no side effect the user could notice.
    """
    try:
        response = http.get(
            f"{root}{BROWSER_LOGIN_PATH}",
            headers=_HTML_HEADERS,
            timeout=timeout,
        )
    except (OSError, requests.RequestException) as exc:
        logger.debug("could not fetch a CSRF token from %s: %s", root, exc)
        return None

    token = page_csrf_token(response.text)
    if token is None:
        logger.debug("the sign-in page at %s carried no CSRF token", root)
    return token


def _cookies_after(current: AuthSession, http: requests.Session) -> tuple[Cookie, ...]:
    """Return the session cookies to record after an extension attempt.

    Ory may rotate the session cookie while extending. When it does, the jar has
    a new session cookie and that one wins; when it does not, the session's own
    cookies are kept, so a refresh never loses the credential it started with.
    """
    fresh = tuple(cookie for cookie in cookies_from(http) if is_session_cookie(cookie.name))
    if not fresh:
        return current.cookies
    kept = tuple(cookie for cookie in current.cookies if not is_session_cookie(cookie.name))
    return fresh + kept


def _json(response: requests.Response) -> Mapping[str, Any]:
    """Return the response body as a mapping, or an empty one."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, Mapping) else {}


def _reason(response: requests.Response) -> str:
    """Return a short, secret-free description of an error response."""
    error = _json(response).get("error")
    if isinstance(error, Mapping):
        return str(error.get("reason") or error.get("id") or "")[:120]
    return response.text[:120].replace("\n", " ")
