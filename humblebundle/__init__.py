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
5. What does the raw data look like, if I need it? (:attr:`Product.raw`)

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

Everything returned by the client is an immutable, JSON-serialisable model:
:class:`Bundle`, :class:`BundleItem`, :class:`ChoiceGame`, :class:`HumbleChoice`,
:class:`Store`, :class:`StoreSearch` and :class:`StoreProductDetail`. Money is a
:class:`Money` value object, and dates are timezone-aware
:class:`datetime.datetime` instances in UTC.

See ``llms.txt`` and ``AGENTS.md`` in the repository for a machine-oriented
summary of the API, and ``humblebundle schema`` for a JSON description of every
model field.
"""

from __future__ import annotations

import logging

from . import get
from ._http import HttpClient
from .client import AsyncHumbleBundleClient, HumbleBundleClient
from .exceptions import (
    AgeVerificationError,
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    PageDataError,
    RateLimitError,
    StoreProductNotFoundError,
)
from .get import (
    bundle,
    bundles,
    choices,
    default_client,
    items,
    reset_default_client,
    set_default_client,
    store,
    store_product,
    store_search,
)
from .logger import configure_logging, get_logger, silence
from .models import (
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    CriticReview,
    HumbleChoice,
    Money,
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
    describe_models,
)

__version__ = "1.0.1"

__all__ = [
    "AgeVerificationError",
    "AsyncHumbleBundleClient",
    "AuthenticationError",
    "Bundle",
    "BundleItem",
    "BundleNotFoundError",
    "Category",
    "ChoiceGame",
    "CriticReview",
    "FetchError",
    "HttpClient",
    "HumbleBundleClient",
    "HumbleBundleError",
    "HumbleChoice",
    "Money",
    "PageDataError",
    "Product",
    "ProductCollection",
    "RateLimitError",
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
    "__version__",
    "bundle",
    "bundles",
    "choices",
    "configure_logging",
    "default_client",
    "describe_models",
    "get",
    "get_logger",
    "items",
    "reset_default_client",
    "set_default_client",
    "silence",
    "store",
    "store_product",
    "store_search",
]

# Libraries must not configure the root logger; a NullHandler keeps the package
# silent unless the application configures logging itself.
logging.getLogger(__name__).addHandler(logging.NullHandler())
