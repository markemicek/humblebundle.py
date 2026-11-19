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
from typing import Any
from urllib.parse import quote

from requests import RequestException

from ._http import HttpClient
from ._parser import (
    FEED_PATH,
    HtmlSource,
    bundle_detail,
    choice_block,
    feed_block,
    is_age_gate,
    load_rows,
    rows_from_flight,
    rows_from_html,
    script_paths,
    search_action_from_script,
    search_block,
    store_landing,
    store_product_detail,
    store_promotions,
    store_price_block,
    store_sections,
)
from ._values import BASE_URL, utcnow
from .exceptions import (
    AgeVerificationError,
    AuthenticationError,
    FetchError,
    HumbleBundleError,
    PageDataError,
)
from .models import (
    MEMBERSHIP_URL,
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    HumbleChoice,
    ProductCollection,
    Store,
    StoreProductDetail,
    StoreSearch,
    StoreSort,
)

__all__ = ["AsyncHumbleBundleClient", "HumbleBundleClient"]

_BUNDLE_SECTIONS = ("games", "books", "software", "bundles")
_LOGIN_URL = f"{BASE_URL}/login"

#: RSC "previous state" argument of the store search server action.
_SEARCH_STATE = '[{"success":false,"error":"$undefined"},"$K1"]'

#: Upper bound for the number of results per search page.
_MAX_PER_PAGE = 100

_BIRTHDATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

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
        age_gate_birthdate: Birthdate (``YYYY-MM-DD``) sent to the store's age
            gate when a product page is age restricted. ``None`` disables the
            automatic answer, so :meth:`store_product` raises
            :class:`humblebundle.AgeVerificationError` instead.
        store_search_action: Optional override for the Next.js server-action id
            used by :meth:`store_search`. By default the id is discovered from
            the site's JavaScript bundles and cached for the client's lifetime.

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

    # -- transport ---------------------------------------------------------

    @property
    def http(self) -> HtmlSource:
        """The transport used to fetch pages."""
        return self._http

    @property
    def session(self) -> Any:
        """The underlying :class:`requests.Session`, when there is one."""
        return getattr(self._http, "session", None)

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
        rows = load_rows(self._http, target)
        sections = store_sections(rows)
        raw = store_landing(rows)
        if not sections and not raw:
            raise PageDataError(
                f"{self.absolute_url(target)} does not expose any store products"
            )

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
        html = self._http.get_text(target)

        if is_age_gate(html):
            chosen = self._age_gate_birthdate if birthdate is None else birthdate
            if chosen is None:
                raise AgeVerificationError(
                    f"{self.absolute_url(target)} is age restricted; pass birthdate=... "
                    "or construct the client with age_gate_birthdate"
                )
            self._verify_age(target, _birthdate(chosen, label="birthdate"))
            html = self._http.get_text(target)
            if is_age_gate(html):
                raise AgeVerificationError(
                    f"humblebundle.com still requires age verification for "
                    f"{self.absolute_url(target)}"
                )

        rows = rows_from_html(html, target)
        data = store_product_detail(rows, target)
        pricing = store_price_block(rows, data.get("sku"))
        return StoreProductDetail.from_page(
            data, pricing=pricing, requested=str(slug_or_url)
        )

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
                "refinementList": {
                    name: list(values) for name, values in refinements.items()
                }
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

        html = self._http.get_text("search")
        for chunk in script_paths(html):
            try:
                script = self._http.get_text(chunk)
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
        return await asyncio.to_thread(
            self._client.store_product, slug_or_url, birthdate=birthdate
        )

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
