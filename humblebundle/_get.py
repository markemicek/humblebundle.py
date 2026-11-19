"""
Public helpers that turn humblebundle.com pages into ``_Product`` objects.

Everything here is built from the data humblebundle.com publishes today:

* category pages (``/games``, ``/books``, ``/software``, ``/bundles``) expose a
  ``feedItems`` list;
* a single bundle page exposes ``tiers`` -> ``bundleItems``;
* ``/membership`` exposes this month's Humble Choice games through
  ``subscriptionProducts``.

The old ``landingPage-json-data`` / ``webpack-monthly-product-data`` /
``webpack-bundle-page-data`` JSON islands the previous releases parsed no longer
exist, so those are gone.
"""

import logging
from typing import Dict, List, Optional

from .api import (
    _absolute,
    _get_bundle_games,
    _get_bundles,
    _get_choice,
    _money,
)
from .logger import Logger

MEMBERSHIP_URL = "https://www.humblebundle.com/membership"

DEFAULT_CATEGORIES = ["games"]


def _names(values) -> List[str]:
    """Flatten the ``[{'name': ...}]`` lists the site uses into plain names."""
    names = []
    for value in values or []:
        if isinstance(value, dict):
            name = value.get("name") or value.get("payeeName")
        else:
            name = value
        if name:
            names.append(name)
    return names


def _media_urls(carousel) -> List[str]:
    """Flatten a bundle item carousel into a list of image/video URLs."""
    urls = []
    for entry in carousel or []:
        if isinstance(entry, dict):
            url = entry.get("imageUrl") or entry.get("videoUrl")
        else:
            url = entry
        if url:
            urls.append(url)
    return urls


class _Product:
    """
    A bundle, an item inside a bundle, or a Humble Choice game.

    Every field humblebundle.com publishes for the product is exposed as an
    attribute, and the untouched source object is kept in :attr:`raw`. Instances
    are also mapping-like, so ``product['title']`` and ``dict(product)`` work.

    Attributes:
        name (str): Machine key of the product.
        raw (dict): The source object this instance was built from.
    """

    def __init__(self, name, raw=None, **kwargs):
        self.name = name
        self.raw = raw if raw is not None else dict(kwargs)
        for key, value in kwargs.items():
            setattr(self, key, value)

    def keys(self):
        """Return the attribute names (``raw`` excluded)."""
        return [key for key in vars(self) if key != "raw"]

    def __getitem__(self, key):
        return getattr(self, key)

    def to_dict(self):
        """Return the product as a plain dictionary."""
        return {key: getattr(self, key) for key in self.keys()}

    def __repr__(self):
        title = getattr(self, "title", None) or self.name
        return f"<_Product {title!r}>"

    @Logger(logging.ERROR)
    def stepin(self):
        """
        Retrieve the items contained in this bundle.

        Returns:
            Dict[str, _Product]: Item key -> item. Each item carries
                ``title``, ``description``, ``image``, ``msrp``, ``developers``,
                ``publishers``, ``delivery_methods``, ``platforms`` and
                ``media``.

        Example:
            bundles = humblebundle.get.bundles(['games'])
            items = bundles['survivalfittest_bundle'].stepin()
            print(items['cubicodyssey_survivalfittest_bundle'].title)
        """
        target = getattr(self, "product_url", None) or getattr(self, "slug", None)
        return _bundle_items(target)


def _feed_product(feed_item) -> Optional[_Product]:
    """
    Convert a single ``feedItems`` entry into a :class:`_Product`.

    Args:
        feed_item (dict): One entry of a category page's ``feedItems`` list.

    Returns:
        _Product | None: ``None`` when the entry does not describe a product
        (editorial entries share the same list).
    """
    value = (feed_item or {}).get("value")
    if not isinstance(value, dict) or not value.get("title"):
        return None

    name = value.get("productKey") or value.get("slug") or value.get("id")
    if not name:
        return None

    price = value.get("displayPrice") or {}
    current_price = price.get("currentPrice") or {}
    url = _absolute(value.get("url"))
    included = list(value.get("includedItemTitles") or [])

    fields = {
        "id": value.get("id"),
        "product_key": value.get("productKey"),
        "slug": value.get("slug"),
        "title": value.get("title"),
        "url": url,
        "product_url": url,
        "type": value.get("productType"),
        "product_type": value.get("productType"),
        "category": value.get("category"),
        "thumbnail": value.get("thumbnail"),
        "title_image_url": value.get("titleImageUrl"),
        "high_res_tile_image": value.get("titleImageUrl"),
        "tile_logo": value.get("thumbnail"),
        "tile_name": value.get("title"),
        "tile_short_name": value.get("title"),
        "items_count": value.get("itemsCount"),
        "number_of_issues": value.get("numberOfIssues"),
        "included_item_titles": included,
        "highlights": included,
        "platforms": list(value.get("platforms") or []),
        "delivery_methods": list(value.get("deliveryMethods") or []),
        "price": _money(current_price),
        "base_price": _money(price.get("basePrice")),
        "currency": current_price.get("currencyCode"),
        "on_sale": price.get("isSale"),
        "retail_value": _money(value.get("value")),
        "num_sold": value.get("numSold"),
        "bundles_sold": value.get("numSold"),
        "start_date": value.get("startDate"),
        "end_date": value.get("endDate"),
        "detailed_marketing_blurb": value.get("description"),
        "short_marketing_blurb": value.get("tagline") or value.get("tag"),
    }
    return _Product(name, raw=value, **fields)


@Logger(logging.ERROR)
def _bundle_items(url: str) -> Dict[str, _Product]:
    """
    Retrieve the items inside a bundle.

    Args:
        url (str): Absolute or relative URL of the bundle page.

    Returns:
        Dict[str, _Product]: Item key -> item.
    """
    data = _get_bundle_games(url) or {}
    instances = {}

    for tier in data.get("tiers") or []:
        if not isinstance(tier, dict):
            continue
        for item in tier.get("bundleItems") or []:
            if not isinstance(item, dict):
                # Some bundles reference an item already listed in another tier.
                continue
            name = item.get("key") or item.get("id")
            if not name:
                continue

            msrp = item.get("msrp") if isinstance(item.get("msrp"), dict) else {}
            carousel = item.get("carousel") or []
            fields = {
                "title": item.get("title"),
                "Title": item.get("title"),
                "description": item.get("description"),
                "image": item.get("thumbnailImageUrl"),
                "thumbnail": item.get("thumbnailImageUrl"),
                "msrp": _money(msrp),
                "currency": msrp.get("currencyCode"),
                "developers": _names(item.get("developers")),
                "publishers": _names(item.get("publishers")),
                "raw_developers": item.get("developers") or [],
                "raw_publishers": item.get("publishers") or [],
                "delivery_methods": list(item.get("deliveryMethods") or []),
                "platforms": list(item.get("platforms") or []),
                "item_content_type": item.get("bundleType"),
                "bundle_type": item.get("bundleType"),
                "carousel": carousel,
                "media": _media_urls(carousel),
                "youtube_link": None,
                "tpkd_skus": list(item.get("tpkdSkus") or []),
                "tier_id": tier.get("id"),
                "tier_sku": tier.get("sku"),
            }
            instances[name] = _Product(name, raw=item, **fields)

    return instances


@Logger(logging.ERROR)
def bundles(bundles: List[str] = None) -> Dict[str, _Product]:
    """
    Retrieve bundle listings from Humble Bundle.

    Args:
        bundles (list of str | str, optional): Categories to load -- one or more
            of ``'games'``, ``'books'``, ``'software'``, ``'bundles'``/``'all'``.
            Defaults to ``['games']``.

    Returns:
        Dict[str, _Product]: Product key -> bundle. Each bundle exposes
        ``title``, ``url``, ``price``, ``end_date``, ``items_count``,
        ``included_item_titles`` and the rest of :class:`_Product`, plus
        ``stepin()`` for the items inside it.

    Example:
        bundles = humblebundle.get.bundles(['games'])
        for bundle in bundles.values():
            print(bundle.title, bundle.price)
            print(bundle.included_item_titles)
    """
    if bundles is None:
        categories = list(DEFAULT_CATEGORIES)
    elif isinstance(bundles, str):
        categories = [bundles]
    else:
        categories = list(bundles)

    instances = {}
    for category in categories:
        data = _get_bundles(str(category).lower()) or {}
        for feed_item in data.get("feedItems") or []:
            product = _feed_product(feed_item)
            if product is not None:
                instances[product.name] = product

    return instances


@Logger(logging.ERROR)
def bundle(slug_or_url: str) -> Optional[_Product]:
    """
    Retrieve a single bundle.

    Args:
        slug_or_url (str): Bundle slug (``'survival-fittest'``) or full URL.

    Returns:
        _Product | None: The bundle, including ``description``, ``price``,
        ``end_date`` and its ``tiers`` (see ``raw``), or ``None`` if the page
        could not be read.
    """
    if not slug_or_url:
        return None

    target = slug_or_url
    if not target.startswith("http"):
        relative = target.lstrip("/")
        if not relative.startswith(("games/", "books/", "software/")):
            relative = f"games/{relative}"
        target = relative

    data = _get_bundle_games(target)
    if not data:
        return None

    name = data.get("slug") or slug_or_url
    value = data.get("value") if isinstance(data.get("value"), dict) else {}
    fields = {
        "id": data.get("id"),
        "slug": data.get("slug"),
        "title": data.get("title"),
        "url": _absolute(f"/{data.get('bundleType', 'games')}/{data.get('slug')}"),
        "product_url": _absolute(f"/{data.get('bundleType', 'games')}/{data.get('slug')}"),
        "description": data.get("description"),
        "headline": data.get("headline"),
        "category": data.get("bundleType"),
        "bundle_types": list(data.get("bundleTypes") or []),
        "logo_image_url": data.get("logoImageUrl"),
        "thumbnail": data.get("thumbnailImageUrl"),
        "title_image_url": data.get("logoImageUrl"),
        "retail_value": _money(value),
        "currency": value.get("currencyCode") if value else None,
        "num_sold": data.get("numSold"),
        "start_date": data.get("startDate"),
        "end_date": data.get("endDate"),
        "tiers": data.get("tiers") or [],
    }
    return _Product(name, raw=data, **fields)


@Logger(logging.ERROR)
def choices(month: str = None, year: int = None) -> Dict[str, _Product]:
    """
    Retrieve this month's Humble Choice games.

    Humble Bundle removed the ``/membership/<month>-<year>`` pages, so only the
    current month can be retrieved. ``month`` and ``year`` are still accepted so
    existing call sites keep working.

    Args:
        month (str, optional): Ignored. Kept for backwards compatibility.
        year (int, optional): Ignored. Kept for backwards compatibility.

    Returns:
        Dict[str, _Product]: Product key -> game. Each game exposes ``title``,
        ``description``, ``developers``, ``genres``, ``delivery_methods``,
        ``platforms``, ``media`` and ``price``.

    Example:
        games = humblebundle.get.choices()
        for game in games.values():
            print(game.title, game.developers)
    """
    data = _get_choice(month, year) or {}
    media_items = [item for item in (data.get("mediaItems") or []) if isinstance(item, dict)]

    instances = {}
    for product in data.get("subscriptionProducts") or []:
        name = product.get("id")
        if not name:
            continue

        title = product.get("title")
        price = product.get("displayPrice") or {}
        current_price = price.get("currentPrice") or {}
        media = [
            item.get("imageUrl") or item.get("videoUrl")
            for item in media_items
            if item.get("title") == title
        ]
        fields = {
            "title": title,
            "parent_url": MEMBERSHIP_URL,
            "product_url": product.get("url") or MEMBERSHIP_URL,
            "description": product.get("description"),
            "thumbnail": product.get("thumbnail"),
            "price": _money(current_price),
            "currency": current_price.get("currencyCode"),
            "on_sale": price.get("isSale"),
            "developers": _names(product.get("developers")),
            "raw_developers": product.get("developers") or [],
            "genres": list(product.get("genres") or []),
            "delivery_methods": list(product.get("deliveryMethods") or []),
            "platforms": list(product.get("platforms") or []),
            "media": [url for url in media if url],
            "product_type": product.get("productType"),
            "end_date": product.get("endDate"),
        }
        instances[name] = _Product(name, raw=product, **fields)

    return instances
