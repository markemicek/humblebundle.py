"""Exception hierarchy used across :mod:`humblebundle`.

Every error raised by this library derives from :class:`HumbleBundleError`, so a
single ``except`` clause is enough to handle the whole surface::

    from humblebundle import HumbleBundleClient, HumbleBundleError

    try:
        bundle = HumbleBundleClient().bundle("survival-fittest")
    except HumbleBundleError as exc:
        print("humblebundle could not complete the request:", exc)

The hierarchy is intentionally flat:

``HumbleBundleError``
    ``FetchError``
        ``RateLimitError``
    ``PageDataError``
        ``BundleNotFoundError``
    ``AuthenticationError``
"""

from __future__ import annotations

__all__ = [
    "AuthenticationError",
    "BundleNotFoundError",
    "FetchError",
    "HumbleBundleError",
    "PageDataError",
    "RateLimitError",
]


class HumbleBundleError(Exception):
    """Base class for every exception raised by :mod:`humblebundle`."""


class FetchError(HumbleBundleError):
    """A request to humblebundle.com failed.

    Raised for connection errors, timeouts and non-success HTTP responses.

    Attributes:
        url: The absolute URL that was requested, when known.
        status_code: HTTP status code, or ``None`` for transport-level errors.
    """

    def __init__(
        self,
        message: str,
        *,
        url: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.status_code = status_code


class RateLimitError(FetchError):
    """humblebundle.com asked us to slow down (HTTP 429)."""


class PageDataError(HumbleBundleError):
    """A page was fetched but did not contain the expected data.

    humblebundle.com is a Next.js application that streams page data inside a
    React Server Components payload. This error means the payload either was
    missing or did not contain the object the client was looking for.
    """


class BundleNotFoundError(PageDataError):
    """The requested bundle page did not expose bundle detail data."""


class AuthenticationError(HumbleBundleError):
    """A sign-in attempt was rejected, or needs a captcha/2FA code."""
