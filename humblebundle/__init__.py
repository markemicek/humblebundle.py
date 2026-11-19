"""Unofficial, typed Python client for `humblebundle.com <https://www.humblebundle.com>`_.

The library answers four questions:

1. Which bundles are live right now? (:meth:`HumbleBundleClient.bundles`)
2. What is inside a specific bundle? (:meth:`HumbleBundleClient.bundle`,
   :meth:`HumbleBundleClient.items`)
3. Which games are in this month's Humble Choice?
   (:meth:`HumbleBundleClient.choices`)
4. What does the raw data look like, if I need it? (:attr:`Product.raw`)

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

Short scripts can skip the class::

    import humblebundle

    print(humblebundle.bundles("books").titles)

Everything returned by the client is an immutable, JSON-serialisable model:
:class:`Bundle`, :class:`BundleItem`, :class:`ChoiceGame` and
:class:`HumbleChoice`. Money is a :class:`Money` value object, and dates are
timezone-aware :class:`datetime.datetime` instances in UTC.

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
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    PageDataError,
    RateLimitError,
)
from .get import (
    bundle,
    bundles,
    choices,
    default_client,
    items,
    reset_default_client,
    set_default_client,
)
from .logger import configure_logging, get_logger, silence
from .models import (
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    HumbleChoice,
    Money,
    Product,
    ProductCollection,
    Tier,
    describe_models,
)

__version__ = "1.0.0"

__all__ = [
    "AsyncHumbleBundleClient",
    "AuthenticationError",
    "Bundle",
    "BundleItem",
    "BundleNotFoundError",
    "Category",
    "ChoiceGame",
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
]

# Libraries must not configure the root logger; a NullHandler keeps the package
# silent unless the application configures logging itself.
logging.getLogger(__name__).addHandler(logging.NullHandler())
