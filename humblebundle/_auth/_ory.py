"""HTTP primitives for the Ory deployment that fronts humblebundle.com.

Humble Bundle moved account authentication off ``www.humblebundle.com`` to an
Ory (Kratos/Hydra) deployment at :data:`AUTH_BASE_URL`. This module holds the
few requests that deployment needs, and nothing about *when* to make them:
that is :class:`~humblebundle.SessionManager`'s job.

The endpoints used here are:

``GET  /self-service/login/api``
    Start a headless sign-in flow. Unlike the ``browser`` flow, the ``api``
    flow needs no CSRF token, which is what makes scripted sign-in possible.
``GET  /self-service/login/browser``
    Start a browser sign-in flow, which is the only flow that hands out the CSRF
    cookie a browser-originated request needs.
``POST /self-service/login``
    Submit one step of the flow (identifier, then password, then TOTP).
``GET  /sessions/whoami``
    Validate a session and read its identity and expiry.
``POST /self-service/logout/api``
    Revoke a session token server-side.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

import requests

from ..exceptions import FetchError
from ._models import Cookie, Secret

__all__ = [
    "AUTH_BASE_URL",
    "BROWSER_LOGIN_PATH",
    "COOKIE_DOMAIN",
    "DEFAULT_TIMEOUT",
    "ORY_SESSION_COOKIE",
    "SECOND_FACTOR_GROUPS",
    "SESSION_COOKIE_NAMES",
    "SESSION_TOKEN_HEADER",
    "cookies_from",
    "error_messages",
    "flow_action",
    "flow_csrf_token",
    "has_node",
    "has_second_factor",
    "is_session_cookie",
    "node_value",
    "open_session",
    "page_csrf_token",
    "request_json",
    "revoke",
    "second_factor_group",
    "session_token_from",
    "start_browser_flow",
    "start_login_flow",
    "step_up_target",
    "submit_login_step",
    "whoami",
]

logger = logging.getLogger(__name__)

#: Root of the Ory deployment. All paths below are relative to it.
AUTH_BASE_URL = "https://auth.humblebundle.com"

#: Parent domain of every Humble Bundle property, so a session cookie set here
#: is also sent to ``www.humblebundle.com``.
COOKIE_DOMAIN = ".humblebundle.com"

#: Default per-request timeout, in seconds.
DEFAULT_TIMEOUT = 30.0

#: Name of the session cookie on a self-hosted Ory deployment. Kept as the
#: fallback spelling; this deployment uses ``ory_session_<project-slug>``.
ORY_SESSION_COOKIE = "ory_kratos_session"

#: Prefixes that mark a cookie as the account session. Ory Network names the
#: cookie after the project slug (``ory_session_stoiccohens510ht9xek`` here),
#: self-hosted Ory uses ``ory_kratos_session``.
_SESSION_COOKIE_PREFIXES = ("ory_session", "ory_kratos_session")

#: Session cookie names to try, in order, when only a bare token is known.
#: The first entry was read off the live deployment; a new project slug only
#: needs that entry updated, or ``CookieAuthenticator(cookie_name=...)``.
SESSION_COOKIE_NAMES: tuple[str, ...] = (
    "ory_session_stoiccohens510ht9xek",
    ORY_SESSION_COOKIE,
)

#: Header Ory accepts instead of a cookie when the client is not a browser.
#: See ``session.extractToken`` in Ory's ``ManagerHTTP``: it prefers this header
#: over the cookie, which is what makes it name-agnostic.
SESSION_TOKEN_HEADER = "X-Session-Token"

LOGIN_FLOW_PATH = "/self-service/login/api"
BROWSER_LOGIN_PATH = "/self-service/login/browser"
WHOAMI_PATH = "/sessions/whoami"
LOGOUT_PATH = "/self-service/logout/api"

_JSON_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}

#: A rendered flow page is the only place the CSRF token a *browser* flow
#: validates can be read: the flow JSON leaves the node empty, and the
#: ``csrf_token_<hash>`` cookie holds a different string.
_HTML_HEADERS = {"Accept": "text/html,application/xhtml+xml"}
_CSRF_FIELD = re.compile(r'name="csrf_token"[^>]*?value="([^"]+)"', re.IGNORECASE)
_CSRF_FIELD_REVERSED = re.compile(r'value="([^"]+)"[^>]*?name="csrf_token"', re.IGNORECASE)

#: Cookies that belong to Cloudflare or analytics, never to the account.
_IGNORED_COOKIE_PREFIXES = ("__cf", "__cflb", "_ga", "_gid", "_gcl")

#: Node groups that mean "the account has a second factor configured".
SECOND_FACTOR_GROUPS = frozenset({"totp", "webauthn", "lookup_secret", "code"})

#: Second factors a script can satisfy, in preference order, mapped to the field
#: name Kratos expects for the code.
#:
#: ``webauthn`` is deliberately absent: it needs the registered authenticator,
#: so it can only be completed in a browser.
CODE_SECOND_FACTORS: dict[str, str] = {
    "totp": "totp_code",
    "lookup_secret": "lookup_secret",
    "code": "code",
}


def open_session(session: Any = None) -> requests.Session:
    """Return ``session`` when supplied, else a new :class:`requests.Session`."""
    return session if session is not None else requests.Session()


def request_json(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    payload: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
) -> tuple[int, Mapping[str, Any]]:
    """Send a JSON request and return ``(status, body)``.

    Args:
        session: Transport to use.
        method: ``"GET"`` or ``"POST"``.
        url: Absolute URL.
        timeout: Per-request timeout in seconds.
        payload: JSON body for a ``POST``.
        headers: Extra request headers, such as a session token.

    Returns:
        The status code and the decoded body. A body that is not JSON is
        returned as an empty mapping, because the status code carries the
        meaning in that case.

    Raises:
        FetchError: If the request cannot be made at all.
    """
    sent = {**_JSON_HEADERS, **dict(headers or {})}
    try:
        if method == "POST":
            response = session.post(
                url,
                json=dict(payload or {}),
                headers=sent,
                timeout=timeout,
            )
        else:
            response = session.get(url, headers=sent, timeout=timeout)
    except (OSError, requests.RequestException) as exc:
        raise FetchError(f"could not reach {url}: {exc}", url=url) from exc

    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, Mapping):
        body = {}

    logger.debug("%s %s -> HTTP %d", method, url, response.status_code)
    return response.status_code, body


def start_login_flow(
    session: requests.Session,
    *,
    base_url: str = AUTH_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> Mapping[str, Any]:
    """Start a headless sign-in flow.

    Args:
        session: Transport to use.
        base_url: Ory deployment root.
        timeout: Per-request timeout in seconds.

    Returns:
        The flow object, containing ``id`` and ``ui.action``.

    Raises:
        FetchError: If the flow cannot be started.
    """
    url = f"{base_url}{LOGIN_FLOW_PATH}"
    status, body = request_json(session, "GET", url, timeout=timeout)
    ui = body.get("ui")
    if status >= 400 or not isinstance(ui, Mapping):
        raise FetchError(
            f"humblebundle.com could not start a sign-in flow (HTTP {status})",
            url=url,
            status_code=status,
        )
    return body


def start_browser_flow(
    session: requests.Session,
    *,
    base_url: str = AUTH_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    aal: str | None = None,
) -> Mapping[str, Any]:
    """Start a browser sign-in flow, optionally stepping up to ``aal``.

    The browser flow is the one a real sign-in uses, and the only one that ends
    by setting the session cookie Humble Bundle's own pages read. The ``api``
    flow returns a session token and no cookie at all, which is useless against
    ``www.humblebundle.com``.

    Asking for ``aal="aal2"`` while an AAL1 session already exists starts the
    second-factor challenge for that session -- on this deployment that is an
    e-mailed code, sent as a side effect of starting the flow.

    Args:
        session: Transport to use. It must already carry the AAL1 session the
            step-up continues.
        base_url: Ory deployment root.
        timeout: Per-request timeout in seconds.
        aal: Assurance level to require, such as ``"aal2"``.

    Returns:
        The flow object, with ``id``, ``ui.action`` and ``ui.nodes``.

    Raises:
        FetchError: If the flow cannot be started.
    """
    url = f"{base_url}{BROWSER_LOGIN_PATH}"
    if aal:
        url = f"{url}?aal={aal}"
    status, body = request_json(session, "GET", url, timeout=timeout)
    ui = body.get("ui")
    if status >= 400 or not isinstance(ui, Mapping):
        raise FetchError(
            f"humblebundle.com could not start a sign-in flow (HTTP {status})",
            url=url,
            status_code=status,
        )
    return body


def page_csrf_token(html: str) -> str | None:
    """Return the CSRF token embedded in a rendered Ory page.

    Args:
        html: The page source.

    Returns:
        The token, or ``None`` when the page carries none.
    """
    text = html or ""
    for pattern in (_CSRF_FIELD, _CSRF_FIELD_REVERSED):
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def flow_csrf_token(
    session: requests.Session,
    flow: Mapping[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:
    """Return the CSRF token a browser flow will accept.

    The token is taken from the flow's own node when it carries one (the
    ``api`` flow needs none), and otherwise read out of the rendered page.

    Args:
        session: Transport to use.
        flow: A browser flow from :func:`start_browser_flow`.
        timeout: Per-request timeout in seconds.

    Returns:
        The token, or an empty string when none could be found. Ory treats a
        missing token as a rejection, so an empty value is reported rather than
        hidden.

    Raises:
        FetchError: If the page cannot be fetched.
    """
    token = node_value(flow, "csrf_token")
    if token:
        return token
    action = flow_action(flow)
    try:
        response = session.get(action, headers=_HTML_HEADERS, timeout=timeout)
    except (OSError, requests.RequestException) as exc:
        raise FetchError(f"could not reach {action}: {exc}", url=action) from exc
    return page_csrf_token(response.text) or ""


def step_up_target(payload: Mapping[str, Any]) -> str | None:
    """Return the URL of a required second-factor step-up, if there is one.

    Ory answers a password step with ``422 browser_location_change_required``
    when the account may not finish at its current assurance level, and carries
    the challenge URL in ``redirect_browser_to``. That is progress, not a
    rejection -- the password was right and the session already exists at AAL1.

    Args:
        payload: The decoded body of a flow step.

    Returns:
        The step-up URL, or ``None`` when this step needs no second factor.
    """
    redirect = payload.get("redirect_browser_to")
    if not isinstance(redirect, str) or not redirect:
        return None
    if "aal=2" in redirect or "aal=aal2" in redirect:
        return redirect
    return None


def flow_action(flow: Mapping[str, Any]) -> str:
    """Return the URL every step of ``flow`` is posted to.

    Args:
        flow: A login flow from :func:`start_login_flow`.

    Returns:
        The absolute action URL.

    Raises:
        FetchError: If the flow carries no ``ui.action``.
    """
    ui = flow.get("ui")
    action = ui.get("action") if isinstance(ui, Mapping) else None
    if not action:
        raise FetchError("humblebundle.com returned a sign-in flow without an action URL")
    return str(action)


def submit_login_step(
    session: requests.Session,
    action: str,
    payload: Mapping[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, Mapping[str, Any]]:
    """Submit one step of a sign-in flow.

    Args:
        session: Transport to use.
        action: ``ui.action`` of the flow.
        payload: Form fields for this step.
        timeout: Per-request timeout in seconds.

    Returns:
        The status code and the decoded body, which is either the next flow
        state or the completed session.
    """
    return request_json(session, "POST", action, timeout=timeout, payload=payload)


def whoami(
    session: requests.Session,
    *,
    token: str | None = None,
    base_url: str = AUTH_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> tuple[int, Mapping[str, Any]]:
    """Validate the session carried by ``session`` and read its identity.

    Args:
        session: Transport to use.
        token: Session token to send as :data:`SESSION_TOKEN_HEADER`. Ory accepts
            it without any cookie, so it does not matter what this deployment
            named its cookie. It takes precedence over the cookie jar.
        base_url: Ory deployment root.
        timeout: Per-request timeout in seconds.

    Returns:
        The status code and the decoded session body.
    """
    return request_json(
        session,
        "GET",
        f"{base_url}{WHOAMI_PATH}",
        timeout=timeout,
        headers={SESSION_TOKEN_HEADER: token} if token else None,
    )


def revoke(
    session: requests.Session,
    token: str,
    *,
    base_url: str = AUTH_BASE_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> bool:
    """Revoke a session token server-side.

    Args:
        session: Transport to use.
        token: Ory session token, or a session cookie value.
        base_url: Ory deployment root.
        timeout: Per-request timeout in seconds.

    Returns:
        ``True`` when the deployment accepted the revocation.
    """
    url = f"{base_url}{LOGOUT_PATH}"
    try:
        response = session.post(
            url,
            json={"session_token": token},
            headers={**_JSON_HEADERS, "X-Session-Token": token},
            timeout=timeout,
        )
    except (OSError, requests.RequestException) as exc:
        logger.debug("could not revoke the session at %s: %s", url, exc)
        return False
    return response.status_code < 400


def is_session_cookie(name: str) -> bool:
    """Whether ``name`` is the account session cookie, whatever it is called.

    Ory Network names this cookie after the project slug
    (``ory_session_stoiccohens510ht9xek`` here) and self-hosted Ory uses
    ``ory_kratos_session``, so hard-coding one name is wrong on the other.

    Args:
        name: Cookie name to test.

    Returns:
        ``True`` for the session cookie, ``False`` for continuity, CSRF or
        analytics cookies.
    """
    lowered = (name or "").strip().lower()
    return any(
        lowered == prefix or lowered.startswith(prefix + "_") for prefix in _SESSION_COOKIE_PREFIXES
    )


def session_token_from(pairs: Iterable[tuple[str, str]]) -> str | None:
    """Return the session token from parsed cookie pairs.

    Args:
        pairs: ``(name, value)`` pairs read from a pasted cookie or header.

    Returns:
        The session cookie value, or ``None`` when no session cookie is present.
    """
    for name, value in pairs:
        if is_session_cookie(name):
            return value
    return None


def cookies_from(
    session: requests.Session,
    *,
    domain: str = COOKIE_DOMAIN,
) -> tuple[Cookie, ...]:
    """Collect the account cookies from ``session``.

    Cloudflare and analytics cookies are dropped, and every
    ``*.humblebundle.com`` domain is widened to :data:`COOKIE_DOMAIN` so the
    cookie is valid on both ``www`` and ``auth``.

    Args:
        session: Transport to read from.
        domain: Domain to record on each cookie.

    Returns:
        The cookies, de-duplicated by name.
    """
    collected: dict[str, Cookie] = {}
    for cookie in session.cookies:
        name = str(cookie.name or "")
        if not name or name.startswith(_IGNORED_COOKIE_PREFIXES):
            continue
        collected[name] = Cookie(
            name=name,
            value=Secret(str(cookie.value or "")),
            domain=domain,
            path=str(cookie.path or "/") or "/",
            secure=bool(cookie.secure),
            expires=None,
        )
    return tuple(collected.values())


def has_node(flow: Mapping[str, Any], name: str) -> bool:
    """Whether a flow exposes an input node called ``name``."""
    return node_value(flow, name) is not None or any(
        _node_name(node) == name for node in _nodes(flow)
    )


def node_value(flow: Mapping[str, Any], name: str) -> str | None:
    """Return the value of the input node called ``name``, or ``None``."""
    for node in _nodes(flow):
        if _node_name(node) != name:
            continue
        attributes = node.get("attributes")
        if isinstance(attributes, Mapping):
            value = attributes.get("value")
            return None if value is None else str(value)
        return ""
    return None


def error_messages(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Collect the human-readable error messages of a Kratos payload."""
    messages: list[str] = []

    def add(entries: Any) -> None:
        for entry in entries or ():
            if isinstance(entry, Mapping) and entry.get("text"):
                messages.append(str(entry["text"]))

    ui = payload.get("ui")
    if isinstance(ui, Mapping):
        add(ui.get("messages"))
    for node in _nodes(payload):
        add(node.get("messages"))
    error = payload.get("error")
    if isinstance(error, Mapping):
        add([error])
        reason = error.get("reason")
        if reason:
            messages.append(str(reason))

    return tuple(dict.fromkeys(messages))


def has_second_factor(flow: Mapping[str, Any]) -> bool:
    """Whether the flow is waiting for a second factor."""
    for node in _nodes(flow):
        name = _node_name(node) or ""
        group = str(node.get("group") or "")
        if group in SECOND_FACTOR_GROUPS or name in SECOND_FACTOR_GROUPS:
            return True
        if name.startswith("totp"):
            return True
    return False


def second_factor_group(flow: Mapping[str, Any]) -> str | None:
    """Return the second factor the flow is waiting for, or ``None``.

    Returns:
        One of ``"totp"``, ``"lookup_secret"``, ``"code"`` or ``"webauthn"``.
        WebAuthn is preferred over a plain code, so a user who has a security key
        is not silently downgraded.
    """
    found: set[str] = set()
    for node in _nodes(flow):
        name = _node_name(node) or ""
        group = str(node.get("group") or "")
        found.add(group if group in SECOND_FACTOR_GROUPS else name)
        if name.startswith("totp"):
            found.add("totp")
    for candidate in ("webauthn", "totp", "code", "lookup_secret"):
        if candidate in found:
            return candidate
    return None


def _nodes(flow: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    """Yield the input nodes of a flow, skipping malformed entries."""
    ui = flow.get("ui")
    if not isinstance(ui, Mapping):
        return ()
    nodes = ui.get("nodes")
    if not isinstance(nodes, (list, tuple)):
        return ()
    return tuple(node for node in nodes if isinstance(node, Mapping))


def _node_name(node: Mapping[str, Any]) -> str | None:
    """Return the ``name`` attribute of a node."""
    attributes = node.get("attributes")
    if not isinstance(attributes, Mapping):
        return None
    name = attributes.get("name")
    return None if name is None else str(name)
