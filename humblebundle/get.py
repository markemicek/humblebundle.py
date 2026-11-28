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
from pathlib import Path

from .client import HumbleBundleClient
from .download import ProgressCallback
from .models import (
    Account,
    Bundle,
    BundleItem,
    Category,
    DownloadManifest,
    DownloadReport,
    HumbleChoice,
    Library,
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

__all__ = [
    "account",
    "bundle",
    "bundles",
    "choices",
    "default_client",
    "download",
    "download_manifest",
    "items",
    "library",
    "library_bundles",
    "library_item",
    "order",
    "orders",
    "reset_default_client",
    "set_default_client",
    "store",
    "store_product",
    "store_search",
    "wallet",
    "wishlist",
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


# -- account helpers -------------------------------------------------------
#
# These need a signed-in client. Install one for the thread first::
#
#     humblebundle.set_default_client(
#         humblebundle.HumbleBundleClient.authenticated("me@example.com", password)
#     )
#     for item in humblebundle.library().values():
#         print(item.title)


def wallet() -> Wallet:
    """Return the account's store credit. See :meth:`HumbleBundleClient.wallet`."""
    return default_client().wallet()


def account() -> Account:
    """Return the signed-in profile. See :meth:`HumbleBundleClient.account`."""
    return default_client().account()


def library(
    *,
    page: int = 1,
    per_page: int = 100,
    sort: LibrarySort | str | None = None,
    query: str = "",
    hide_revealed: bool = False,
    hide_expired: bool = False,
    kind: LibraryKind | str | None = None,
) -> Library:
    """Return one page of the library. See :meth:`HumbleBundleClient.library`."""
    return default_client().library(
        page=page,
        per_page=per_page,
        sort=sort,
        query=query,
        hide_revealed=hide_revealed,
        hide_expired=hide_expired,
        kind=kind,
    )


def library_bundles() -> tuple[LibraryItem, ...]:
    """Return the bundle entries. See :meth:`HumbleBundleClient.library_bundles`."""
    return default_client().library_bundles()


def library_item(item_or_id: LibraryItem | str) -> LibraryItem:
    """Return one owned item. See :meth:`HumbleBundleClient.library_item`."""
    return default_client().library_item(item_or_id)


def download_manifest(
    item_or_id: LibraryItem | str,
    *,
    download_key: str | None = None,
    platform: str | None = None,
) -> DownloadManifest:
    """Return signed download URLs. See :meth:`HumbleBundleClient.download_manifest`.

    Nothing is downloaded: the manifest carries the URLs, and the caller decides
    whether and how to write the bytes to disk.
    """
    return default_client().download_manifest(
        item_or_id, download_key=download_key, platform=platform
    )


def download(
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
    """Download an owned item's files. See :meth:`HumbleBundleClient.download`.

    The files are streamed into a ``.part`` file, checksummed, and moved into
    place when complete. A file that fails is recorded on the returned
    :class:`humblebundle.DownloadReport` instead of raising.
    """
    return default_client().download(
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


def orders(sort: OrderSort | str | None = None) -> OrderHistory:
    """Return the order history. See :meth:`HumbleBundleClient.orders`."""
    return default_client().orders(sort)


def order(order_number_or_id: str) -> Order:
    """Return one order. See :meth:`HumbleBundleClient.order`."""
    return default_client().order(order_number_or_id)


def wishlist() -> None:
    """Raise: the store wishlist is off. See :meth:`HumbleBundleClient.wishlist`."""
    default_client().wishlist()
