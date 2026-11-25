"""The object that owns an authenticated session's lifecycle.

A :class:`SessionManager` ties three things together:

* an :class:`~humblebundle.Authenticator`, which knows *how* to sign in;
* a :class:`~humblebundle.SessionStore`, which knows *where* the session lives;
* the clock, which decides *when* to sign in again.

Everything else -- the client, the CLI, a Discord bot -- asks the manager for a
session and never sees a password. That is the seam that makes one code path work
for a script, a library and a multi-tenant service.

With ``keep_alive=True`` the manager also *maintains* the session: a daemon
thread pushes the expiry forward over HTTP (see :mod:`._refresh` by way of
:meth:`SessionManager.extend`) and only signs in again when the deployment
refuses to extend. A process that runs for days therefore stays signed in
without anybody touching a cookie.

The manager is thread-safe: a single :class:`requests.Session` is not, so the
manager serialises renewal and hands out copies whose cookies it has applied.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Any

import requests

from .._values import utcnow
from ..exceptions import AuthenticationError
from ._models import Authenticator, AuthSession, AuthStatus
from ._ory import AUTH_BASE_URL, DEFAULT_TIMEOUT
from ._refresh import extend_session
from ._store import DEFAULT_KEY, MemorySessionStore, SessionStore

__all__ = ["SessionManager"]

logger = logging.getLogger(__name__)

#: Renew the session this many seconds before the site says it expires.
DEFAULT_REFRESH_SKEW = 60.0

#: How often the keep-alive thread looks at the clock. A tick does no I/O unless
#: the session is inside the refresh window.
DEFAULT_CHECK_INTERVAL = 30.0


class SessionManager:
    """Own one account's authenticated session.

    Args:
        authenticator: How to sign in.
        store: Where to keep the session. Defaults to a fresh
            :class:`~humblebundle.MemorySessionStore`.
        key: Account key used with the store. Use one manager per account and
            give each a distinct key when the store is shared.
        refresh_skew: Renew the session this many seconds before it expires.
        keep_alive: Keep the session alive in the background for as long as the
            manager is open. The thread starts with the first sign-in and stops
            on :meth:`close`, :meth:`logout` or :meth:`stop`.
        check_interval: How often the keep-alive thread checks the clock.
        extend: Set to ``False`` to disable HTTP extension while still keeping
            the session alive; the thread will then re-sign in instead.

    Example:
        >>> manager = SessionManager(KratosAuthenticator(email, password))
        >>> client = HumbleBundleClient(auth=manager)
        >>> manager.status().valid            # doctest: +SKIP
        True

    Example:
        >>> # A service that must never lose the session while it is running.
        >>> manager = SessionManager(auth, keep_alive=True)   # doctest: +SKIP
    """

    def __init__(
        self,
        authenticator: Authenticator,
        *,
        store: SessionStore | None = None,
        key: str = DEFAULT_KEY,
        refresh_skew: float = DEFAULT_REFRESH_SKEW,
        keep_alive: bool = False,
        check_interval: float = DEFAULT_CHECK_INTERVAL,
        extend: bool = True,
    ) -> None:
        if refresh_skew < 0:
            raise ValueError("refresh_skew must be zero or greater")
        if check_interval <= 0:
            raise ValueError("check_interval must be greater than zero")
        self._authenticator = authenticator
        self._store: SessionStore = store if store is not None else MemorySessionStore()
        self._key = str(key)
        self._refresh_skew = float(refresh_skew)
        self._keep_alive = bool(keep_alive)
        self._check_interval = float(check_interval)
        self._allow_extend = bool(extend)
        self._extension_refused = False
        self._lock = threading.RLock()
        self._extend_lock = threading.Lock()
        self._stop = threading.Event()
        self._keeper: threading.Thread | None = None
        self._current: AuthSession | None = None

    def __repr__(self) -> str:
        return f"SessionManager(key={self._key!r}, valid={self.status().valid})"

    # -- public API --------------------------------------------------------

    @property
    def authenticator(self) -> Authenticator:
        """The authenticator used to (re)establish the session."""
        return self._authenticator

    @property
    def key(self) -> str:
        """The store key this manager owns."""
        return self._key

    @property
    def current(self) -> AuthSession | None:
        """The cached session, without validating or renewing it."""
        with self._lock:
            return self._current

    @property
    def started(self) -> bool:
        """Whether the keep-alive thread is running."""
        keeper = self._keeper
        return keeper is not None and keeper.is_alive()

    def ensure_valid(self, *, force: bool = False) -> AuthSession:
        """Return a usable session, signing in when necessary.

        Args:
            force: Ignore the cached and stored sessions and sign in again.

        Returns:
            A session that is not expired (as far as the site reports).

        Raises:
            AuthenticationError: If signing in fails.
        """
        with self._lock:
            previous = self._current
            if force:
                self._current = None
            else:
                current = self._current
                if current is not None and not current.is_expired(skew=self._refresh_skew):
                    self._start_keeper()
                    return current

                stored = self._store.load(self._key)
                if stored is not None and not stored.is_expired(skew=self._refresh_skew):
                    logger.debug("reusing the stored session for %r", self._key)
                    self._current = stored
                    self._start_keeper()
                    return stored

            logger.debug("authenticating %r", self._key)
            try:
                session = self._authenticator.authenticate()
            except BaseException:
                # A failed sign-in must not cost the caller a session that was
                # still working: put the previous one back before re-raising.
                with self._lock:
                    self._current = previous
                raise
            if not session:
                with self._lock:
                    self._current = previous
                raise AuthenticationError("the authenticator returned an empty session")
            self._current = session
            self._store.save(session, key=self._key)
            self._start_keeper()
            return session

    def extend(self) -> bool:
        """Push the current session's expiry forward, without signing in.

        Returns:
            ``True`` when the deployment extended the session and the new expiry
            was stored. ``False`` when there is no session to extend, when
            extension is disabled, or when the deployment refused -- in which
            case a refusal is remembered, so the endpoint is tried once per
            process rather than once per tick.
        """
        if not self._allow_extend or self._extension_refused:
            return False
        with self._lock:
            current = self._current
        if current is None:
            current = self._store.load(self._key)
        if current is None:
            return False
        if not self._extend_lock.acquire(blocking=False):
            return False
        try:
            renewed = extend_session(
                current,
                base_url=self._base_url(),
                timeout=self._timeout(),
            )
        finally:
            self._extend_lock.release()
        if renewed is None:
            self._extension_refused = True
            logger.debug(
                "%s does not extend sessions over HTTP; falling back to signing in",
                self._base_url(),
            )
            return False
        with self._lock:
            self._current = renewed
            self._store.save(renewed, key=self._key)
        logger.debug("extended %r until %s", self._key, renewed.expires_at)
        return True

    def start(self, *, force: bool = False) -> bool:
        """Start keeping the session alive in the background.

        Args:
            force: Start even when the manager was built without
                ``keep_alive=True``.

        Returns:
            ``True`` when this call started the thread, ``False`` when it was
            already running or is not wanted.
        """
        with self._lock:
            if not (self._keep_alive or force):
                return False
            if self._keeper is not None and self._keeper.is_alive():
                return False
            self._stop.clear()
            keeper = threading.Thread(
                target=self._keep,
                name=f"humblebundle-keep-alive-{self._key}",
                daemon=True,
            )
            self._keeper = keeper
        keeper.start()
        logger.debug("keeping %r alive every %gs", self._key, self._check_interval)
        return True

    def stop(self, *, timeout: float = 5.0) -> None:
        """Stop the keep-alive thread, leaving the session untouched.

        Args:
            timeout: How long to wait for the thread to finish, in seconds.
        """
        with self._lock:
            keeper = self._keeper
            self._keeper = None
        self._stop.set()
        if keeper is not None and keeper.is_alive():
            keeper.join(timeout)

    def session(self) -> requests.Session:
        """Return a new :class:`requests.Session` carrying a valid session."""
        return self.ensure_valid().to_requests_session()

    def apply(self, session: requests.Session) -> None:
        """Ensure the session is valid and copy its cookies onto ``session``.

        The client uses this to share one long-lived transport (and therefore
        one connection pool) across calls.

        Args:
            session: The transport to authenticate.
        """
        self.ensure_valid().apply_to(session)

    def invalidate(self) -> None:
        """Forget the session locally so the next call signs in again."""
        with self._lock:
            self._current = None
            self._store.delete(self._key)

    def logout(self) -> bool:
        """Revoke the session server-side and forget it locally.

        Keeping the session alive and logging out are opposites, so this always
        stops the keep-alive thread first.

        Returns:
            ``True`` when the deployment accepted the revocation. Returns
            ``False`` when there was nothing to revoke, or when the
            authenticator cannot revoke a session.
        """
        self.stop()
        with self._lock:
            current = self._current
            self._current = None
            self._store.delete(self._key)

        if current is None or current.token is None:
            return False

        revoke = getattr(self._authenticator, "logout", None)
        if not callable(revoke):
            return False
        try:
            return bool(revoke(current.token.reveal()))
        except Exception as exc:  # revocation is best effort
            logger.debug("could not revoke the session: %s", exc)
            return False

    def status(self) -> AuthStatus:
        """Return a secret-free summary of the current authentication state."""
        with self._lock:
            current = self._current
        if current is None:
            current = self._store.load(self._key)
        return AuthStatus.from_session(current)

    # -- keep-alive --------------------------------------------------------

    def _start_keeper(self) -> None:
        """Start the keep-alive thread after a sign-in, if it is wanted."""
        if self._keep_alive and not self.started:
            self.start()

    def _keep(self) -> None:
        """Run :meth:`_maintain` until :meth:`stop` is called."""
        while not self._stop.wait(self._check_interval):
            try:
                self._maintain()
            except Exception as exc:  # a keeper thread must never die
                logger.debug("could not keep %r alive: %s", self._key, exc)

    def _maintain(self) -> None:
        """Extend the session, or sign in again once it has really expired."""
        with self._lock:
            current = self._current
        if current is None:
            current = self._store.load(self._key)

        if current is None:
            logger.debug("no session for %r; signing in", self._key)
            self.ensure_valid()
            return

        remaining = _remaining(current)
        if remaining is None or remaining > self._refresh_skew:
            return

        if self.extend():
            return
        if remaining <= 0:
            logger.debug("the session for %r expired; signing in again", self._key)
            self.ensure_valid(force=True)

    def _base_url(self) -> str:
        """Return the deployment root the authenticator points at."""
        return str(getattr(self._authenticator, "base_url", "") or "") or AUTH_BASE_URL

    def _timeout(self) -> float:
        """Return the authenticator's per-request timeout."""
        try:
            return float(getattr(self._authenticator, "timeout", DEFAULT_TIMEOUT))
        except (TypeError, ValueError):
            return DEFAULT_TIMEOUT

    # -- context manager ---------------------------------------------------

    def close(self) -> None:
        """Stop keeping the session alive and forget it locally."""
        self.stop()
        self.invalidate()

    def __enter__(self) -> SessionManager:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


def _remaining(session: AuthSession, *, now: datetime | None = None) -> float | None:
    """Return the seconds left on ``session``, or ``None`` when it has no expiry."""
    if session.expires_at is None:
        return None
    return (session.expires_at - (now or utcnow())).total_seconds()
