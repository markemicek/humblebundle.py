"""Locate the objects the client needs inside humblebundle.com page data.

The RSC reader in :mod:`humblebundle._rsc` returns a dictionary of rows, which
is a graph of nested dictionaries and lists. This module knows *where* the data
we care about lives in that graph:

* category pages expose a ``feedItems`` list;
* a single bundle page exposes ``tiers`` -> ``bundleItems``;
* ``/membership`` exposes the current Humble Choice games through
  ``subscriptionProducts``.

Nothing here understands the shape of individual products; that is the job of
the models. Keeping "find the block" and "interpret the block" separate makes
both testable without network access.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from ._rsc import extract_flight, find_dict, parse_flight, resolve
from .exceptions import BundleNotFoundError, PageDataError

__all__ = [
    "FEED_PATH",
    "HtmlSource",
    "Rows",
    "bundle_detail",
    "choice_block",
    "feed_block",
    "find_object",
    "load_rows",
]

#: Maps the ``all`` pseudo-category onto the combined bundle feed.
FEED_PATH = {"all": "bundles"}

Rows = dict[str, Any]
Predicate = Callable[[dict[str, Any]], bool]
Scorer = Callable[[dict[str, Any]], int]


class HtmlSource(Protocol):
    """Anything that can return the HTML of a humblebundle.com page.

    :class:`humblebundle._http.HttpClient` is the default implementation. The
    protocol exists so the client can be tested with an in-memory source.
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
    html = source.get_text(path_or_url)
    flight = extract_flight(html)
    if not flight:
        raise PageDataError(
            f"{path_or_url} did not contain a Next.js RSC payload; "
            "humblebundle.com may have changed how it publishes page data"
        )
    return resolve(parse_flight(flight))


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
