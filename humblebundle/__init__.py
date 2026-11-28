"""Unofficial, typed Python client for `humblebundle.com <https://www.humblebundle.com>`_.

The library answers these questions:

1. Which bundles are live right now? (:meth:`HumbleBundleClient.bundles`)
2. What is inside a specific bundle? (:meth:`HumbleBundleClient.bundle`,
   :meth:`HumbleBundleClient.items`)
3. Which games are in this month's Humble Choice?
   (:meth:`HumbleBundleClient.choices`)
4. What is in the Humble Store, and what does a product page say?
   (:meth:`HumbleBundleClient.store`,
   :meth:`HumbleBundleClient.store_product`,
   :meth:`HumbleBundleClient.store_search`)
5. What do I own, and where are its keys and downloads?
   (:meth:`HumbleBundleClient.library`,
   :meth:`HumbleBundleClient.library_item`,
   :meth:`HumbleBundleClient.download_manifest`)
6. What have I bought, and what did it cost?
   (:meth:`HumbleBundleClient.orders`, :meth:`HumbleBundleClient.order`,
   :meth:`HumbleBundleClient.account`, :meth:`HumbleBundleClient.wallet`)
7. What does the raw data look like, if I need it? (:attr:`Product.raw`)

Quick start::

    from humblebundle import HumbleBundleClient

    client = HumbleBundleClient()

    bundles = client.bundles("games")
    for bundle in bundles.values():
        print(bundle.title, bundle.price, bundle.end_date)

    items = client.items("survival-fittest")
    for item in items.values():
        print(item.title, item.msrp, item.developers)

    choice = client.choices()
    for game in choice.values():
        print(game.title, game.price)

    store = client.store()
    for section in store.sections:
        print(section.title, len(section.products))

    results = client.store_search("witcher", sort="top-discounts")
    for product in results.values():
        print(product.title, product.price, product.discount_percent)

    game = client.store_product("cult-of-the-lamb")
    print(game.title, game.developers, game.genres)

Short scripts can skip the class::

    import humblebundle

    print(humblebundle.bundles("books").titles)
    print(humblebundle.store_search("factorio").titles)

Account pages need a session. Humble Bundle signs in through an Ory deployment
at ``auth.humblebundle.com``; :class:`SessionManager` owns that session::

    from humblebundle import HumbleBundleClient, KratosAuthenticator, SessionManager

    auth = SessionManager(KratosAuthenticator(email="me@example.com", password="..."))
    client = HumbleBundleClient(auth=auth)

Or, without typing a password into your application, export the session cookie
(``ory_session_...`` on this site) from a signed-in browser::

    from humblebundle import CookieAuthenticator

    auth = SessionManager(CookieAuthenticator("ory_session_...=abc123"))

A signed-in client also reads the account itself:

* :meth:`HumbleBundleClient.account` -- profile and wallet balance
* :meth:`HumbleBundleClient.wallet` -- store credit
* :meth:`HumbleBundleClient.library` -- owned items, paged, sortable, searchable
* :meth:`HumbleBundleClient.library_item` -- one item, with its keys and files
* :meth:`HumbleBundleClient.download_manifest` -- signed download URLs
* :meth:`HumbleBundleClient.orders` / :meth:`HumbleBundleClient.order`
  -- purchase history and one order's details

``download_manifest`` never downloads anything; it hands back the URLs so the
caller can decide what to write and where::

    for entry in client.download_manifest("01234567-0000-4000-8000-000000000000").files:
        print(entry.filename, entry.size, entry.url)

When you do want the files, :meth:`HumbleBundleClient.download` (or an explicit
:class:`Downloader`) writes them for you -- atomically, checksummed when the site
publishes one, and with a failure recorded per file rather than raised::

    report = client.download("01234567-0000-4000-8000-000000000000", "./library")
    print(report.saved, report.failed)

The Humble Store wishlist is currently switched off site-wide, so
:meth:`HumbleBundleClient.wishlist` raises :class:`WishlistUnavailableError`.

Everything returned by the client is an immutable, JSON-serialisable model:
:class:`Bundle`, :class:`BundleItem`, :class:`ChoiceGame`, :class:`HumbleChoice`,
:class:`Store`, :class:`StoreSearch`, :class:`StoreProductDetail`,
:class:`Account`, :class:`Wallet`, :class:`Library`, :class:`LibraryItem`,
:class:`Order` and :class:`OrderHistory`. Money is a :class:`Money` value object,
and dates are timezone-aware :class:`datetime.datetime` instances in UTC.

See ``llms.txt`` and ``AGENTS.md`` in the repository for a machine-oriented
summary of the API, and ``humblebundle schema`` for a JSON description of every
model field.
"""

from __future__ import annotations

import logging

from . import get
from ._auth import (
    AUTH_BASE_URL,
    COOKIE_DOMAIN,
    ORY_SESSION_COOKIE,
    Authenticator,
    AuthMethod,
    AuthSession,
    AuthStatus,
    Cookie,
    CookieAuthenticator,
    Credentials,
    KratosAuthenticator,
    MemorySessionStore,
    Secret,
    SessionManager,
    SessionStore,
)
from ._http import HttpClient
from .client import AsyncHumbleBundleClient, HumbleBundleClient
from .download import Downloader
from .exceptions import (
    AccountLockedError,
    AgeVerificationError,
    AuthenticationError,
    BundleNotFoundError,
    ChecksumMismatchError,
    DownloadError,
    FetchError,
    HumbleBundleError,
    InvalidCredentialsError,
    LibraryItemNotFoundError,
    OrderNotFoundError,
    PageDataError,
    ProviderSignInRequiredError,
    RateLimitError,
    SecondFactorRequiredError,
    SessionExpiredError,
    StoreProductNotFoundError,
    WishlistUnavailableError,
)
from .get import (
    account,
    bundle,
    bundles,
    choices,
    default_client,
    download,
    download_manifest,
    items,
    library,
    library_bundles,
    library_item,
    order,
    orders,
    reset_default_client,
    set_default_client,
    store,
    store_product,
    store_search,
    wallet,
    wishlist,
)
from .logger import configure_logging, get_logger, silence
from .models import (
    Account,
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    CriticReview,
    DownloadedFile,
    DownloadFile,
    DownloadManifest,
    DownloadProgress,
    DownloadReport,
    DownloadStatus,
    HumbleChoice,
    Library,
    LibraryDownload,
    LibraryItem,
    LibraryKey,
    LibraryKind,
    LibrarySort,
    Money,
    Order,
    OrderHistory,
    OrderItem,
    OrderSort,
    Product,
    ProductCollection,
    Store,
    StoreDistribution,
    StoreEdition,
    StoreLink,
    StoreProduct,
    StoreProductDetail,
    StorePromotion,
    StoreSearch,
    StoreSection,
    StoreSort,
    Tier,
    Wallet,
    describe_models,
)

__version__ = "2.1.3"

__all__ = [
    "AUTH_BASE_URL",
    "COOKIE_DOMAIN",
    "ORY_SESSION_COOKIE",
    "Account",
    "AccountLockedError",
    "AgeVerificationError",
    "AsyncHumbleBundleClient",
    "AuthMethod",
    "AuthSession",
    "AuthStatus",
    "AuthenticationError",
    "Authenticator",
    "Bundle",
    "BundleItem",
    "BundleNotFoundError",
    "Category",
    "ChecksumMismatchError",
    "ChoiceGame",
    "Cookie",
    "CookieAuthenticator",
    "Credentials",
    "CriticReview",
    "DownloadError",
    "DownloadFile",
    "DownloadManifest",
    "DownloadProgress",
    "DownloadReport",
    "DownloadStatus",
    "DownloadedFile",
    "Downloader",
    "FetchError",
    "HttpClient",
    "HumbleBundleClient",
    "HumbleBundleError",
    "HumbleChoice",
    "InvalidCredentialsError",
    "KratosAuthenticator",
    "Library",
    "LibraryDownload",
    "LibraryItem",
    "LibraryItemNotFoundError",
    "LibraryKey",
    "LibraryKind",
    "LibrarySort",
    "MemorySessionStore",
    "Money",
    "Order",
    "OrderHistory",
    "OrderItem",
    "OrderNotFoundError",
    "OrderSort",
    "PageDataError",
    "Product",
    "ProductCollection",
    "ProviderSignInRequiredError",
    "RateLimitError",
    "SecondFactorRequiredError",
    "Secret",
    "SessionExpiredError",
    "SessionManager",
    "SessionStore",
    "Store",
    "StoreDistribution",
    "StoreEdition",
    "StoreLink",
    "StoreProduct",
    "StoreProductDetail",
    "StoreProductNotFoundError",
    "StorePromotion",
    "StoreSearch",
    "StoreSection",
    "StoreSort",
    "Tier",
    "Wallet",
    "WishlistUnavailableError",
    "__version__",
    "account",
    "bundle",
    "bundles",
    "choices",
    "configure_logging",
    "default_client",
    "describe_models",
    "download",
    "download_manifest",
    "get",
    "get_logger",
    "items",
    "library",
    "library_bundles",
    "library_item",
    "order",
    "orders",
    "reset_default_client",
    "set_default_client",
    "silence",
    "store",
    "store_product",
    "store_search",
    "wallet",
    "wishlist",
]

# Libraries must not configure the root logger; a NullHandler keeps the package
# silent unless the application configures logging itself.
logging.getLogger(__name__).addHandler(logging.NullHandler())
