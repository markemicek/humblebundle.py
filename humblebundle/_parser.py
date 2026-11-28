"""Locate the objects the client needs inside humblebundle.com page data.

The RSC reader in :mod:`humblebundle._rsc` returns a dictionary of rows, which
is a graph of nested dictionaries and lists. This module knows *where* the data
we care about lives in that graph:

* category pages expose a ``feedItems`` list;
* a single bundle page exposes ``tiers`` -> ``bundleItems``;
* ``/membership`` exposes the current Humble Choice games through
  ``subscriptionProducts``;
* store pages expose several ``feedItems`` sections, product detail objects and
  a ``products`` + ``pagination`` block for search results.

Nothing here understands the shape of individual products; that is the job of
the models. Keeping "find the block" and "interpret the block" separate makes
both testable without network access.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from ._rsc import extract_flight, find_dict, parse_flight, resolve, walk
from .exceptions import (
    BundleNotFoundError,
    LibraryItemNotFoundError,
    OrderNotFoundError,
    PageDataError,
    StoreProductNotFoundError,
)

__all__ = [
    "FEED_PATH",
    "HtmlSource",
    "Rows",
    "account_identity",
    "action_from_script",
    "actions_from_script",
    "bundle_detail",
    "choice_block",
    "feed_block",
    "find_object",
    "is_age_gate",
    "library_block",
    "library_item_block",
    "library_page_block",
    "load_rows",
    "looks_like_order_list",
    "order_view",
    "orders_block",
    "rows_from_flight",
    "rows_from_html",
    "script_paths",
    "search_action_from_script",
    "search_block",
    "signed_urls_block",
    "store_landing",
    "store_price_block",
    "store_product_detail",
    "store_promotions",
    "store_sections",
    "wallet_block",
]

#: Maps the ``all`` pseudo-category onto the combined bundle feed.
FEED_PATH = {"all": "bundles"}

Rows = dict[str, Any]
Predicate = Callable[[dict[str, Any]], bool]
Scorer = Callable[[dict[str, Any]], int]

#: Matches the JavaScript chunks a Next.js page loads.
_SCRIPT_RE = re.compile(r"/_next/static/chunks/[^\"'\\\s]+\.js")

#: Matches ``createServerReference("<action id>", ...)`` and captures the
#: arguments that follow the id.
#:
#: Next.js registers a server action with a content hash as its id and the
#: exported function name among its arguments. The id changes with every
#: deployment while the name is stable, so the name is what the client looks up.
_ACTION_RE = re.compile(r"createServerReference\)?\(\s*\"([0-9a-fA-F]{40,42})\"([^)]{0,400})\)")

#: Words that appear in a ``createServerReference`` call but name no action.
_ACTION_SENTINELS = frozenset({"callServer", "null", "undefined", "true", "false", "void"})

#: Matches a quoted or bare identifier inside a JavaScript expression.
_ACTION_NAME_RE = re.compile(r"\"([A-Za-z0-9_$.]+)\"|([A-Za-z_$][\w$]*)")

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


class HtmlSource(Protocol):
    """Anything that can return the HTML of a humblebundle.com page.

    :class:`humblebundle._http.HttpClient` is the default implementation. The
    protocol exists so the client can be tested with an in-memory source.

    Only :meth:`get_text` is required. ``post_text`` (used by the store search
    server action) and ``set_cookie`` (used to answer the store's age gate) are
    looked up defensively, so a minimal source still works for the read-only
    part of the API.
    """

    def get_text(self, path_or_url: str) -> str:
        """Return the HTML at ``path_or_url``.

        Args:
            path_or_url: Absolute URL or a site-relative path such as ``"games"``.

        Returns:
            The response body as text.

        Raises:
            humblebundle.FetchError: If the page cannot be retrieved.
        """
        ...


def load_rows(source: HtmlSource, path_or_url: str) -> Rows:
    """Fetch a page and return its fully resolved flight rows.

    Args:
        source: Object that can retrieve page HTML.
        path_or_url: Absolute URL or a site-relative path such as ``"games"``.

    Returns:
        Mapping of row id to resolved value.

    Raises:
        PageDataError: If the page contains no React Server Components payload.
        FetchError: If the page cannot be retrieved.
    """
    return rows_from_html(source.get_text(path_or_url), path_or_url)


def rows_from_html(html: str, path_or_url: str = "the page") -> Rows:
    """Return the resolved flight rows of an already fetched HTML document.

    Args:
        html: Raw HTML of a humblebundle.com page.
        path_or_url: The page that was fetched, used in error messages.

    Returns:
        Mapping of row id to resolved value.

    Raises:
        PageDataError: If the document contains no React Server Components
            payload.
    """
    flight = extract_flight(html)
    if not flight:
        raise PageDataError(
            f"{path_or_url} did not contain a Next.js RSC payload; "
            "humblebundle.com may have changed how it publishes page data"
        )
    return resolve(parse_flight(flight))


def rows_from_flight(flight: str, *, description: str = "the server action response") -> Rows:
    """Return the resolved rows of a raw flight stream.

    Server actions (such as the store search) answer with a bare flight stream
    rather than an HTML document.

    Args:
        flight: The response body of a Next.js server action.
        description: Human-readable name of the response, used in errors.

    Returns:
        Mapping of row id to resolved value.

    Raises:
        PageDataError: If the response is empty or contains no rows.
    """
    if not flight or not flight.strip():
        raise PageDataError(
            f"{description} was empty; humblebundle.com may have changed its page data"
        )
    rows = resolve(parse_flight(flight))
    if not rows:
        raise PageDataError(
            f"{description} did not contain a Next.js RSC payload; "
            "humblebundle.com may have changed its page data"
        )
    return rows


def find_object(
    rows: Rows,
    predicate: Predicate,
    *,
    scoring: Scorer | None = None,
    description: str = "page data",
    error: type[PageDataError] = PageDataError,
) -> Mapping[str, Any]:
    """Return the best matching dictionary in ``rows``, or raise.

    Args:
        rows: Rows returned by :func:`load_rows`.
        predicate: Called with every dictionary; a truthy result marks a
            candidate.
        scoring: Optional score for candidates; the highest score wins.
        description: Human-readable name of the object being searched for, used
            in the error message.
        error: Exception class to raise when nothing matches.

    Returns:
        The best matching dictionary.

    Raises:
        PageDataError: When no candidate is found.
    """
    found = find_dict(rows, predicate, scoring=scoring)
    if found is None:
        raise error(
            f"could not find the expected {description}; "
            "humblebundle.com may have changed its page structure"
        )
    return found


def feed_block(rows: Rows, category: str) -> Mapping[str, Any]:
    """Return the ``feedItems`` block of a category page.

    Args:
        rows: Rows returned by :func:`load_rows` for a category page.
        category: The category that was requested, used in error messages.

    Returns:
        The feed block. Its ``feedItems`` list holds the bundles.
    """
    return find_object(
        rows,
        lambda node: isinstance(node.get("feedItems"), list),
        scoring=lambda node: len(node["feedItems"]),
        description=f"{category} bundle feed",
    )


def choice_block(rows: Rows) -> Mapping[str, Any]:
    """Return the ``subscriptionProducts`` block of the membership page.

    Args:
        rows: Rows returned by :func:`load_rows` for ``/membership``.

    Returns:
        The Humble Choice block. Its ``subscriptionProducts`` list holds the
        games, and ``mediaItems`` holds matching artwork and videos.
    """
    return find_object(
        rows,
        lambda node: isinstance(node.get("subscriptionProducts"), list),
        scoring=lambda node: len(node["subscriptionProducts"]),
        description="Humble Choice products",
    )


def looks_like_bundle_detail(node: Mapping[str, Any]) -> bool:
    """Return ``True`` when ``node`` is the detail object of one bundle page.

    Examples:
        >>> looks_like_bundle_detail({"tiers": [{"bundleItems": []}]})
        True
        >>> looks_like_bundle_detail({"feedItems": []})
        False
    """
    tiers = node.get("tiers")
    if isinstance(tiers, list) and tiers:
        first = tiers[0]
        return isinstance(first, Mapping) and "bundleItems" in first
    return "bundleType" in node and "slug" in node


def bundle_detail(rows: Rows, url: str) -> Mapping[str, Any]:
    """Return the detail object of a bundle page.

    Args:
        rows: Rows returned by :func:`load_rows` for a bundle page.
        url: The bundle that was requested, used in error messages.

    Returns:
        The bundle object, including a ``tiers`` list whose entries hold
        ``bundleItems``.

    Raises:
        BundleNotFoundError: When the page has no bundle detail data.
    """
    return find_object(
        rows,
        looks_like_bundle_detail,
        scoring=lambda node: len(node.get("tiers") or ()) + len(node),
        description=f"bundle data for {url}",
        error=BundleNotFoundError,
    )


# -- store pages -----------------------------------------------------------


def store_sections(rows: Rows) -> tuple[Mapping[str, Any], ...]:
    """Return the product sections of a store page, in page order.

    A store landing page (``/store``) and store promotion pages are built from
    several ``{"header": ..., "feedItems": [...]}`` blocks. Each block is one
    carousel, grid or feed of :class:`humblebundle.StoreProduct` objects.

    Args:
        rows: Rows returned by :func:`load_rows` for a store page.

    Returns:
        The section blocks. An empty tuple means the page had no product
        sections.
    """
    sections: list[Mapping[str, Any]] = []
    seen: set[int] = set()
    for node in walk(rows):
        if not isinstance(node, dict):
            continue
        if id(node) in seen:
            continue
        if isinstance(node.get("feedItems"), list) and isinstance(node.get("header"), Mapping):
            seen.add(id(node))
            sections.append(node)
    return tuple(sections)


def store_landing(rows: Rows) -> Mapping[str, Any] | None:
    """Return the landing block of ``/store`` (the one carrying ``storeLayout``).

    Args:
        rows: Rows returned by :func:`load_rows` for ``/store``.

    Returns:
        The landing block, whose ``feedItems`` hold store promotions, or
        ``None`` when the page has none (for example on a promotion page).
    """

    def is_landing(node: dict[str, Any]) -> bool:
        return bool(node.get("storeLayout")) and isinstance(node.get("feedItems"), list)

    return find_dict(rows, is_landing)


def store_promotions(rows: Rows) -> tuple[Mapping[str, Any], ...]:
    """Return the store promotion cards of a store landing page.

    Args:
        rows: Rows returned by :func:`load_rows` for ``/store``.

    Returns:
        The ``store-promo`` page objects linked from the landing block, in page
        order. Pages without promotions yield an empty tuple.
    """
    landing = store_landing(rows)
    if landing is None:
        return ()

    promotions: list[Mapping[str, Any]] = []
    for entry in landing.get("feedItems") or ():
        if not isinstance(entry, Mapping):
            continue
        value = entry.get("value")
        if not isinstance(value, Mapping) or not value.get("url"):
            continue
        if entry.get("relationTo") == "pages" or value.get("pageType") == "store-promo":
            promotions.append(value)
    return tuple(promotions)


def looks_like_store_product(node: Mapping[str, Any]) -> bool:
    """Return ``True`` when ``node`` is the detail object of a store product.

    Examples:
        >>> looks_like_store_product({"slug": "x", "title": "X", "distributions": []})
        True
        >>> looks_like_store_product({"feedItems": []})
        False
    """
    distributions = node.get("distributions")
    return isinstance(distributions, list) and "title" in node and ("slug" in node or "key" in node)


def store_product_detail(rows: Rows, url: str) -> Mapping[str, Any]:
    """Return the detail object of a store product page.

    Args:
        rows: Rows returned by :func:`load_rows` for a store product page.
        url: The product that was requested, used in error messages.

    Returns:
        The product object, including ``distributions``, pricing and metadata.

    Raises:
        StoreProductNotFoundError: When the page has no product detail data.
    """
    return find_object(
        rows,
        looks_like_store_product,
        scoring=lambda node: len(node) + 10 * len(node.get("distributions") or ()),
        description=f"store product data for {url}",
        error=StoreProductNotFoundError,
    )


def store_price_block(rows: Rows, sku: str | None = None) -> Mapping[str, Any] | None:
    """Return the price block of a store product page.

    Product pages publish prices in a separate object (keyed by ``sku``) rather
    than inside the product object itself::

        {
            "sku": "cultofthelamb_storefront_steam",
            "currentPrice": {"centAmount": 1250, "currencyCode": "USD", ...},
            "basePrice": {"centAmount": 2499, "currencyCode": "USD", ...},
            "isSale": true,
            "validUntil": "2026-12-03T18:00:00.000Z",
        }

    Args:
        rows: Rows returned by :func:`load_rows` for a store product page.
        sku: The SKU of the product being parsed. When supplied, the matching
            block is preferred over the first one found.

    Returns:
        The matching price block, or ``None`` when the page publishes none.
    """

    def is_price(node: dict[str, Any]) -> bool:
        return isinstance(node.get("currentPrice"), Mapping) and "sku" in node

    blocks = [node for node in walk(rows) if isinstance(node, dict) and is_price(node)]
    if not blocks:
        return None
    if sku:
        for block in blocks:
            if block.get("sku") == sku:
                return block
    return blocks[0]


def search_block(rows: Rows, query: str = "") -> Mapping[str, Any]:
    """Return the ``products`` + ``pagination`` block of a search response.

    Args:
        rows: Rows returned by :func:`rows_from_flight` for a search action.
        query: The search text, used in error messages.

    Returns:
        The search block. Its ``products`` list holds product objects,
        ``pagination`` holds the page counters and ``facets`` the filter counts.

    Raises:
        PageDataError: When the response contains no search results block.
    """
    label = f"search results for {query!r}" if query else "store products"
    return find_object(
        rows,
        lambda node: (
            isinstance(node.get("products"), list) and isinstance(node.get("pagination"), Mapping)
        ),
        scoring=lambda node: len(node["products"]),
        description=label,
    )


def is_age_gate(html: str) -> bool:
    """Return ``True`` when ``html`` is Humble Bundle's age-verification page.

    Adult store products are hidden behind a birthday form. The client answers
    it by setting the verification cookie and fetching the page again.

    Args:
        html: Raw HTML of a store product page.

    Returns:
        ``True`` when the document is the age gate instead of the product.
    """
    title = _TITLE_RE.search(html)
    if title and "age verification" in title.group(1).lower():
        return True
    lowered = html.lower()
    return "age-gate" in lowered or "age_gate_verified_birthdate" in lowered


def script_paths(html: str) -> tuple[str, ...]:
    """Return the Next.js script chunks referenced by a page.

    Args:
        html: Raw HTML of a humblebundle.com page.

    Returns:
        Site-relative chunk paths, de-duplicated and in page order.
    """
    return tuple(dict.fromkeys(_SCRIPT_RE.findall(html)))


def action_from_script(script: str, name: str) -> str | None:
    """Return the id of the server action called ``name`` in ``script``.

    Args:
        script: Contents of one ``/_next/static/chunks/...js`` bundle.
        name: The exported action name, e.g. ``"filterUserLibrary"``.

    Returns:
        The 40-42 character action id, or ``None`` when this chunk does not
        register an action with that name.

    Example:
        >>> chunk = 'createServerReference("ab" * 20, f, 0, g, "x")'
        >>> action_from_script(chunk, "x")  # doctest: +SKIP
        'abab...'
    """
    return actions_from_script(script).get(name)


def actions_from_script(script: str) -> dict[str, str]:
    """Return every server action registered by one JavaScript chunk.

    The exported name is the last quoted argument in the call, but minifiers
    leave other identifiers (``callServer``, ``void 0``, helper names) beside it,
    so every non-sentinel name in the call is registered instead of guessing
    which one is the action.

    Args:
        script: Contents of one ``/_next/static/chunks/...js`` bundle.

    Returns:
        Mapping of action name to action id.
    """
    actions: dict[str, str] = {}
    for match in _ACTION_RE.finditer(script):
        action_id, tail = match.group(1), match.group(2)
        for name_match in _ACTION_NAME_RE.finditer(tail):
            name = name_match.group(1) or name_match.group(2)
            if not name or name in _ACTION_SENTINELS or name == action_id:
                continue
            actions.setdefault(name, action_id)
    return actions


def search_action_from_script(script: str) -> str | None:
    """Return the store search server-action id from a JavaScript chunk.

    Next.js registers server actions with ``createServerReference("<id>", ...,
    "searchProducts")``. The id changes with every deployment, so it is read
    from the bundle rather than hard-coded.

    Args:
        script: Contents of one ``/_next/static/chunks/...js`` bundle.

    Returns:
        The 40-42 character action id, or ``None`` when this chunk does not
        register the search action.
    """
    return action_from_script(script, "searchProducts")


# -- account pages ---------------------------------------------------------


def wallet_block(rows: Rows) -> Mapping[str, Any]:
    """Return the wallet balance block of an account page.

    Every signed-in page asks the site for the balance as a server action, which
    answers with ``{"status": "ok", "totalMinor": 1234, "currency": "USD"}``.

    Args:
        rows: Rows returned by :func:`rows_from_flight` for that action.

    Returns:
        The balance block.

    Raises:
        PageDataError: When the response carries no balance.
    """
    return find_object(
        rows,
        lambda node: "totalMinor" in node and "currency" in node,
        description="wallet balance",
    )


def library_block(rows: Rows) -> Mapping[str, Any]:
    """Return the results block of a library listing response.

    The library page filters and pages through a Next.js server action whose
    answer is ``{results: [...], pagination: {...}, success: true}``.

    Args:
        rows: Rows returned by :func:`rows_from_flight` for the library action.

    Returns:
        The listing block.

    Raises:
        PageDataError: When the response has no listing block.
    """
    return find_object(
        rows,
        lambda node: (
            isinstance(node.get("results"), list)
            and isinstance(node.get("pagination"), Mapping)
            and "success" in node
        ),
        scoring=lambda node: len(node["results"]),
        description="library listing",
    )


def library_page_block(rows: Rows) -> Mapping[str, Any] | None:
    """Return the block that carries the library page's own lists.

    The library page renders its *Bundles* tab from the page payload rather
    than from the filter action: the props of the library view hold
    ``bundleItems`` (every bundle the account bought) and, when the account can
    see it, ``vaultItems``. The *Purchased* tab is the paginated action
    response, which :func:`library_block` handles.

    Args:
        rows: Rows returned by :func:`rows_from_flight` for ``home/library``.

    Returns:
        The block with ``bundleItems`` (and ``vaultItems``/``vaultTabVisible``),
        or ``None`` when the page carries no such block (for example when the
        account is not signed in, or the site changes its shape).
    """
    return find_dict(
        rows,
        lambda node: isinstance(node.get("bundleItems"), list) and "vaultTabVisible" in node,
    )


def library_item_block(rows: Rows) -> Mapping[str, Any]:
    """Return the block holding ``userLibraryItem`` on a library item page.

    Args:
        rows: Rows returned by :func:`load_rows` for
            ``/home/library/content/<id>``.

    Returns:
        The detail block, whose ``userLibraryItem`` is the item.

    Raises:
        LibraryItemNotFoundError: When the page carries no library item.
    """
    return find_object(
        rows,
        lambda node: isinstance(node.get("userLibraryItem"), Mapping),
        scoring=lambda node: len(node["userLibraryItem"]),
        description="library item",
        error=LibraryItemNotFoundError,
    )


def looks_like_order_list(node: Mapping[str, Any]) -> bool:
    """Return ``True`` when ``node`` is the order history results block.

    Examples:
        >>> looks_like_order_list({"results": [{"orderNumber": "01ABC"}]})
        True
        >>> looks_like_order_list({"results": [{"products": []}]})
        False
    """
    results = node.get("results")
    if not isinstance(results, list):
        return False
    if results:
        return all(isinstance(entry, Mapping) and "orderNumber" in entry for entry in results)
    # An account with no orders still yields an empty list; require a sibling
    # counter so an unrelated empty "results" array is not mistaken for it.
    return any(key in node for key in ("total", "count", "offset"))


def orders_block(rows: Rows) -> Mapping[str, Any] | None:
    """Return the order history block of ``/home/purchases``, if there is one.

    Args:
        rows: Rows returned by :func:`load_rows` for ``/home/purchases``.

    Returns:
        The block whose ``results`` list holds the orders, or ``None`` when the
        page has no order block at all (for example an account with no orders).
    """
    return find_dict(rows, looks_like_order_list)


def order_view(rows: Rows) -> Mapping[str, Any]:
    """Return the view model of one order page.

    ``/home/purchases/<order-id>`` publishes ``{"items": [...], "cart": {...}}``
    where ``cart`` is the order itself and ``items`` its line items.

    Args:
        rows: Rows returned by :func:`load_rows` for an order page.

    Returns:
        The order view model.

    Raises:
        OrderNotFoundError: When the page carries no order.
    """
    return find_object(
        rows,
        lambda node: isinstance(node.get("cart"), Mapping) and "orderNumber" in node["cart"],
        scoring=lambda node: len(node["cart"]),
        description="order",
        error=OrderNotFoundError,
    )


def account_identity(rows: Rows) -> Mapping[str, Any]:
    """Return the signed-in identity object published by account pages.

    Args:
        rows: Rows returned by :func:`load_rows` for any account page.

    Returns:
        The identity (``id``, ``email``, ``emailVerified``, ``createdAt``,
        ``traits`` and ``metadata``).

    Raises:
        PageDataError: When the page carries no identity.
    """
    return find_object(
        rows,
        lambda node: "emailVerified" in node and "email" in node,
        scoring=lambda node: len(node),
        description="signed-in account",
    )


def signed_urls_block(rows: Rows) -> Mapping[str, Any]:
    """Return the signed-URL block of the download-link action response.

    The action answers with ``{"ok": true, "data": {"signedUrls": {...},
    "expiresAt": "..."}}``; this returns the ``data`` part.

    Args:
        rows: Rows returned by :func:`rows_from_flight` for the action.

    Returns:
        The block holding ``signedUrls`` (keyed by content id, then download
        key, then filename) and ``expiresAt``.

    Raises:
        PageDataError: When the response reports a failure or carries no URLs.
    """
    for row in rows.values():
        if isinstance(row, Mapping) and row.get("ok") is False:
            raise PageDataError(
                "humblebundle.com could not prepare the download links "
                f"({row.get('code') or 'unknown error'})"
            )
    return find_object(
        rows,
        lambda node: isinstance(node.get("signedUrls"), Mapping),
        scoring=lambda node: len(node["signedUrls"]),
        description="signed download URLs",
    )
