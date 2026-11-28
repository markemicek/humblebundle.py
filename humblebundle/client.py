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
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote

from ._auth import AuthStatus, KratosAuthenticator, SessionManager
from ._http import HttpClient
from ._parser import (
    FEED_PATH,
    HtmlSource,
    account_identity,
    actions_from_script,
    bundle_detail,
    choice_block,
    feed_block,
    is_age_gate,
    library_block,
    library_item_block,
    library_page_block,
    order_view,
    orders_block,
    rows_from_flight,
    rows_from_html,
    script_paths,
    search_action_from_script,
    search_block,
    signed_urls_block,
    store_landing,
    store_price_block,
    store_product_detail,
    store_promotions,
    store_sections,
    wallet_block,
)
from ._values import BASE_URL, parse_datetime, utcnow
from .download import Downloader, ProgressCallback
from .exceptions import (
    AgeVerificationError,
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    LibraryItemNotFoundError,
    OrderNotFoundError,
    PageDataError,
    SessionExpiredError,
    WishlistUnavailableError,
)
from .logger import get_logger
from .models import (
    MEMBERSHIP_URL,
    Account,
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    DownloadFile,
    DownloadManifest,
    DownloadReport,
    HumbleChoice,
    Library,
    LibraryDownload,
    LibraryItem,
    LibraryKind,
    LibrarySort,
    Order,
    OrderHistory,
    OrderSort,
    ProductCollection,
    Store,
    StoreProductDetail,
    StoreSearch,
    StoreSort,
    Wallet,
)

__all__ = ["AsyncHumbleBundleClient", "HumbleBundleClient"]

_BUNDLE_SECTIONS = ("games", "books", "software", "bundles")

#: RSC "previous state" argument of the store search server action.
_SEARCH_STATE = '[{"success":false,"error":"$undefined"},"$K1"]'

#: RSC "previous state" argument of the library filter server action.
_LIBRARY_STATE = (
    '[{"results":[],"pagination":{"page":1,"totalPages":1,"totalDocs":0},"success":true},"$K1"]'
)

#: Server action names the account features depend on.
LIBRARY_ACTION = "filterUserLibrary"
SIGNED_URLS_ACTION = "getSignedUrlsForEntitlements"
WALLET_ACTION = "walletNavBalanceAction"

#: Pages whose JavaScript bundles register the account actions.
_LIBRARY_SEED_PAGES = ("home/library",)

#: Upper bound for the number of results per store search page.
_MAX_PER_PAGE = 100

#: Upper bound for the number of library items per page (the site allows 500).
_MAX_LIBRARY_PER_PAGE = 500

#: How many library pages :meth:`HumbleBundleClient._resolve_library_id` walks.
_MAX_LIBRARY_PAGES = 10

_BIRTHDATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Matches a library content id (or an order id) anywhere in a string.
_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

logger = get_logger("client")


def _published_files(
    groups: Iterable[LibraryDownload],
) -> tuple[DownloadFile, ...] | None:
    """Return the files ``groups`` already signed, or ``None`` if one is missing.

    Library item pages publish their own signed CDN links, so they are a usable
    fallback when the refresh action refuses.
    """
    files = tuple(entry for group in groups for entry in group.files)
    if not files or any(not entry.url for entry in files):
        return None
    return files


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


def _is_explicit_target(slug_or_url: str) -> bool:
    """Whether the caller named a page rather than a bare bundle name.

    A bare name (``survivalfittest_bundle``) cannot be turned into a URL, so it
    is worth looking up. A path or URL was chosen deliberately and is not.
    """
    text = slug_or_url.strip()
    if text.startswith(("http://", "https://")):
        return True
    path = text.lstrip("/")
    return "/" in path or path.startswith(tuple(_BUNDLE_SECTIONS))


def _store_target(slug_or_url: str) -> str:
    """Turn a store slug, a store path or a URL into a fetchable target.

    Examples:
        >>> _store_target("store")
        'store'
        >>> _store_target("cult-of-the-lamb")
        'store/cult-of-the-lamb'
        >>> _store_target("/store/page/summer-sale")
        'store/page/summer-sale'
    """
    text = slug_or_url.strip()
    if text.startswith(("http://", "https://")):
        return text

    path = text.strip("/")
    if not path:
        return "store"
    if path != "store" and not path.startswith("store/"):
        path = f"store/{path}"
    return path


def _birthdate(value: str, *, label: str) -> str:
    """Validate a ``YYYY-MM-DD`` birthdate and return it unchanged."""
    text = str(value).strip()
    if not _BIRTHDATE_RE.match(text):
        raise ValueError(f"{label} must look like YYYY-MM-DD, got {value!r}")
    return text


def _text_tuple(values: Any) -> tuple[str, ...]:
    """Normalise a filter argument to a tuple of non-empty strings."""
    if values is None:
        return ()
    if isinstance(values, str):
        values = [values]
    cleaned = (str(value).strip() for value in values)
    return tuple(dict.fromkeys(value for value in cleaned if value))


def _optional_method(source: Any, name: str) -> Callable[..., Any] | None:
    """Return ``source.name`` when it is callable, else ``None``."""
    method = getattr(source, name, None)
    return method if callable(method) else None


def _opt_count(value: Any) -> int | None:
    """Return ``value`` as an ``int`` when it looks like a number, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _flatten(tiers: Iterable[Any]) -> ProductCollection[BundleItem]:
    """Flatten bundle tiers into a de-duplicated item collection."""
    items: dict[str, BundleItem] = {}
    for tier in tiers:
        for item in tier.items:
            items[item.key] = item
    return ProductCollection(items)


def _matching_bundles(items: tuple[LibraryItem, ...], query: str) -> tuple[LibraryItem, ...]:
    """Return the bundle entries whose title, subtitle or id contains ``query``.

    The site's bundle list has no search box, so a query is matched locally to
    keep ``library(kind="bundle", query=...)`` behaving like the purchased tab.
    """
    text = str(query or "").strip().casefold()
    if not text:
        return items
    return tuple(
        item
        for item in items
        if text in (item.title or "").casefold()
        or text in (item.subtitle or "").casefold()
        or text in (item.key or "").casefold()
    )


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
        age_gate_birthdate: Birthdate (``YYYY-MM-DD``) sent to the store's age
            gate when a product page is age restricted. ``None`` disables the
            automatic answer, so :meth:`store_product` raises
            :class:`humblebundle.AgeVerificationError` instead.
        store_search_action: Optional override for the Next.js server-action id
            used by :meth:`store_search`. By default the id is discovered from
            the site's JavaScript bundles and cached for the client's lifetime.
        actions: Optional override mapping of account server-action names to
            ids, for example ``{"filterUserLibrary": "60072667..."}``. By
            default each id is discovered from the site's JavaScript bundles the
            first time it is needed and cached for the client's lifetime.
        auth: A :class:`humblebundle.SessionManager` that supplies an
            authenticated session. Public data never needs one; account pages
            do. See :meth:`authenticated` for the one-line form.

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
        age_gate_birthdate: str | None = "1990-01-01",
        store_search_action: str | None = None,
        actions: Mapping[str, str] | None = None,
        auth: SessionManager | None = None,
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
        self._base_url = base_url.rstrip("/")
        birthdate = (
            None
            if age_gate_birthdate is None
            else _birthdate(age_gate_birthdate, label="age_gate_birthdate")
        )
        self._age_gate_birthdate = birthdate
        self._search_action = store_search_action
        self._actions: dict[str, str] = dict(actions or {})
        self._action_pages: set[str] = set()
        self._action_scripts: set[str] = set()
        self._auth = auth
        self._bundles: tuple[LibraryItem, ...] | None = None

    # -- transport ---------------------------------------------------------

    @property
    def http(self) -> HtmlSource:
        """The transport used to fetch pages."""
        return self._http

    @property
    def session(self) -> Any:
        """The underlying :class:`requests.Session`, when there is one."""
        return getattr(self._http, "session", None)

    @property
    def auth(self) -> SessionManager | None:
        """The :class:`humblebundle.SessionManager` behind account requests."""
        return self._auth

    @classmethod
    def authenticated(
        cls,
        email: str,
        password: str,
        *,
        totp: Any = None,
        keep_alive: bool = False,
        **options: Any,
    ) -> HumbleBundleClient:
        """Return a client that signs in with an e-mail address and password.

        The password is used for a single handshake and is not stored: the
        client keeps the resulting session, not the credentials. For a
        password-free setup use :class:`humblebundle.CookieAuthenticator` with
        :class:`humblebundle.SessionManager` instead.

        Args:
            email: Account e-mail address.
            password: Account password.
            totp: Callable returning the current one-time code, when 2FA is on.
            keep_alive: Re-open the session in the background just before it
                expires, so a long-running process never loses it. Nothing is
                written to disk either way; the session lives as long as the
                process (or until :meth:`close` / ``auth.logout()``).
            **options: Forwarded to :class:`HumbleBundleClient`.

        Returns:
            The authenticated client.

        Example:
            >>> client = HumbleBundleClient.authenticated(email, password)  # doctest: +SKIP
        """
        manager = SessionManager(
            KratosAuthenticator(email=email, password=password, totp=totp),
            keep_alive=keep_alive,
        )
        return cls(auth=manager, **options)

    def auth_status(self) -> AuthStatus:
        """Return a secret-free summary of the client's authentication state.

        Returns:
            The status. When no ``auth`` was configured the status reports
            ``valid=False``.
        """
        if self._auth is None:
            return AuthStatus(valid=False)
        return self._auth.status()

    def _prepare_auth(self) -> None:
        """Make sure the transport carries a valid session.

        Raises:
            AuthenticationError: If authentication is configured but the
                transport cannot hold cookies (for example a custom ``source``).
        """
        if self._auth is None:
            return
        session = self.session
        if session is None:
            raise AuthenticationError(
                "authentication requires the default HttpClient; the supplied source has no session"
            )
        self._auth.apply(session)

    def _text(self, target: str) -> str:
        """Fetch a page, authenticating and retrying once on HTTP 401."""
        self._prepare_auth()
        try:
            return self._http.get_text(target)
        except FetchError as exc:
            if self._auth is None or exc.status_code != 401:
                raise
            self._auth.invalidate()
            self._prepare_auth()
            try:
                return self._http.get_text(target)
            except FetchError as retry:
                raise SessionExpiredError(
                    f"humblebundle.com rejected the session for {self.absolute_url(target)}"
                ) from retry

    def _rows(self, target: str) -> dict[str, Any]:
        """Fetch a page and return its resolved React Server Components rows."""
        return rows_from_html(self._text(target), target)

    def absolute_url(self, target: str) -> str:
        """Resolve a site-relative path against the client's base URL.

        Args:
            target: Absolute URL or a site-relative path such as ``"store"``.

        Returns:
            An absolute ``https://`` URL.
        """
        if target.startswith(("http://", "https://")):
            return target
        absolute = _optional_method(self._http, "absolute")
        if absolute is not None:
            return str(absolute(target))
        return f"{self._base_url}/{target.lstrip('/')}"

    def close(self) -> None:
        """Release the underlying HTTP session and stop any keep-alive thread."""
        if self._auth is not None:
            self._auth.stop()
        close = getattr(self._http, "close", None)
        if callable(close):
            close()

    def __enter__(self) -> HumbleBundleClient:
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
            rows = self._rows(path)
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

        requested = str(slug_or_url)
        target = _bundle_target(requested)
        try:
            return self._load_bundle(target, requested)
        except (FetchError, BundleNotFoundError):
            # The site calls a bundle "survival-fittest" but prints its key as
            # "survivalfittest_bundle", so accept the key the user can see.
            resolved = None if _is_explicit_target(requested) else self._lookup_bundle(requested)
            if resolved is None:
                raise
            logger.debug("resolved %r to the bundle page %r", requested, resolved)
            return self._load_bundle(_bundle_target(resolved), requested)

    def _load_bundle(self, target: str, requested: str) -> Bundle:
        """Fetch ``target`` and build the bundle it describes."""
        rows = self._rows(target)
        data = bundle_detail(rows, target)
        return Bundle.from_page(data, requested=requested, client=self)

    def _lookup_bundle(self, name: str) -> str | None:
        """Find a live bundle by key, slug or title and return its page target.

        The bundle feeds are the only place a bundle's key and its slug appear
        together, so this is what lets a caller pass the key that
        :meth:`bundles` printed. Anything going wrong here is deliberately
        swallowed: the caller's original error is the one worth reporting.

        Args:
            name: A bundle key, slug or title, as printed by :meth:`bundles`.

        Returns:
            The page target to retry, or ``None`` when nothing matched.
        """
        wanted = name.strip().casefold()
        if not wanted:
            return None

        for category in _BUNDLE_SECTIONS:
            try:
                found = self.bundles(category)
            except Exception as exc:  # a feed problem must not hide the real error
                logger.debug(
                    "could not read the %s feed while resolving %r: %s", category, name, exc
                )
                continue
            for bundle in found.values():
                names = (bundle.key, bundle.slug, bundle.title)
                if any(candidate and candidate.casefold() == wanted for candidate in names):
                    return bundle.product_url or bundle.url or bundle.slug or bundle.key
        return None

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
        rows = self._rows("membership")
        block = choice_block(rows)

        media_items = [item for item in block.get("mediaItems") or () if isinstance(item, Mapping)]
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

    # -- account pages -----------------------------------------------------

    def _require_session(self) -> None:
        """Make sure an account-only call has a session to work with.

        Raises:
            AuthenticationError: When the client has no signed-in session, which
                is the wrong thing to report as a page-parse failure.
        """
        if self._auth is not None:
            return
        cookies = getattr(self.session, "cookies", None)
        if cookies is not None and len(cookies):
            return
        raise AuthenticationError(
            "this call reads account pages, which need a signed-in session; build the "
            "client with auth=SessionManager(...) or use "
            "HumbleBundleClient.authenticated(email, password)"
        )

    def _action_id(
        self,
        name: str,
        *,
        seeds: tuple[str, ...] = _LIBRARY_SEED_PAGES,
        html: str | None = None,
    ) -> str:
        """Return (and cache) the id of the server action called ``name``.

        Next.js registers server actions with a content hash as the id and the
        exported function name as the last argument. The hash changes with every
        deployment while the name is stable, so the id is read from the site's
        JavaScript bundles the first time it is needed.

        Args:
            name: The exported action name, e.g. ``"filterUserLibrary"``.
            seeds: Pages whose script chunks may register the action.
            html: Already-fetched page HTML to read chunk names from, so callers
                that have the page do not pay for it twice.

        Returns:
            The 40-42 character action id.

        Raises:
            PageDataError: When no scanned bundle registers the action.
        """
        known = self._actions.get(name)
        if known:
            return known

        chunks: list[str] = list(script_paths(html)) if html else []
        for page in seeds:
            if page in self._action_pages:
                continue
            try:
                page_html = self._text(page)
            except FetchError:
                continue
            self._action_pages.add(page)
            chunks.extend(script_paths(page_html))

        for chunk in chunks:
            if chunk in self._action_scripts:
                continue
            self._action_scripts.add(chunk)
            try:
                script = self._text(chunk)
            except FetchError:
                continue
            self._actions.update(actions_from_script(script))

        found = self._actions.get(name)
        if found:
            return found
        raise PageDataError(
            f"could not find the {name!r} server action in the site's JavaScript; "
            "pass actions={'" + name + "': '<id>'} to override it"
        )

    def _post_action_fields(
        self,
        path: str,
        fields: list[tuple[str, str]],
        *,
        action: str,
    ) -> str:
        """POST ordered multipart fields to a Next.js server action."""
        self._prepare_auth()
        post_text = _optional_method(self._http, "post_text")
        if post_text is None:
            raise HumbleBundleError(
                "the transport cannot send POST requests; use the default HttpClient"
            )
        return str(
            post_text(
                path,
                fields,
                headers={
                    "Accept": "text/x-component",
                    "Referer": self.absolute_url(path),
                    "next-action": action,
                },
            )
        )

    def _post_action_body(self, path: str, body: str, *, action: str) -> str:
        """POST a raw JSON body to a Next.js server action."""
        self._prepare_auth()
        post_body = _optional_method(self._http, "post_body")
        if post_body is None:
            raise HumbleBundleError(
                "the transport cannot send POST requests; use the default HttpClient"
            )
        return str(
            post_body(
                path,
                body,
                headers={
                    "Accept": "text/x-component",
                    "Referer": self.absolute_url(path),
                    "next-action": action,
                },
            )
        )

    def wallet(self) -> Wallet:
        """Return the account's store-credit balance.

        Returns:
            A :class:`humblebundle.Wallet` whose :attr:`Wallet.balance` is a
            :class:`humblebundle.Money`.

        Raises:
            AuthenticationError: When the client has no signed-in session.
            PageDataError: When the site answers without a balance.
            FetchError: If the request fails.

        Example:
            >>> wallet = HumbleBundleClient(auth=auth).wallet()  # doctest: +SKIP
            >>> print(wallet.balance)                            # doctest: +SKIP
            12.34 USD
        """
        self._require_session()
        path = "home/library"
        rows = rows_from_flight(
            self._post_action_body(path, "[]", action=self._action_id(WALLET_ACTION)),
            description="the wallet balance",
        )
        return Wallet.from_payload(wallet_block(rows))

    def account(self) -> Account:
        """Return the signed-in account's profile, including the wallet balance.

        Returns:
            A :class:`humblebundle.Account`.

        Raises:
            AuthenticationError: When the client has no signed-in session.
            PageDataError: When the page carries no identity.
            FetchError: If a request fails.
        """
        self._require_session()
        path = "user/settings"
        rows = self._rows(path)
        identity = account_identity(rows)

        wallet: Wallet | None = None
        try:
            wallet = self.wallet()
        except HumbleBundleError as exc:  # a missing balance must not hide the profile
            logger.debug("could not read the wallet balance: %s", exc)

        return Account.from_payload(identity, wallet=wallet, url=self.absolute_url(path))

    def library(
        self,
        *,
        page: int = 1,
        per_page: int = 100,
        sort: LibrarySort | str | None = None,
        query: str = "",
        hide_revealed: bool = False,
        hide_expired: bool = False,
        kind: LibraryKind | str | None = None,
    ) -> Library:
        """Return one page of the signed-in account's library.

        The library page keeps two lists, and ``kind`` chooses between them:

        * **purchased** -- the individual products the account owns. The site
          filters and pages this list through a Next.js server action, so it
          comes from a POST rather than the page HTML.
        * **bundle** -- the bundles the account bought. The site renders this
          from the page payload and never pages it, so every bundle is
          returned at once.
        * **both** (the default) -- the requested page of purchases plus every
          bundle. The site does not page bundles, so they are added to the
          first page only; :attr:`humblebundle.Library.bundles` always holds
          them.

        Args:
            page: Page number, starting at 1.
            per_page: Items per page, between 1 and 500.
            sort: Sort order, as a :class:`humblebundle.LibrarySort`, a value
                such as ``"aToZ"``, or an alias such as ``"a-z"``.
            query: Library search text. An empty string lists everything. The
                site searches titles for ``purchased``; bundle titles are
                matched locally.
            hide_revealed: Leave out items whose keys have been revealed.
            hide_expired: Leave out expired items.
            kind: Which entries to include: ``"both"`` (also ``None`` or
                ``"none"``), ``"purchased"`` (individual products only) or
                ``"bundle"`` (bundle entries only).

        Returns:
            A :class:`humblebundle.Library` for the requested page.

        Raises:
            ValueError: If ``page``, ``per_page``, ``sort`` or ``kind`` is
                invalid.
            AuthenticationError: When the client has no signed-in session.
            PageDataError: When the action cannot be discovered or reports a
                failure.
            FetchError: If a request fails.

        Example:
            >>> library = HumbleBundleClient(auth=auth).library(per_page=5)  # doctest: +SKIP
            >>> len(library), library.total                                 # doctest: +SKIP
            (5, 501)
            >>> bundles = HumbleBundleClient(auth=auth).library(kind="bundle")  # doctest: +SKIP
            >>> len(bundles)                                                    # doctest: +SKIP
            45
        """
        self._require_session()

        page_number = int(page)
        if page_number < 1:
            raise ValueError(f"page must be at least 1, got {page}")
        page_size = int(per_page)
        if not 1 <= page_size <= _MAX_LIBRARY_PER_PAGE:
            raise ValueError(
                f"per_page must be between 1 and {_MAX_LIBRARY_PER_PAGE}, got {per_page}"
            )

        library_kind = LibraryKind.coerce(kind)
        sort_order = LibrarySort.coerce(sort)
        path = "home/library"
        url = self.absolute_url(path)
        text = str(query or "")

        bundles: tuple[LibraryItem, ...] = ()
        if library_kind is not LibraryKind.PURCHASED:
            bundles = _matching_bundles(self.library_bundles(), text)

        if library_kind is LibraryKind.BUNDLE:
            entries = {item.key: item for item in bundles}
            return Library(
                query=text,
                page=1,
                pages=1,
                total=len(entries),
                per_page=len(entries),
                sort=sort_order.value,
                kind=library_kind.value,
                entries=ProductCollection(entries),
                bundles=bundles,
                url=url,
                _client=self,
            )

        fields: list[tuple[str, str]] = [
            ("_1_requestId", "1"),
            ("_1_query", text),
            ("_1_sort", sort_order.value),
            ("_1_cursor", str((page_number - 1) * page_size)),
            ("_1_page", str(page_number)),
            ("_1_limit", str(page_size)),
            ("_1_hideRevealed", "true" if hide_revealed else "false"),
            ("_1_hideExpired", "true" if hide_expired else "false"),
            ("_1_dateExpires", ""),
            ("0", _LIBRARY_STATE),
        ]

        rows = rows_from_flight(
            self._post_action_fields(path, fields, action=self._action_id(LIBRARY_ACTION)),
            description="the library listing",
        )
        block = library_block(rows)
        if block.get("success") is False:
            raise PageDataError(
                "humblebundle.com rejected the library request: "
                f"{block.get('error') or 'unknown error'}"
            )

        library = Library.from_block(
            block,
            query=text,
            page=page_number,
            per_page=page_size,
            sort=sort_order.value,
            kind=library_kind.value,
            bundles=bundles,
            url=url,
            client=self,
        )
        if library_kind is not LibraryKind.BOTH:
            return library

        # The Bundles tab is not paginated, so the entries belong to page 1;
        # the total still counts them so every page reports the same library.
        total = library.total + len(bundles)
        if page_number != 1 or not bundles:
            return replace(library, total=total)

        merged: dict[str, LibraryItem] = dict(library.entries)
        for item in bundles:
            merged.setdefault(item.key, item)
        return replace(library, entries=ProductCollection(merged), total=total)

    def library_bundles(self, *, refresh: bool = False) -> tuple[LibraryItem, ...]:
        """Return the bundle entries the library page lists in its Bundles tab.

        That tab is rendered from the page payload rather than from the filter
        action, so this reads ``home/library`` and caches the result for the
        client's lifetime.

        Args:
            refresh: Read the page again instead of using the cached list.

        Returns:
            The bundle entries, in the order the site lists them. An account
            with no bundles gets an empty tuple.

        Raises:
            AuthenticationError: When the client has no signed-in session.
            FetchError: If a request fails.

        Example:
            >>> for bundle in HumbleBundleClient(auth=auth).library_bundles():  # doctest: +SKIP
            ...     print(bundle.title)
        """
        self._require_session()
        if self._bundles is not None and not refresh:
            return self._bundles

        try:
            rows = self._rows("home/library")
        except PageDataError as exc:
            # A page with no bundle list (for example an older shape, or a
            # transport that returns no flight payload) is not an error here:
            # the purchased listing still works, so treat it as "no bundles".
            logger.debug("the library page carried no bundle list: %s", exc)
            self._bundles = ()
            return self._bundles

        block = library_page_block(rows) or {}
        items: list[LibraryItem] = []
        for entry in block.get("bundleItems") or ():
            if not isinstance(entry, Mapping):
                continue
            item = LibraryItem.from_payload(entry)
            if item is not None:
                items.append(item)

        self._bundles = tuple(items)
        return self._bundles

    def library_item(self, item_or_id: LibraryItem | str) -> LibraryItem:
        """Return one owned item, including its keys and downloadable files.

        Library listings omit the file list, so this reads the item's own page.
        Products live under ``home/library/content/<id>``; a bundle entry is
        served from ``home/library/<id>``, so both are tried.

        Args:
            item_or_id: A :class:`humblebundle.LibraryItem`, an item id, a
                library URL, or the item's title as :meth:`library` prints it.

        Returns:
            The :class:`humblebundle.LibraryItem`.

        Raises:
            ValueError: If no item was named.
            LibraryItemNotFoundError: When the name matches nothing, or the page
                carries no item (for example an item this account does not own).
            AuthenticationError: When the client has no signed-in session.
            FetchError: If a request fails.
        """
        self._require_session()
        target = self._library_target(item_or_id)

        failures: list[str] = []
        for path in (f"home/library/content/{target}", f"home/library/{target}"):
            try:
                rows = self._rows(path)
            except FetchError as exc:
                if exc.status_code == 404:
                    failures.append(path)
                    continue
                raise
            try:
                payload = library_item_block(rows)["userLibraryItem"]
            except LibraryItemNotFoundError:
                failures.append(path)
                continue
            item = LibraryItem.from_payload(payload, key=target)
            if item is not None:
                return item
            failures.append(path)

        raise LibraryItemNotFoundError(
            f"the page for library item {target} carried no item data (tried {', '.join(failures)})"
        )

    def _library_target(self, item_or_id: LibraryItem | str) -> str:
        """Resolve an item, id, URL or title to the id of a library page."""
        if isinstance(item_or_id, LibraryItem):
            return item_or_id.key

        text = str(item_or_id).strip()
        if not text:
            raise ValueError("a library item id, title or URL is required")

        match = _UUID_RE.search(text)
        if match:
            return match.group(0)

        resolved = self._resolve_library_id(text)
        if resolved is not None:
            return resolved
        raise LibraryItemNotFoundError(
            f"{text!r} is not in your library. Run 'library' (or "
            "'library --query ...') and use the ID it prints."
        )

    def _resolve_library_id(self, name: str) -> str | None:
        """Find an owned item by title or id and return its library id.

        The library action filters server-side, so this costs one request for
        the obvious cases and only walks further pages when the query is broad.

        Args:
            name: A title, or part of one, as printed by :meth:`library`.

        Returns:
            The item id, or ``None`` when nothing matched unambiguously.
        """
        wanted = name.strip().casefold()
        if not wanted:
            return None

        # Bundles are listed outside the paged action, so check them first:
        # their titles never appear in a purchased listing.
        for bundle in self.library_bundles():
            if (bundle.title or "").strip().casefold() == wanted:
                return bundle.key

        seen: dict[str, str] = {}
        page = self.library(query=name, per_page=_MAX_LIBRARY_PER_PAGE, kind=LibraryKind.PURCHASED)
        walked = 0
        while True:
            for item in page.values():
                seen[item.key] = item.title or item.key
                names = (item.key, item.title or "", item.subtitle or "")
                if any(candidate.casefold() == wanted for candidate in names if candidate):
                    return item.key
            walked += 1
            if not page.has_next or walked >= _MAX_LIBRARY_PAGES:
                break
            page = page.next_page()

        if len(seen) == 1:
            return next(iter(seen))

        partial = [
            key
            for key, title in seen.items()
            if wanted in title.casefold() or wanted in key.casefold()
        ]
        if len(partial) == 1:
            return partial[0]
        return None

    def download_manifest(
        self,
        item_or_id: LibraryItem | str,
        *,
        download_key: str | None = None,
        platform: str | None = None,
    ) -> DownloadManifest:
        """Return signed download URLs for one owned item.

        Nothing is downloaded: the manifest lists every file with the URL that
        serves it, so the caller decides how and whether to write anything::

            manifest = client.download_manifest("01234567-0000-4000-8000-000000000000")
            for entry in manifest.files:
                print(entry.filename, entry.size, entry.url)

        Args:
            item_or_id: A :class:`humblebundle.LibraryItem`, an item id, a
                library URL, or the item's title.
            download_key: Only include this download group (the
                :attr:`LibraryDownload.key` the item page lists).
            platform: Only include the group for this platform, such as
                ``"windows"`` or ``"audio"``.

        Returns:
            A :class:`humblebundle.DownloadManifest`.

        Raises:
            LibraryItemNotFoundError: When the item cannot be found.
            HumbleBundleError: When the item has no matching downloadable files.
            AuthenticationError: When the client has no signed-in session.
            FetchError: If a request fails.
        """
        item = item_or_id if isinstance(item_or_id, LibraryItem) else self.library_item(item_or_id)
        if not item.downloads:
            reason = (
                "it carries a product key instead" if item.has_keys else "its page lists no files"
            )
            raise HumbleBundleError(
                f"{(item.title or item.key)!r} has nothing to download: {reason}"
            )

        selected = [
            entry
            for entry in item.downloads
            if (download_key is None or entry.key == download_key)
            and (platform is None or (entry.platform or "").casefold() == platform.casefold())
        ]
        if not selected:
            available = ", ".join(entry.key for entry in item.downloads) or "none"
            raise HumbleBundleError(
                f"no download {download_key or platform!r} on {(item.title or item.key)!r}; "
                f"available downloads: {available}"
            )

        path = f"home/library/content/{item.key}"
        # The action is keyed by entitlement ids (the ids of the
        # ``entitlements.downloads`` entries), which is exactly what the site's
        # own download button posts. The page's product id is not accepted.
        entitlement_ids = tuple(
            dict.fromkeys(entry.entitlement_id for entry in selected if entry.entitlement_id)
        ) or (item.key,)
        try:
            rows = rows_from_flight(
                self._post_action_body(
                    path,
                    json.dumps([list(entitlement_ids)]),
                    action=self._action_id(SIGNED_URLS_ACTION, seeds=(*_LIBRARY_SEED_PAGES, path)),
                ),
                description="the signed download URLs",
            )
            block = signed_urls_block(rows)
        except PageDataError:
            # The item page already published signed links for every file, so a
            # refused refresh must not make the item undownloadable.
            published = _published_files(selected)
            if published is None:
                raise
            logger.debug("the signed-URL action refused %s; using its page's links", item.key)
            return DownloadManifest(
                item_id=item.key,
                title=item.title,
                expires_at=None,
                files=published,
                raw={},
            )

        urls_by_key: dict[str, Mapping[str, str]] = {}
        signed = block.get("signedUrls")
        if isinstance(signed, Mapping):
            for by_key in signed.values():
                if not isinstance(by_key, Mapping):
                    continue
                for key, files in by_key.items():
                    if isinstance(files, Mapping):
                        urls_by_key.setdefault(str(key), files)

        wanted = {entry.key for entry in selected}
        expires_at = parse_datetime(block.get("expiresAt"))

        download_files: list[DownloadFile] = []
        for group in item.downloads:
            if group.key not in wanted:
                continue
            urls = urls_by_key.get(group.key) or {}
            for entry in group.files:
                download_files.append(
                    replace(
                        entry,
                        url=urls.get(entry.filename or "") or entry.url,
                        torrent_url=urls.get(f"{entry.filename}.torrent") or entry.torrent_url,
                    )
                )

        return DownloadManifest(
            item_id=item.key,
            title=item.title,
            expires_at=expires_at,
            files=tuple(download_files),
            raw=block,
        )

    def download(
        self,
        item_or_id: LibraryItem | str,
        destination: str | Path,
        *,
        download_key: str | None = None,
        platform: str | None = None,
        files: Iterable[str] | None = None,
        torrent: bool = False,
        overwrite: bool = False,
        verify: bool = True,
        progress: ProgressCallback | None = None,
    ) -> DownloadReport:
        """Download an owned item's files to a directory.

        This is :meth:`download_manifest` followed by
        :meth:`humblebundle.Downloader.save`: the files are streamed into
        ``name.part``, checksummed against the published ``sha1``/``md5``, and
        moved into place only when complete, so an interrupted transfer never
        leaves a truncated file under the real name::

            report = client.download("01234567-0000-4000-8000-000000000000", "./library")
            print(report.saved, report.failed)

        A file that fails is recorded on the report instead of raising, so one
        bad link does not lose the rest of the item.

        Args:
            item_or_id: A :class:`humblebundle.LibraryItem`, an item id, a
                library URL, or the item's title.
            destination: Directory to write into. It is created when missing.
            download_key: Only this download group, as
                :meth:`download_manifest` accepts.
            platform: Only this platform's group.
            files: Filenames or format labels to write. ``None`` writes every
                file the item publishes.
            torrent: Fetch each file's ``.torrent`` instead of the file itself.
            overwrite: Replace files that already exist. When false they are
                counted as skipped and never requested.
            verify: Compare the published checksum after each transfer.
            progress: Called when a file starts, after each chunk, and when it
                finishes, with a :class:`humblebundle.DownloadProgress`.

        Returns:
            A :class:`humblebundle.DownloadReport`.

        Raises:
            LibraryItemNotFoundError: When the item cannot be found.
            HumbleBundleError: When the item has no matching downloadable files.
            DownloadError: When the selection matches nothing, or the site
                returned a file name that would escape ``destination``.
            AuthenticationError: When the client has no signed-in session.
            FetchError: If the request for the signed URLs fails.

        Example:
            >>> client = HumbleBundleClient()                       # doctest: +SKIP
            >>> report = client.download("Album", "./music")      # doctest: +SKIP
            >>> [entry.filename for entry in report.saved]         # doctest: +SKIP
            ['Album.zip']
        """
        manifest = self.download_manifest(
            item_or_id,
            download_key=download_key,
            platform=platform,
        )
        downloader = Downloader(
            self,
            overwrite=overwrite,
            verify=verify,
            progress=progress,
        )
        return downloader.save(manifest, destination, files=files, torrent=torrent)

    def orders(
        self,
        sort: OrderSort | str | None = None,
        *,
        page: int = 1,
    ) -> OrderHistory:
        """Return the account's order history.

        Args:
            sort: How to order the result, as an
                :class:`humblebundle.OrderSort`, a value such as ``"oldest"``,
                or an alias such as ``"date"``. The site renders the history in
                date order and accepts no sort parameter, so the client sorts
                locally.
            page: Page number to fetch, starting at 1.

        Returns:
            An :class:`humblebundle.OrderHistory`.

        Raises:
            ValueError: If ``sort`` is unknown or ``page`` is not positive.
            AuthenticationError: When the client has no signed-in session.
            FetchError: If the page cannot be retrieved.
        """
        self._require_session()
        if page < 1:
            raise ValueError("page must be 1 or greater")

        path = "home/purchases"
        rows = self._rows(path if page == 1 else f"{path}?page={page}")

        block = orders_block(rows) or {}
        orders: list[Order] = []
        for entry in block.get("results") or ():
            if not isinstance(entry, Mapping):
                continue
            order = Order.from_payload(entry)
            if order is not None:
                orders.append(order)

        pagination = block.get("pagination")
        pagination = pagination if isinstance(pagination, Mapping) else {}

        return OrderHistory.from_orders(
            orders,
            sort=sort,
            page=_opt_count(pagination.get("page")) or page,
            pages=_opt_count(pagination.get("totalPages")) or 0,
            total=_opt_count(pagination.get("totalDocs")),
            url=self.absolute_url(path),
            raw=block,
            client=self,
        )

    def order(self, order_number_or_id: str) -> Order:
        """Return one order with its line items, totals and donations.

        Args:
            order_number_or_id: An order number such as ``"TEST000000000000"``
                (with or without the leading ``#``), an order id, an order URL,
                or the summary :meth:`orders` prints.

        Returns:
            The :class:`humblebundle.Order`.

        Raises:
            ValueError: If no order was named.
            OrderNotFoundError: When the account has no such order.
            AuthenticationError: When the client has no signed-in session.
            FetchError: If a page cannot be retrieved.
        """
        self._require_session()

        text = str(order_number_or_id).strip()
        if not text:
            raise ValueError("an order number or order id is required")

        wanted = text.lstrip("#").strip().casefold()
        history: OrderHistory | None = None
        match = _UUID_RE.search(text)
        if match:
            try:
                return self._load_order(match.group(0))
            except (OrderNotFoundError, PageDataError):
                # The order page is optional: the listing carries the same
                # order, so fall back to it before giving up.
                history = self.orders()
                for order in history.values():
                    if order.order_id == match.group(0):
                        return order
                raise

        if history is None:
            history = self.orders()
        for order in history.values():
            names = (order.key, order.order_id or "", order.title or "")
            if not any(candidate.casefold() == wanted for candidate in names if candidate):
                continue
            if order.items:
                return order
            if order.order_id:
                return self._load_order(order.order_id)
            return order

        raise OrderNotFoundError(
            f"{order_number_or_id!r} is not one of the {history.total} orders on this "
            "account; run 'orders' to list them"
        )

    def _load_order(self, order_id: str) -> Order:
        """Fetch one order page and build the order it describes."""
        rows = self._rows(f"home/purchases/{order_id}")
        view = order_view(rows)
        cart = view.get("cart")
        cart = cart if isinstance(cart, Mapping) else {}
        order = Order.from_payload(cart, items=view.get("items"))
        if order is None:
            raise OrderNotFoundError(
                f"the page for order {order_id} carried no order data; "
                "humblebundle.com may have changed its order pages"
            )
        return order

    def wishlist(self) -> NoReturn:
        """Raise, because the Humble Store wishlist is switched off site-wide.

        Raises:
            WishlistUnavailableError: Always. humblebundle.com replaced the
                wishlist with a "Wishlist Will Be Back ASAP" placeholder, so
                there is no data to read.
        """
        raise WishlistUnavailableError(
            "the Humble Store wishlist is unavailable right now: humblebundle.com "
            "serves a 'Wishlist Will Be Back ASAP' placeholder and publishes no "
            "wishlist data"
        )

    # -- store -------------------------------------------------------------

    def store(self, path_or_url: str = "store") -> Store:
        """Return a store page: the landing page, a promotion or a category.

        Args:
            path_or_url: ``"store"`` (the default) for the landing page, a
                promotion path such as ``"store/page/summer-sale"``, a bare slug
                such as ``"cult-of-the-lamb"``, or a full URL.

        Returns:
            A :class:`Store`, which is a mapping of product key to
            :class:`StoreProduct` and also keeps the page's
            :attr:`Store.sections` and :attr:`Store.promotions`.

        Raises:
            ValueError: If ``path_or_url`` is empty.
            FetchError: If the page cannot be retrieved.
            PageDataError: If the page exposes no product data at all.

        Example:
            >>> store = HumbleBundleClient().store()        # doctest: +SKIP
            >>> [section.title for section in store.sections]  # doctest: +SKIP
            ['Featured Deals', ...]
        """
        if not str(path_or_url).strip():
            raise ValueError("a store path or URL is required")

        target = _store_target(str(path_or_url))
        rows = self._rows(target)
        sections = store_sections(rows)
        raw = store_landing(rows)
        if not sections and not raw:
            raise PageDataError(f"{self.absolute_url(target)} does not expose any store products")

        return Store.from_page(
            sections,
            promotions=store_promotions(rows),
            url=self.absolute_url(target),
            raw=raw,
            client=self,
        )

    def store_product(
        self,
        slug_or_url: str,
        *,
        birthdate: str | None = None,
    ) -> StoreProductDetail:
        """Return one store product with everything its page publishes.

        Products with an age restriction are served behind a birthday form.
        The client answers it automatically with
        :attr:`HumbleBundleClient.age_gate_birthdate` (``1990-01-01`` by
        default) by setting the ``age_gate_verified_birthdate`` cookie and
        fetching the page again.

        Args:
            slug_or_url: A slug such as ``"cult-of-the-lamb"``, a path such as
                ``"store/cult-of-the-lamb"``, or a full URL.
            birthdate: Birthdate (``YYYY-MM-DD``) to use for this call only,
                overriding the client default. Pass ``"1990-01-01"`` to accept
                the age gate for one product, or ``None`` to keep the client
                default.

        Returns:
            The :class:`StoreProductDetail`.

        Raises:
            ValueError: If ``slug_or_url`` or ``birthdate`` is invalid.
            AgeVerificationError: If the product is age restricted and no
                automatic answer is possible or accepted.
            StoreProductNotFoundError: If the page has no product detail data.
            FetchError: If a page cannot be retrieved.

        Example:
            >>> game = HumbleBundleClient().store_product("cult-of-the-lamb")
            >>> game.title, game.price.amount  # doctest: +SKIP
            ('Cult of the Lamb', 12.5)
        """
        if not str(slug_or_url).strip():
            raise ValueError("a store product slug or URL is required")

        target = _store_target(str(slug_or_url))
        html = self._text(target)

        if is_age_gate(html):
            chosen = self._age_gate_birthdate if birthdate is None else birthdate
            if chosen is None:
                raise AgeVerificationError(
                    f"{self.absolute_url(target)} is age restricted; pass birthdate=... "
                    "or construct the client with age_gate_birthdate"
                )
            self._verify_age(target, _birthdate(chosen, label="birthdate"))
            html = self._text(target)
            if is_age_gate(html):
                raise AgeVerificationError(
                    f"humblebundle.com still requires age verification for "
                    f"{self.absolute_url(target)}"
                )

        rows = rows_from_html(html, target)
        data = store_product_detail(rows, target)
        pricing = store_price_block(rows, data.get("sku"))
        return StoreProductDetail.from_page(data, pricing=pricing, requested=str(slug_or_url))

    def store_search(
        self,
        query: str = "",
        *,
        page: int = 1,
        per_page: int = 25,
        sort: StoreSort | str | None = None,
        genres: Iterable[str] | str | None = None,
        platforms: Iterable[str] | str | None = None,
        delivery_methods: Iterable[str] | str | None = None,
    ) -> StoreSearch:
        """Search the Humble Store, or browse it when ``query`` is empty.

        Humble Bundle answers searches through a Next.js server action: the
        request is a multipart POST to ``/search`` carrying the action id of the
        current build. The id changes with each deployment, so the client reads
        it from the site's JavaScript bundles the first time and reuses it.

        Args:
            query: Search text. An empty string browses the whole store.
            page: Page number, starting at 1.
            per_page: Results per page, between 1 and 100.
            sort: Sort order, as a :class:`humblebundle.StoreSort`, a value such
                as ``"top-discounts"``, or an alias such as ``"discounts"``.
            genres: Genre refinements such as ``"rpg"``.
            platforms: Platform refinements such as ``"windows"``.
            delivery_methods: Delivery refinements such as ``"steam"``.

        Returns:
            A :class:`StoreSearch` for the requested page.

        Raises:
            ValueError: If ``page``, ``per_page`` or ``sort`` is invalid.
            HumbleBundleError: If the transport cannot send a POST.
            PageDataError: If the action id cannot be discovered, or the site
                reports a failed search.
            FetchError: If a request fails.

        Example:
            >>> results = HumbleBundleClient().store_search("witcher")  # doctest: +SKIP
            >>> results.total, len(results)                            # doctest: +SKIP
            (33, 25)
            >>> results.next_page().titles                             # doctest: +SKIP
            {...}
        """
        page_number = int(page)
        if page_number < 1:
            raise ValueError(f"page must be at least 1, got {page}")
        page_size = int(per_page)
        if not 1 <= page_size <= _MAX_PER_PAGE:
            raise ValueError(f"per_page must be between 1 and {_MAX_PER_PAGE}, got {per_page}")

        sort_order = StoreSort.coerce(sort)
        refinements = {
            name: values
            for name, values in (
                ("genres", _text_tuple(genres)),
                ("platforms", _text_tuple(platforms)),
                ("delivery_methods", _text_tuple(delivery_methods)),
            )
            if values
        }

        fields: list[tuple[str, str]] = [
            ("_1_query", str(query)),
            ("_1_page", str(page_number)),
            ("_1_hitsPerPage", str(page_size)),
        ]
        if refinements:
            filters = {
                "refinementList": {name: list(values) for name, values in refinements.items()}
            }
            fields.append(("_1_filters", json.dumps(filters)))
        if sort_order.request_value:
            fields.append(("_1_sort", sort_order.request_value))
        fields.append(("0", _SEARCH_STATE))

        path = "search"
        if str(query):
            path = f"search?query={quote(str(query))}"
        url = self.absolute_url(path)

        rows = rows_from_flight(
            self._post_fields(
                path,
                fields,
                headers={
                    "Accept": "text/x-component",
                    "Referer": url,
                    "next-action": self._store_search_action_id(),
                },
            )
        )
        block = search_block(rows, str(query))
        if block.get("success") is False:
            raise PageDataError(
                f"humblebundle.com rejected the store search for {query!r}: "
                f"{block.get('error') or 'unknown error'}"
            )

        return StoreSearch.from_page(
            block,
            query=str(query),
            page=page_number,
            per_page=page_size,
            sort=sort_order.value if sort_order.request_value else None,
            refinements=refinements,
            url=url,
            client=self,
        )

    # -- store internals ---------------------------------------------------

    def _verify_age(self, target: str, birthdate: str) -> None:
        """Answer the store's age gate for ``target``."""
        set_cookie = _optional_method(self._http, "set_cookie")
        if set_cookie is None:
            raise AgeVerificationError(
                "the product is age restricted and the transport cannot store the "
                "verification cookie; use the default HttpClient"
            )
        set_cookie("age_gate_verified_birthdate", birthdate)

    def _post_fields(
        self,
        path: str,
        fields: list[tuple[str, str]],
        *,
        headers: Mapping[str, str],
    ) -> str:
        """POST ordered form fields and return the response body."""
        self._prepare_auth()
        post_text = _optional_method(self._http, "post_text")
        if post_text is None:
            raise HumbleBundleError(
                "the transport cannot send POST requests; use the default HttpClient"
            )
        return str(post_text(path, fields, headers=headers))

    def _store_search_action_id(self) -> str:
        """Return (and cache) the current store search server-action id."""
        if self._search_action:
            return self._search_action

        html = self._text("search")
        for chunk in script_paths(html):
            try:
                script = self._text(chunk)
            except FetchError:
                continue
            action = search_action_from_script(script)
            if action:
                self._search_action = action
                return action

        raise PageDataError(
            "could not find the store search action in the site's JavaScript; "
            "pass store_search_action=... to override it"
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

    async def store(self, path_or_url: str = "store") -> Store:
        """Asynchronous version of :meth:`HumbleBundleClient.store`."""
        return await asyncio.to_thread(self._client.store, path_or_url)

    async def store_product(
        self,
        slug_or_url: str,
        *,
        birthdate: str | None = None,
    ) -> StoreProductDetail:
        """Asynchronous version of :meth:`HumbleBundleClient.store_product`."""
        return await asyncio.to_thread(self._client.store_product, slug_or_url, birthdate=birthdate)

    async def store_search(
        self,
        query: str = "",
        *,
        page: int = 1,
        per_page: int = 25,
        sort: StoreSort | str | None = None,
        genres: Iterable[str] | str | None = None,
        platforms: Iterable[str] | str | None = None,
        delivery_methods: Iterable[str] | str | None = None,
    ) -> StoreSearch:
        """Asynchronous version of :meth:`HumbleBundleClient.store_search`."""
        return await asyncio.to_thread(
            self._client.store_search,
            query,
            page=page,
            per_page=per_page,
            sort=sort,
            genres=genres,
            platforms=platforms,
            delivery_methods=delivery_methods,
        )

    async def auth_status(self) -> AuthStatus:
        """Asynchronous version of :meth:`HumbleBundleClient.auth_status`."""
        return self._client.auth_status()

    async def wallet(self) -> Wallet:
        """Asynchronous version of :meth:`HumbleBundleClient.wallet`."""
        return await asyncio.to_thread(self._client.wallet)

    async def account(self) -> Account:
        """Asynchronous version of :meth:`HumbleBundleClient.account`."""
        return await asyncio.to_thread(self._client.account)

    async def library(
        self,
        *,
        page: int = 1,
        per_page: int = 100,
        sort: LibrarySort | str | None = None,
        query: str = "",
        hide_revealed: bool = False,
        hide_expired: bool = False,
        kind: LibraryKind | str | None = None,
    ) -> Library:
        """Asynchronous version of :meth:`HumbleBundleClient.library`."""
        return await asyncio.to_thread(
            self._client.library,
            page=page,
            per_page=per_page,
            sort=sort,
            query=query,
            hide_revealed=hide_revealed,
            hide_expired=hide_expired,
            kind=kind,
        )

    async def library_bundles(self, *, refresh: bool = False) -> tuple[LibraryItem, ...]:
        """Asynchronous version of :meth:`HumbleBundleClient.library_bundles`."""
        return await asyncio.to_thread(self._client.library_bundles, refresh=refresh)

    async def library_item(self, item_or_id: LibraryItem | str) -> LibraryItem:
        """Asynchronous version of :meth:`HumbleBundleClient.library_item`."""
        return await asyncio.to_thread(self._client.library_item, item_or_id)

    async def download_manifest(
        self,
        item_or_id: LibraryItem | str,
        *,
        download_key: str | None = None,
        platform: str | None = None,
    ) -> DownloadManifest:
        """Asynchronous version of :meth:`HumbleBundleClient.download_manifest`."""
        return await asyncio.to_thread(
            self._client.download_manifest,
            item_or_id,
            download_key=download_key,
            platform=platform,
        )

    async def download(
        self,
        item_or_id: LibraryItem | str,
        destination: str | Path,
        *,
        download_key: str | None = None,
        platform: str | None = None,
        files: Iterable[str] | None = None,
        torrent: bool = False,
        overwrite: bool = False,
        verify: bool = True,
        progress: ProgressCallback | None = None,
    ) -> DownloadReport:
        """Asynchronous version of :meth:`HumbleBundleClient.download`."""
        return await asyncio.to_thread(
            self._client.download,
            item_or_id,
            destination,
            download_key=download_key,
            platform=platform,
            files=files,
            torrent=torrent,
            overwrite=overwrite,
            verify=verify,
            progress=progress,
        )

    async def orders(
        self,
        sort: OrderSort | str | None = None,
        *,
        page: int = 1,
    ) -> OrderHistory:
        """Asynchronous version of :meth:`HumbleBundleClient.orders`."""
        return await asyncio.to_thread(self._client.orders, sort, page=page)

    async def order(self, order_number_or_id: str) -> Order:
        """Asynchronous version of :meth:`HumbleBundleClient.order`."""
        return await asyncio.to_thread(self._client.order, order_number_or_id)

    async def wishlist(self) -> NoReturn:
        """Asynchronous version of :meth:`HumbleBundleClient.wishlist`."""
        await asyncio.to_thread(self._client.wishlist)
        raise AssertionError("unreachable: wishlist() always raises")

    def close(self) -> None:
        """Release the underlying HTTP session."""
        self._client.close()

    async def __aenter__(self) -> AsyncHumbleBundleClient:
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        self.close()
