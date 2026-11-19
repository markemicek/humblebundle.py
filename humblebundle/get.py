"""Module-level convenience functions backed by a shared client.

These functions exist for short scripts and interactive use::

    import humblebundle

    for bundle in humblebundle.bundles("games").values():
        print(bundle.title, bundle.price)

    items = humblebundle.items("survival-fittest")

For anything longer-lived -- a service, a job that makes many requests, or code
that needs a custom timeout/session -- create a
:class:`humblebundle.HumbleBundleClient` instead.

The shared client is stored per thread, so concurrent threads do not race on a
single :class:`requests.Session`. Use :func:`set_default_client` to install a
pre-configured client for the current thread.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable

from .client import HumbleBundleClient
from .models import (
    Bundle,
    BundleItem,
    Category,
    HumbleChoice,
    ProductCollection,
    Store,
    StoreProductDetail,
    StoreSearch,
    StoreSort,
)

__all__ = [
    "bundle",
    "bundles",
    "choices",
    "default_client",
    "items",
    "reset_default_client",
    "set_default_client",
    "store",
    "store_product",
    "store_search",
]

_local = threading.local()


def default_client() -> HumbleBundleClient:
    """Return the client used by the module-level helpers in this thread.

    A client is created on first use. It is never closed automatically; call
    :func:`reset_default_client` (which closes it) when you are done.

    Returns:
        The thread's shared :class:`HumbleBundleClient`.
    """
    client = getattr(_local, "client", None)
    if client is None:
        client = HumbleBundleClient()
        _local.client = client
    return client


def set_default_client(client: HumbleBundleClient) -> None:
    """Use ``client`` for the module-level helpers in the current thread.

    Args:
        client: The client to install. It is not closed by this function.
    """
    _local.client = client


def reset_default_client() -> None:
    """Close and forget the current thread's shared client."""
    client = getattr(_local, "client", None)
    if client is not None:
        client.close()
    _local.client = None


def bundles(
    categories: Category | str | Iterable[Category | str] | None = None,
) -> ProductCollection[Bundle]:
    """Return live bundles. See :meth:`HumbleBundleClient.bundles`."""
    return default_client().bundles(categories)


def bundle(slug_or_url: str) -> Bundle:
    """Return one bundle. See :meth:`HumbleBundleClient.bundle`."""
    return default_client().bundle(slug_or_url)


def items(bundle_or_slug: Bundle | str) -> ProductCollection[BundleItem]:
    """Return the items in a bundle. See :meth:`HumbleBundleClient.items`."""
    return default_client().items(bundle_or_slug)


def choices(month: str | None = None, year: int | None = None) -> HumbleChoice:
    """Return this month's Humble Choice. See :meth:`HumbleBundleClient.choices`."""
    return default_client().choices(month, year)


def store(path_or_url: str = "store") -> Store:
    """Return a store page. See :meth:`HumbleBundleClient.store`."""
    return default_client().store(path_or_url)


def store_product(slug_or_url: str, *, birthdate: str | None = None) -> StoreProductDetail:
    """Return one store product. See :meth:`HumbleBundleClient.store_product`."""
    return default_client().store_product(slug_or_url, birthdate=birthdate)


def store_search(
    query: str = "",
    *,
    page: int = 1,
    per_page: int = 25,
    sort: StoreSort | str | None = None,
    genres: Iterable[str] | str | None = None,
    platforms: Iterable[str] | str | None = None,
    delivery_methods: Iterable[str] | str | None = None,
) -> StoreSearch:
    """Search the Humble Store. See :meth:`HumbleBundleClient.store_search`."""
    return default_client().store_search(
        query,
        page=page,
        per_page=per_page,
        sort=sort,
        genres=genres,
        platforms=platforms,
        delivery_methods=delivery_methods,
    )
