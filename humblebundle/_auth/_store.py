"""Where a :class:`~humblebundle.AuthSession` is kept between calls.

The library only ships :class:`MemorySessionStore`, which lasts for the lifetime
of the process. That covers a CLI invocation, a test run and a single-account
service, and it means the library never writes a credential to disk and never
picks a storage backend on the caller's behalf.

Anything longer-lived -- a Discord bot serving many accounts, a worker that
restarts, a scheduler -- implements :class:`SessionStore` against its own
storage (Redis, Postgres, a KMS-encrypted column) and passes it to
:class:`~humblebundle.SessionManager`. That is the whole persistence story, and
it keeps encryption and retention policy in the layer that already owns them.
"""

from __future__ import annotations

import threading
from typing import Protocol, runtime_checkable

from ._models import AuthSession

__all__ = ["MemorySessionStore", "SessionStore"]

#: Key used when a caller does not care about multi-account isolation.
DEFAULT_KEY = "default"


@runtime_checkable
class SessionStore(Protocol):
    """Storage for authenticated sessions, keyed by account.

    Implementations must be safe to call from several threads. A store is free
    to encrypt, expire or audit sessions; the library only ever round-trips the
    value object.
    """

    def load(self, key: str = DEFAULT_KEY) -> AuthSession | None:
        """Return the stored session for ``key``, or ``None``."""
        ...

    def save(self, session: AuthSession, *, key: str = DEFAULT_KEY) -> None:
        """Store ``session`` under ``key``, replacing any previous value."""
        ...

    def delete(self, key: str = DEFAULT_KEY) -> None:
        """Remove the session stored under ``key``, if any."""
        ...


class MemorySessionStore:
    """A thread-safe, process-lifetime :class:`SessionStore`.

    Nothing is written anywhere; the sessions disappear when the process exits.

    Example:
        >>> store = MemorySessionStore()
        >>> store.save(session, key="user-42")
        >>> store.load("user-42") is session
        True
    """

    __slots__ = ("_lock", "_sessions")

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, AuthSession] = {}

    def __repr__(self) -> str:
        return f"MemorySessionStore({len(self._sessions)} session(s))"

    def load(self, key: str = DEFAULT_KEY) -> AuthSession | None:
        """Return the stored session for ``key``, or ``None``."""
        with self._lock:
            return self._sessions.get(key)

    def save(self, session: AuthSession, *, key: str = DEFAULT_KEY) -> None:
        """Store ``session`` under ``key``, replacing any previous value."""
        with self._lock:
            self._sessions[key] = session

    def delete(self, key: str = DEFAULT_KEY) -> None:
        """Remove the session stored under ``key``, if any."""
        with self._lock:
            self._sessions.pop(key, None)

    def clear(self) -> None:
        """Remove every stored session."""
        with self._lock:
            self._sessions.clear()

    def keys(self) -> tuple[str, ...]:
        """Return the keys that currently hold a session."""
        with self._lock:
            return tuple(self._sessions)

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return isinstance(key, str) and key in self._sessions
