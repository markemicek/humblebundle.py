"""The object-oriented entry point for :mod:`humblebundle`.

:class:`HumbleBundleClient` owns a reusable HTTP transport and returns typed,
immutable models. :class:`AsyncHumbleBundleClient` offers the same API for
``asyncio`` code by running the synchronous calls in a worker thread.

Typical use::

    from humblebundle import HumbleBundleClient

    client = HumbleBundleClient()

    bundles = client.bundles("games")
    for bundle in bundles.values():
        print(bundle.title, bundle.price, bundle.end_date)

    items = client.items("survival-fittest")
    print(items.titles)

The client is safe to reuse; create one per thread, or use the module-level
helpers in :mod:`humblebundle.get` for scripts where a shared default client is
convenient.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from typing import Any

from requests import RequestException

from ._http import HttpClient
from ._parser import FEED_PATH, HtmlSource, bundle_detail, choice_block, feed_block, load_rows
from ._values import BASE_URL, utcnow
from .exceptions import AuthenticationError, FetchError, HumbleBundleError
from .models import (
    MEMBERSHIP_URL,
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    HumbleChoice,
    ProductCollection,
)

__all__ = ["AsyncHumbleBundleClient", "HumbleBundleClient"]

_BUNDLE_SECTIONS = ("games", "books", "software", "bundles")
_LOGIN_URL = f"{BASE_URL}/login"

_LOGIN_HEADERS = {
    "Accept": "application/json",
    "Accept-Charset": "utf-8",
    "Keep-Alive": "true",
    "X-Requested-By": "hb_android_app",
    "User-Agent": "Apache-HttpClient/UNAVAILABLE (java 1.4)",
}


def _coerce_categories(
    categories: Category | str | Iterable[Category | str] | None,
) -> list[Category]:
    """Normalise the ``categories`` argument of :meth:`bundles`."""
    if categories is None:
        return [Category.GAMES]
    if isinstance(categories, Category):
        return [categories]
    if isinstance(categories, str):
        return [Category.coerce(categories)]
    return [Category.coerce(category) for category in categories]


def _bundle_target(slug_or_url: str) -> str:
    """Turn a bundle slug into a fetchable page path or URL."""
    text = slug_or_url.strip()
    if text.startswith(("http://", "https://")):
        return text

    path = text.lstrip("/")
    prefixes = tuple(f"{section}/" for section in _BUNDLE_SECTIONS)
    if not path.startswith(prefixes):
        path = f"games/{path}"
    return path


def _flatten(tiers: Iterable[Any]) -> ProductCollection[BundleItem]:
    """Flatten bundle tiers into a de-duplicated item collection."""
    items: dict[str, BundleItem] = {}
    for tier in tiers:
        for item in tier.items:
            items[item.key] = item
    return ProductCollection(items)


class HumbleBundleClient:
    """Read bundles, bundle contents and Humble Choice games.

    Args:
        timeout: Per-request timeout in seconds.
        retries: Additional attempts for transient network failures.
        user_agent: Override the default browser ``User-Agent``.
        session: An existing :class:`requests.Session` to reuse.
        source: Replace the HTTP transport entirely with any object that has a
            ``get_text(path_or_url)`` method. Useful for testing or for routing
            requests through a proxy or cache.
        base_url: Site root, if you need to point at a mirror.

    Example:
        >>> from humblebundle import HumbleBundleClient
        >>> client = HumbleBundleClient(timeout=10)
        >>> choice = client.choices()
        >>> sorted(choice.titles)[:2]  # doctest: +SKIP
        ['...', '...']
    """

    def __init__(
        self,
        *,
        timeout: float = 30.0,
        retries: int = 3,
        user_agent: str | None = None,
        session: Any = None,
        source: HtmlSource | None = None,
        base_url: str = BASE_URL,
    ) -> None:
        self._http: HtmlSource = (
            source
            if source is not None
            else HttpClient(
                base_url=base_url,
                timeout=timeout,
                retries=retries,
                user_agent=user_agent,
                session=session,
            )
        )

    # -- transport ---------------------------------------------------------

    @property
    def http(self) -> HtmlSource:
        """The transport used to fetch pages."""
        return self._http

    @property
    def session(self) -> Any:
        """The underlying :class:`requests.Session`, when there is one."""
        return getattr(self._http, "session", None)

    def close(self) -> None:
        """Release the underlying HTTP session."""
        close = getattr(self._http, "close", None)
        if callable(close):
            close()

    def __enter__(self) -> "HumbleBundleClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- public API --------------------------------------------------------

    def bundles(
        self,
        categories: Category | str | Iterable[Category | str] | None = None,
    ) -> ProductCollection[Bundle]:
        """Return the live bundles in one or more categories.

        Args:
            categories: One category, an iterable of categories, or ``None`` for
                ``"games"``. See :class:`humblebundle.Category`.

        Returns:
            Mapping of bundle key to :class:`Bundle`. Bundles from different
            categories are merged; the same key always maps to one bundle.

        Raises:
            FetchError: If a feed page cannot be retrieved.
            PageDataError: If a feed page no longer exposes its feed block.

        Example:
            >>> client = HumbleBundleClient()
            >>> books = client.bundles(["books", "software"])  # doctest: +SKIP
            >>> [b.title for b in books.values()]              # doctest: +SKIP
            [...]
        """
        selected = _coerce_categories(categories)
        bundles: dict[str, Bundle] = {}

        for category in selected:
            path = FEED_PATH.get(category.value, category.value)
            rows = load_rows(self._http, path)
            block = feed_block(rows, category.value)
            for feed_item in block.get("feedItems") or ():
                bundle = Bundle.from_feed_item(feed_item, client=self)
                if bundle is not None:
                    bundles[bundle.key] = bundle

        return ProductCollection(bundles)

    def bundle(self, slug_or_url: str) -> Bundle:
        """Return a single bundle, including its pricing tiers.

        Args:
            slug_or_url: A slug such as ``"survival-fittest"``, a site-relative
                path such as ``"books/some-bundle"``, or a full URL.

        Returns:
            The bundle. Its :attr:`Bundle.tiers` are populated, so
            :meth:`Bundle.items` will not make another request.

        Raises:
            ValueError: If ``slug_or_url`` is empty.
            BundleNotFoundError: If the page has no bundle detail data.
            FetchError: If the page cannot be retrieved.

        Example:
            >>> bundle = HumbleBundleClient().bundle("survival-fittest")  # doctest: +SKIP
            >>> bundle.title, len(bundle.tiers)                           # doctest: +SKIP
            ('...', 3)
        """
        if not slug_or_url:
            raise ValueError("a bundle slug or URL is required")

        target = _bundle_target(str(slug_or_url))
        rows = load_rows(self._http, target)
        data = bundle_detail(rows, target)
        return Bundle.from_page(data, requested=str(slug_or_url), client=self)

    def items(self, bundle_or_slug: Bundle | str) -> ProductCollection[BundleItem]:
        """Return the items inside a bundle.

        Args:
            bundle_or_slug: A :class:`Bundle` returned by :meth:`bundle` (its
                tiers are reused, so no request is made) or by :meth:`bundles`
                (one page is fetched), or a bundle slug/URL.

        Returns:
            Mapping of item key to :class:`BundleItem`. When an item appears in
            several tiers it is included once.

        Raises:
            ValueError: If the bundle has no slug or URL to fetch.
            BundleNotFoundError: If the bundle page has no detail data.
            FetchError: If the page cannot be retrieved.

        Example:
            >>> client = HumbleBundleClient()
            >>> items = client.items("survival-fittest")  # doctest: +SKIP
            >>> next(iter(items.values())).title          # doctest: +SKIP
            '...'
        """
        if isinstance(bundle_or_slug, Bundle):
            if bundle_or_slug.tiers:
                return _flatten(bundle_or_slug.tiers)
            target = (
                bundle_or_slug.product_url
                or bundle_or_slug.url
                or bundle_or_slug.slug
                or bundle_or_slug.key
            )
        else:
            target = str(bundle_or_slug)

        if not target:
            raise ValueError("cannot fetch items: the bundle has no slug or URL")
        return _flatten(self.bundle(target).tiers)

    def choices(self, month: str | None = None, year: int | None = None) -> HumbleChoice:
        """Return this month's Humble Choice games.

        Humble Bundle removed the per-month ``/membership/<month>-<year>``
        pages, so only the current month is available. ``month`` and ``year``
        are used as labels on the result and are accepted for backwards
        compatibility.

        Args:
            month: Month label to record on the result (defaults to the current
                month).
            year: Year to record on the result (defaults to the current year).

        Returns:
            A :class:`HumbleChoice`, which is a mapping of game key to
            :class:`ChoiceGame`.

        Raises:
            FetchError: If the membership page cannot be retrieved.
            PageDataError: If the page no longer exposes its products block.

        Example:
            >>> choice = HumbleBundleClient().choices()  # doctest: +SKIP
            >>> for game in choice.values():             # doctest: +SKIP
            ...     print(game.title, game.price)
        """
        rows = load_rows(self._http, "membership")
        block = choice_block(rows)

        media_items = [
            item for item in block.get("mediaItems") or () if isinstance(item, Mapping)
        ]
        games: dict[str, ChoiceGame] = {}
        for product in block.get("subscriptionProducts") or ():
            if not isinstance(product, Mapping):
                continue
            game = ChoiceGame.from_payload(product, media_items=media_items)
            if game is not None:
                games[game.key] = game

        now = utcnow()
        return HumbleChoice(
            month=month or now.strftime("%B"),
            year=year or now.year,
            url=MEMBERSHIP_URL,
            games=games,
            raw=block,
        )

    # -- authentication (optional) ----------------------------------------

    def login(
        self,
        username: str,
        password: str,
        *,
        authy_token: str | None = None,
        recaptcha_challenge: str | None = None,
        recaptcha_response: str | None = None,
    ) -> None:
        """Sign in and keep the resulting cookies on the client's session.

        Public data (bundles, items, Choice) never needs a login. This method
        exists for account-specific pages and mirrors the Humble Bundle Android
        app's endpoints, which means it may additionally require a 2FA token or
        a solved reCAPTCHA challenge.

        Args:
            username: Account e-mail.
            password: Account password.
            authy_token: Authenticator code, when 2FA is enabled.
            recaptcha_challenge: ``recaptcha_challenge_field`` value, if the
                endpoint asks for one.
            recaptcha_response: ``recaptcha_response_field`` value, if the
                endpoint asks for one.

        Raises:
            AuthenticationError: If the credentials are rejected or a captcha
                or 2FA code is required.
            FetchError: If the request itself fails.
            HumbleBundleError: If the client has no HTTP session (for example
                when a custom ``source`` was supplied).
        """
        session = self.session
        if session is None:
            raise HumbleBundleError(
                "login requires the default HttpClient; the supplied source has no session"
            )

        payload = {
            "username": username,
            "password": password,
            "authy_token": authy_token,
            "recaptcha_challenge_field": recaptcha_challenge,
            "recaptcha_response_field": recaptcha_response,
        }
        timeout = getattr(self._http, "timeout", 30.0)

        try:
            session.get(BASE_URL, timeout=timeout)
            response = session.post(
                _LOGIN_URL, headers=_LOGIN_HEADERS, data=payload, timeout=timeout
            )
        except RequestException as exc:
            raise FetchError(f"could not reach humblebundle.com to sign in: {exc}") from exc

        if response.status_code >= 400:
            raise AuthenticationError(
                f"humblebundle.com rejected the sign-in with HTTP {response.status_code}"
            )

        try:
            body = response.json()
        except ValueError:
            body = None

        if isinstance(body, Mapping):
            if body.get("success") is False or body.get("errors"):
                raise AuthenticationError(
                    f"humblebundle.com rejected the sign-in: {body.get('errors') or body}"
                )
            if body.get("requires_captcha") or body.get("captcha_required"):
                raise AuthenticationError(
                    "humblebundle.com requires a reCAPTCHA solution; pass "
                    "recaptcha_challenge and recaptcha_response"
                )
            if body.get("requires_2fa") or body.get("requires_authy"):
                raise AuthenticationError(
                    "humblebundle.com requires a 2FA code; pass authy_token"
                )


class AsyncHumbleBundleClient:
    """Asyncio-friendly wrapper around :class:`HumbleBundleClient`.

    Each call is executed in a worker thread via :func:`asyncio.to_thread`, so
    the synchronous :mod:`requests` transport never blocks the event loop. The
    API mirrors :class:`HumbleBundleClient`, including the ability to pass a
    pre-configured client:

    Args:
        client: An existing :class:`HumbleBundleClient` to delegate to.
        **options: Forwarded to :class:`HumbleBundleClient` when ``client`` is
            not supplied.

    Example:
        >>> import asyncio
        >>> from humblebundle import AsyncHumbleBundleClient
        >>> async def main():
        ...     async with AsyncHumbleBundleClient() as client:
        ...         bundles = await client.bundles("games")
        ...         return bundles.titles
        >>> asyncio.run(main())  # doctest: +SKIP
        {...}
    """

    def __init__(self, client: HumbleBundleClient | None = None, **options: Any) -> None:
        self._client = client if client is not None else HumbleBundleClient(**options)

    @property
    def client(self) -> HumbleBundleClient:
        """The synchronous client doing the work."""
        return self._client

    async def bundles(
        self,
        categories: Category | str | Iterable[Category | str] | None = None,
    ) -> ProductCollection[Bundle]:
        """Asynchronous version of :meth:`HumbleBundleClient.bundles`."""
        return await asyncio.to_thread(self._client.bundles, categories)

    async def bundle(self, slug_or_url: str) -> Bundle:
        """Asynchronous version of :meth:`HumbleBundleClient.bundle`."""
        return await asyncio.to_thread(self._client.bundle, slug_or_url)

    async def items(self, bundle_or_slug: Bundle | str) -> ProductCollection[BundleItem]:
        """Asynchronous version of :meth:`HumbleBundleClient.items`."""
        return await asyncio.to_thread(self._client.items, bundle_or_slug)

    async def choices(self, month: str | None = None, year: int | None = None) -> HumbleChoice:
        """Asynchronous version of :meth:`HumbleBundleClient.choices`."""
        return await asyncio.to_thread(self._client.choices, month, year)

    async def login(self, username: str, password: str, **options: Any) -> None:
        """Asynchronous version of :meth:`HumbleBundleClient.login`."""
        await asyncio.to_thread(self._client.login, username, password, **options)

    def close(self) -> None:
        """Release the underlying HTTP session."""
        self._client.close()

    async def __aenter__(self) -> "AsyncHumbleBundleClient":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        self.close()
