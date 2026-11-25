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
        ``StoreProductNotFoundError``
        ``LibraryItemNotFoundError``
        ``OrderNotFoundError``
    ``AgeVerificationError``
    ``WishlistUnavailableError``
    ``DownloadError``
        ``ChecksumMismatchError``
    ``AuthenticationError``
        ``InvalidCredentialsError``
        ``ProviderSignInRequiredError``
        ``SecondFactorRequiredError``
        ``SessionExpiredError``
        ``AccountLockedError``
"""

from __future__ import annotations

__all__ = [
    "AccountLockedError",
    "AgeVerificationError",
    "AuthenticationError",
    "BundleNotFoundError",
    "ChecksumMismatchError",
    "DownloadError",
    "FetchError",
    "HumbleBundleError",
    "InvalidCredentialsError",
    "LibraryItemNotFoundError",
    "OrderNotFoundError",
    "PageDataError",
    "ProviderSignInRequiredError",
    "RateLimitError",
    "SecondFactorRequiredError",
    "SessionExpiredError",
    "StoreProductNotFoundError",
    "WishlistUnavailableError",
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


class StoreProductNotFoundError(PageDataError):
    """The requested store page did not expose store product data."""


class LibraryItemNotFoundError(PageDataError):
    """A library item page did not expose the item, or the item is not owned.

    Library pages need a signed-in session; an unknown or unowned content id is
    served as an empty page rather than a 404, so this error means "this
    account does not own that item".
    """


class OrderNotFoundError(PageDataError):
    """An order number or order id did not match any order on the account."""


class WishlistUnavailableError(HumbleBundleError):
    """The Humble Store wishlist is switched off site-wide.

    Humble Bundle replaced the wishlist with a "Wishlist Will Be Back ASAP"
    placeholder, and there is no endpoint left to read it from. The error is
    raised eagerly so callers can treat it as a capability that is currently
    absent rather than as a parsing failure.
    """


class AgeVerificationError(HumbleBundleError):
    """A store page is age-gated and no birthdate could be supplied.

    Humble Bundle hides adult store products behind a birthday check. The
    client answers it automatically when ``age_gate_birthdate`` is configured;
    this error means the check is still in the way (for example because a
    custom ``source`` cannot store cookies).
    """


class DownloadError(HumbleBundleError):
    """A file could not be downloaded, or the request to download it made no sense.

    Raised for problems that stop a transfer before it starts -- no signed URL, a
    returned file name that would escape the destination, an unusable
    destination, or a transport that cannot stream at all.

    A transfer that starts and then fails is **not** raised: it is recorded as a
    :attr:`humblebundle.DownloadStatus.FAILED` entry on the
    :class:`humblebundle.DownloadReport` so the remaining files are still
    attempted.
    """


class ChecksumMismatchError(DownloadError):
    """A downloaded file did not match the checksum humblebundle.com published.

    The partial file is deleted, so a retry starts from nothing rather than from
    corrupt bytes.
    """


class AuthenticationError(HumbleBundleError):
    """A sign-in attempt was rejected, or needs a captcha/2FA code."""


class InvalidCredentialsError(AuthenticationError):
    """The e-mail/password pair was rejected.

    The message is deliberately generic: Humble Bundle's sign-in flow asks for
    the e-mail address first and reports whether the account exists, so echoing
    the site's reply would let callers enumerate accounts. Treat every rejection
    as "these credentials did not work".
    """


class SecondFactorRequiredError(AuthenticationError):
    """The account has a second factor and no one-time code was supplied.

    Pass ``totp=callable`` (or ``totp`` to
    :meth:`HumbleBundleClient.authenticated`) that returns the current code. The
    callable is used for whichever factor the site asks for: a TOTP code, a
    lookup (backup) code, or an e-mailed/SMS code. A WebAuthn security key cannot
    be scripted at all — use a session cookie instead.
    """


class ProviderSignInRequiredError(AuthenticationError):
    """The account has no password, so a password sign-in cannot work.

    Accounts created through the site's third-party button never get a password
    step. Sign in through the website yourself and pass the resulting session
    cookie to :class:`humblebundle.CookieAuthenticator`.

    Unlike :class:`InvalidCredentialsError`, this message reveals that the
    account exists. That is acceptable here because the caller supplied the
    address and can read it; a service signing in on behalf of untrusted users
    should map it to its own generic error.
    """


class SessionExpiredError(AuthenticationError):
    """A session was valid when stored but was rejected by the site.

    Raised after the manager re-authenticated and the retried request was still
    refused, which usually means the account was signed out elsewhere or the
    session was revoked.
    """


class AccountLockedError(AuthenticationError):
    """The site is throttling sign-ins, or the account is locked.

    The library never retries a rejected password, because repeated attempts are
    what trigger a lockout in the first place.
    """
