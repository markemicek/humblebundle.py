"""Authentication for humblebundle.com.

Humble Bundle moved account sign-in to an Ory (Kratos) deployment at
``auth.humblebundle.com``. This package wraps that deployment in three small
pieces that can be combined -- or replaced independently:

:class:`~humblebundle.Authenticator`
    *How* to sign in. Ships with
    :class:`~humblebundle.KratosAuthenticator` (e-mail + password + optional
    TOTP) and :class:`~humblebundle.CookieAuthenticator` (a session exported
    from a browser, so no password is typed into your application).
:class:`~humblebundle.SessionStore`
    *Where* the session lives. The library ships a process-lifetime
    :class:`~humblebundle.MemorySessionStore`; persistent storage is injected by
    the caller.
:class:`~humblebundle.SessionManager`
    *When* to renew. Owns the session, validates it, and hands out a
    :class:`requests.Session` that is safe to use. With ``keep_alive=True`` it
    also extends the session over HTTP in the background, so a long-running
    process never has to sign in again.

Typical use::

    from humblebundle import HumbleBundleClient, KratosAuthenticator, SessionManager

    creds = KratosAuthenticator(email="me@example.com", password="...")
    auth = SessionManager(creds, keep_alive=True)
    client = HumbleBundleClient(auth=auth)

Passwords are never stored: the manager keeps the resulting session, and the
password is only referenced by the authenticator that performs the handshake.

Two ways in are supported, and both are headless:

* e-mail + password (+ an optional one-time code) through
  :class:`~humblebundle.KratosAuthenticator`;
* a session cookie you already hold, through
  :class:`~humblebundle.CookieAuthenticator` -- for an account with no password,
  or for a security-key (WebAuthn) account, where you sign in with a browser
  yourself and copy the cookie out.
"""

from ._cookie import CookieAuthenticator
from ._kratos import KratosAuthenticator
from ._manager import SessionManager
from ._models import (
    Authenticator,
    AuthMethod,
    AuthSession,
    AuthStatus,
    Cookie,
    Credentials,
    Secret,
)
from ._ory import AUTH_BASE_URL, COOKIE_DOMAIN, ORY_SESSION_COOKIE
from ._store import MemorySessionStore, SessionStore

__all__ = [
    "AUTH_BASE_URL",
    "COOKIE_DOMAIN",
    "ORY_SESSION_COOKIE",
    "AuthMethod",
    "AuthSession",
    "AuthStatus",
    "Authenticator",
    "Cookie",
    "CookieAuthenticator",
    "Credentials",
    "KratosAuthenticator",
    "MemorySessionStore",
    "Secret",
    "SessionManager",
    "SessionStore",
]
