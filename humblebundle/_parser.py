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
from .exceptions import BundleNotFoundError, PageDataError, StoreProductNotFoundError

__all__ = [
    "FEED_PATH",
    "HtmlSource",
    "Rows",
    "bundle_detail",
    "choice_block",
    "feed_block",
    "find_object",
    "is_age_gate",
    "load_rows",
    "rows_from_flight",
    "rows_from_html",
    "script_paths",
    "search_action_from_script",
    "search_block",
    "store_landing",
    "store_price_block",
    "store_product_detail",
    "store_promotions",
    "store_sections",
]

#: Maps the ``all`` pseudo-category onto the combined bundle feed.
FEED_PATH = {"all": "bundles"}

Rows = dict[str, Any]
Predicate = Callable[[dict[str, Any]], bool]
Scorer = Callable[[dict[str, Any]], int]

#: Matches the JavaScript chunks a Next.js page loads.
_SCRIPT_RE = re.compile(r"/_next/static/chunks/[^\"'\\\s]+\.js")

#: Matches ``createServerReference("<action id>", ... , "searchProducts")``.
_SEARCH_ACTION_RE = re.compile(
    r"createServerReference\)?\(\s*\"([0-9a-fA-F]{40,42})\"[^)]{0,400}?\"searchProducts\""
)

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
        if isinstance(node.get("feedItems"), list) and isinstance(
            node.get("header"), Mapping
        ):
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
    return (
        isinstance(distributions, list)
        and "title" in node
        and ("slug" in node or "key" in node)
    )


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
        lambda node: isinstance(node.get("products"), list)
        and isinstance(node.get("pagination"), Mapping),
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
    match = _SEARCH_ACTION_RE.search(script)
    return match.group(1) if match else None
