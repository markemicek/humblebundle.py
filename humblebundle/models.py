"""Typed, immutable value objects returned by the Humble Bundle client.

Everything the client returns is an instance of :class:`Product` (or of one of
its subclasses :class:`Bundle`, :class:`BundleItem` and :class:`ChoiceGame`).
The models are:

* **frozen** -- attributes cannot be mutated, so they are safe to share, cache
  and compare;
* **mapping-like** -- ``product["title"]``, ``dict(product)`` and
  ``product.to_dict()`` all work;
* **JSON-ready** -- :meth:`Product.to_dict` returns only JSON-serialisable
  values, with :class:`Money` expanded to ``{"amount", "currency"}`` and dates
  converted to ISO-8601 strings.

The untouched source object from humblebundle.com is always available through
:attr:`Product.raw`, so nothing the site publishes is lost.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, fields
from datetime import datetime
from enum import Enum
from typing import Any, Generic, TypeVar

from ._values import (
    BASE_URL,
    absolute_url,
    carousel_urls,
    media_urls,
    name_list,
    parse_datetime,
    plain_text,
    slugify,
    text_list,
    utcnow,
)

__all__ = [
    "Bundle",
    "BundleItem",
    "Category",
    "ChoiceGame",
    "CriticReview",
    "HumbleChoice",
    "Money",
    "Product",
    "ProductCollection",
    "Store",
    "StoreDistribution",
    "StoreEdition",
    "StoreLink",
    "StoreProduct",
    "StoreProductDetail",
    "StorePromotion",
    "StoreSearch",
    "StoreSection",
    "StoreSort",
    "Tier",
    "describe_models",
]

MEMBERSHIP_URL = f"{BASE_URL}/membership"
STORE_URL = f"{BASE_URL}/store"

#: Fields that are deliberately hidden from ``keys()``/``to_dict()``.
_HIDDEN_FIELDS = frozenset({"raw"})

#: Aliases accepted by :meth:`StoreSort.coerce`.
_STORE_SORT_ALIASES = {
    "": "relevance",
    "relevance": "relevance",
    "default": "relevance",
    "top-discounts": "top-discounts",
    "topdiscounts": "top-discounts",
    "discount": "top-discounts",
    "discounts": "top-discounts",
    "alphabetical": "alphabetical",
    "a-z": "alphabetical",
    "az": "alphabetical",
    "alpha": "alphabetical",
    "newest": "newest",
    "new": "newest",
    "release-date": "newest",
    "released": "newest",
    "release": "newest",
}


class Category(str, Enum):
    """Bundle feed categories accepted by :meth:`HumbleBundleClient.bundles`.

    Each member is also its own feed path, except :attr:`ALL`, which reads the
    combined ``/bundles`` page::

        >>> Category.GAMES.value
        'games'
        >>> Category.coerce("ALL")
        <Category.ALL: 'all'>
    """

    GAMES = "games"
    BOOKS = "books"
    SOFTWARE = "software"
    BUNDLES = "bundles"
    ALL = "all"

    @classmethod
    def coerce(cls, value: "Category | str | None") -> "Category":
        """Return ``value`` as a :class:`Category` (``None`` means games).

        Args:
            value: A category name such as ``"books"``, a :class:`Category`, or
                ``None``.

        Returns:
            The matching category. Unknown names are matched case-insensitively
            when possible, otherwise :class:`ValueError` is raised.
        """
        if value is None:
            return cls.GAMES
        if isinstance(value, cls):
            return value

        text = str(value).strip().lower()
        for member in cls:
            if text == member.value:
                return member
        raise ValueError(
            f"unknown bundle category {value!r}; expected one of "
            f"{', '.join(member.value for member in cls)}"
        )


class StoreSort(str, Enum):
    """Sort orders accepted by :meth:`HumbleBundleClient.store_search`.

    Humble Bundle expects the raw value in the search request; the friendly
    aliases exist so callers do not have to memorise them::

        >>> StoreSort.coerce("a-z").value
        'alphabetical'
        >>> StoreSort.coerce("discounts").value
        'top-discounts'
    """

    RELEVANCE = "relevance"
    TOP_DISCOUNTS = "top-discounts"
    ALPHABETICAL = "alphabetical"
    NEWEST = "newest"

    @classmethod
    def coerce(cls, value: "StoreSort | str | None") -> "StoreSort":
        """Return ``value`` as a :class:`StoreSort` (``None`` means relevance).

        Args:
            value: A :class:`StoreSort`, a value such as ``"alphabetical"``, an
                alias such as ``"a-z"``, or ``None``.

        Returns:
            The matching sort order.

        Raises:
            ValueError: If the value is not a known sort order.
        """
        if value is None:
            return cls.RELEVANCE
        if isinstance(value, cls):
            return value

        text = str(value).strip().lower()
        canonical = _STORE_SORT_ALIASES.get(text)
        if canonical is not None:
            return cls(canonical)
        raise ValueError(
            f"unknown store sort {value!r}; expected one of "
            f"{', '.join(member.value for member in cls)}"
        )

    @property
    def request_value(self) -> str:
        """The value to send to humblebundle.com (``""`` for relevance)."""
        return "" if self is StoreSort.RELEVANCE else self.value


@dataclass(frozen=True, slots=True)
class Money:
    """A monetary amount in a specific currency.

    humblebundle.com publishes prices either as ``{"amount": 19.99}`` or as
    ``{"centAmount": 1999, "fractionDigits": 2}``; :meth:`from_payload` accepts
    both, plus plain numbers and numeric strings.

    Attributes:
        amount: Decimal amount, rounded to two places, or ``None``.
        currency: ISO-4217 currency code such as ``"USD"``, or ``None``.
    """

    amount: float | None = None
    currency: str | None = None

    @classmethod
    def from_payload(cls, payload: Any) -> "Money | None":
        """Build a :class:`Money` from any price shape, or return ``None``.

        Args:
            payload: A mapping (``amount`` or ``centAmount`` style), a number, a
                numeric string, an existing :class:`Money`, or ``None``.

        Returns:
            The parsed amount, or ``None`` when it cannot be interpreted.
        """
        if payload is None or isinstance(payload, bool):
            return None
        if isinstance(payload, cls):
            return payload
        if isinstance(payload, (int, float)):
            return cls(round(float(payload), 2))
        if isinstance(payload, str):
            try:
                return cls(round(float(payload.replace(",", "")), 2))
            except ValueError:
                return None
        if isinstance(payload, Mapping):
            currency = payload.get("currencyCode") or payload.get("currency")
            currency = str(currency) if currency else None

            if "centAmount" in payload:
                try:
                    digits = int(payload.get("fractionDigits", 2) or 0)
                    amount = round(float(payload["centAmount"]) / (10**digits), 2)
                except (TypeError, ValueError, ZeroDivisionError):
                    amount = None
                return cls(amount, currency)

            parsed = cls.from_payload(payload.get("amount"))
            if parsed is None:
                return cls(None, currency)
            return cls(parsed.amount, currency or parsed.currency)
        return None

    def to_dict(self) -> dict[str, Any]:
        """Return the amount as a JSON-friendly dictionary."""
        return {"amount": self.amount, "currency": self.currency}

    def __bool__(self) -> bool:
        return self.amount is not None

    def __float__(self) -> float:
        return float(self.amount or 0.0)

    def __str__(self) -> str:
        if self.amount is None:
            return self.currency or ""
        text = f"{self.amount:,.2f}"
        return f"{text} {self.currency}" if self.currency else text


def _jsonable(value: Any) -> Any:
    """Convert a model value into something ``json.dumps`` accepts."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(
        value,
        (
            Money,
            Product,
            Tier,
            HumbleChoice,
            Store,
            StoreSearch,
            StoreSection,
            StoreDistribution,
            StoreEdition,
            StoreLink,
            CriticReview,
        ),
    ):
        return value.to_dict()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    return value


def _opt_str(value: Any) -> str | None:
    return str(value) if value not in (None, "") else None


def _opt_int(value: Any) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _opt_bool(value: Any) -> bool | None:
    return bool(value) if value is not None else None


@dataclass(frozen=True, slots=True, kw_only=True)
class Product:
    """Base class for every object returned by :mod:`humblebundle`.

    Attributes:
        key: Stable machine key of the product (the site's product key, slug or
            id) -- suitable as a dictionary key or cache key.
        title: Human-readable display title.
        raw: The untouched source object this instance was built from.
    """

    key: str = field(metadata={"doc": "Stable machine key (product key, slug or id)."})
    title: str | None = field(
        default=None, metadata={"doc": "Human-readable display title."}
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict,
        repr=False,
        compare=False,
        metadata={"doc": "Untouched source object from humblebundle.com."},
    )

    def _public_items(self) -> Iterator[tuple[str, Any]]:
        for item in fields(self):
            if item.name in _HIDDEN_FIELDS or item.name.startswith("_"):
                continue
            yield item.name, getattr(self, item.name)

    @property
    def name(self) -> str:
        """Alias of :attr:`key`, kept for backwards compatibility."""
        return self.key

    def keys(self) -> tuple[str, ...]:
        """Return the public attribute names, excluding ``raw``."""
        return tuple(name for name, _ in self._public_items())

    def __getitem__(self, key: str) -> Any:
        if key in _HIDDEN_FIELDS or key not in self.keys():
            raise KeyError(key)
        return getattr(self, key)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self.keys()

    def get(self, key: str, default: Any = None) -> Any:
        """Return ``getattr(self, key)``, or ``default`` when absent."""
        try:
            return self[key]
        except KeyError:
            return default

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the product as a JSON-serialisable dictionary.

        Args:
            include_raw: When ``True``, the untouched source payload is added
                under ``"raw"``.

        Returns:
            A dictionary of public fields with money, dates and nested models
            converted to plain values.
        """
        data = {name: _jsonable(value) for name, value in self._public_items()}
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    def __repr__(self) -> str:
        label = self.title or self.key
        return f"{type(self).__name__}({label!r})"


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Tier:
    """One pricing tier of a bundle page, and the items it contains."""

    key: str = field(metadata={"doc": "Tier id (or sku) from the bundle page."})
    name: str | None = field(default=None, metadata={"doc": "Tier display name."})
    price: Money | None = field(default=None, metadata={"doc": "Tier price."})
    items: tuple["BundleItem", ...] = field(
        default=(), metadata={"doc": "Items included at this tier."}
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the tier as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "key": self.key,
            "name": self.name,
            "price": _jsonable(self.price),
            "items": [_jsonable(item) for item in self.items],
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    def __repr__(self) -> str:
        label = self.name or self.key
        return f"Tier({label!r}, {len(self.items)} items)"

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any], *, position: int = 0) -> "Tier":
        """Build a tier (and its items) from a bundle page ``tiers`` entry."""
        items: list[BundleItem] = []
        for entry in payload.get("bundleItems") or ():
            if isinstance(entry, Mapping):
                item = BundleItem.from_payload(entry, tier=payload)
                if item is not None:
                    items.append(item)

        key = payload.get("id") or payload.get("sku") or f"tier-{position}"
        return cls(
            key=str(key),
            name=_opt_str(payload.get("name")),
            price=Money.from_payload(payload.get("price") or payload.get("msrp")),
            items=tuple(items),
            raw=payload,
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class BundleItem(Product):
    """A single game, book or piece of software inside a bundle.

    Attributes:
        description: Marketing description of the item.
        image: Main image URL.
        msrp: Manufacturer's suggested retail price.
        developers: Developer names.
        publishers: Publisher names.
        platforms: Platform names such as ``"windows"``, ``"linux"``.
        delivery_methods: Delivery methods such as ``"steam"``, ``"ebook"``.
        media: Image and video URLs from the item's carousel.
        tier_key: Key of the :class:`Tier` this item was listed under.
    """

    description: str | None = field(
        default=None, metadata={"doc": "Marketing description of the item."}
    )
    image: str | None = field(default=None, metadata={"doc": "Main image URL."})
    thumbnail: str | None = field(default=None, metadata={"doc": "Thumbnail image URL."})
    msrp: Money | None = field(
        default=None, metadata={"doc": "Manufacturer's suggested retail price."}
    )
    developers: tuple[str, ...] = field(default=(), metadata={"doc": "Developer names."})
    publishers: tuple[str, ...] = field(default=(), metadata={"doc": "Publisher names."})
    delivery_methods: tuple[str, ...] = field(
        default=(), metadata={"doc": "Delivery methods (steam, ebook, ...)."}
    )
    platforms: tuple[str, ...] = field(
        default=(), metadata={"doc": "Platform names (windows, linux, ...)."}
    )
    item_content_type: str | None = field(
        default=None, metadata={"doc": "Content type: game, book, software, ..."}
    )
    media: tuple[str, ...] = field(
        default=(), metadata={"doc": "Image and video URLs from the carousel."}
    )
    carousel: tuple[Any, ...] = field(
        default=(), metadata={"doc": "Raw carousel entries."}
    )
    tpkd_skus: tuple[str, ...] = field(
        default=(), metadata={"doc": "Third-party key delivery SKUs."}
    )
    tier_key: str | None = field(
        default=None, metadata={"doc": "Key of the tier this item belongs to."}
    )
    tier_sku: str | None = field(default=None, metadata={"doc": "SKU of the owning tier."})

    @property
    def currency(self) -> str | None:
        """Currency of :attr:`msrp`, if known."""
        return self.msrp.currency if self.msrp else None

    @property
    def Title(self) -> str | None:  # noqa: N802 - legacy attribute name
        """Alias of :attr:`title`, kept for backwards compatibility."""
        return self.title

    @classmethod
    def from_payload(
        cls,
        item: Mapping[str, Any],
        *,
        tier: Mapping[str, Any] | None = None,
    ) -> "BundleItem | None":
        """Build an item from a ````bundleItems`` entry, or ``None``."""
        key = item.get("key") or item.get("id")
        if not key:
            return None

        msrp = item.get("msrp")
        msrp = msrp if isinstance(msrp, Mapping) else {}
        carousel = tuple(item.get("carousel") or ())

        return cls(
            key=str(key),
            title=_opt_str(item.get("title")),
            raw=item,
            description=_opt_str(item.get("description")),
            image=_opt_str(item.get("thumbnailImageUrl")),
            thumbnail=_opt_str(item.get("thumbnailImageUrl")),
            msrp=Money.from_payload(msrp),
            developers=name_list(item.get("developers")),
            publishers=name_list(item.get("publishers")),
            delivery_methods=text_list(item.get("deliveryMethods")),
            platforms=text_list(item.get("platforms")),
            item_content_type=_opt_str(item.get("bundleType")),
            media=media_urls(carousel),
            carousel=carousel,
            tpkd_skus=text_list(item.get("tpkdSkus")),
            tier_key=_opt_str((tier or {}).get("id")),
            tier_sku=_opt_str((tier or {}).get("sku")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Bundle(Product):
    """A bundle listing, either from a category feed or a bundle page.

    Use :meth:`items` (or :meth:`HumbleBundleClient.items`) to fetch the games,
    books or software inside it.

    Attributes:
        url: Absolute URL of the bundle page.
        price: Current price, when the feed publishes one.
        retail_value: Combined value of everything in the bundle.
        included_item_titles: Titles of the items, as shown in the feed.
        items_count: Number of items in the bundle.
        tiers: Pricing tiers -- only populated for bundles loaded from a bundle
            page (see :meth:`HumbleBundleClient.bundle`).
        end_date: When the bundle stops being sold.
    """

    url: str | None = field(default=None, metadata={"doc": "Absolute bundle page URL."})
    product_url: str | None = field(
        default=None, metadata={"doc": "Alias of url, kept for compatibility."}
    )
    slug: str | None = field(default=None, metadata={"doc": "Bundle slug."})
    category: str | None = field(
        default=None, metadata={"doc": "Bundle category (games, books, software)."}
    )
    product_type: str | None = field(default=None, metadata={"doc": "Site product type."})
    description: str | None = field(
        default=None, metadata={"doc": "Long marketing description."}
    )
    headline: str | None = field(default=None, metadata={"doc": "Short tagline."})
    bundle_types: tuple[str, ...] = field(
        default=(), metadata={"doc": "Every category the bundle belongs to."}
    )
    logo_image_url: str | None = field(default=None, metadata={"doc": "Logo image URL."})
    thumbnail: str | None = field(default=None, metadata={"doc": "Thumbnail image URL."})
    title_image_url: str | None = field(
        default=None, metadata={"doc": "Wide title image URL."}
    )
    items_count: int | None = field(
        default=None, metadata={"doc": "Number of items in the bundle."}
    )
    included_item_titles: tuple[str, ...] = field(
        default=(), metadata={"doc": "Titles of the items in the bundle."}
    )
    price: Money | None = field(
        default=None, metadata={"doc": "Current price from the feed."}
    )
    base_price: Money | None = field(
        default=None, metadata={"doc": "Pre-discount price."}
    )
    retail_value: Money | None = field(
        default=None, metadata={"doc": "Combined retail value of the contents."}
    )
    on_sale: bool | None = field(
        default=None, metadata={"doc": "Whether the bundle is currently discounted."}
    )
    platforms: tuple[str, ...] = field(
        default=(), metadata={"doc": "Platforms covered by the bundle."}
    )
    delivery_methods: tuple[str, ...] = field(
        default=(), metadata={"doc": "Delivery methods offered."}
    )
    start_date: datetime | None = field(
        default=None, metadata={"doc": "Sale start (timezone-aware UTC)."}
    )
    end_date: datetime | None = field(
        default=None, metadata={"doc": "Sale end (timezone-aware UTC)."}
    )
    num_sold: int | None = field(
        default=None, metadata={"doc": "Number of bundles sold."}
    )
    tiers: tuple[Tier, ...] = field(
        default=(),
        metadata={"doc": "Pricing tiers (only on bundles loaded from a bundle page)."},
    )
    _client: Any = field(
        default=None,
        repr=False,
        compare=False,
        metadata={"doc": "Client used to lazily fetch items."},
    )

    @property
    def currency(self) -> str | None:
        """Currency of :attr:`price`, :attr:`base_price` or :attr:`retail_value`."""
        for money in (self.price, self.base_price, self.retail_value):
            if money and money.currency:
                return money.currency
        return None

    @property
    def highlights(self) -> tuple[str, ...]:
        """Alias of :attr:`included_item_titles`, kept for compatibility."""
        return self.included_item_titles

    @property
    def bundles_sold(self) -> int | None:
        """Alias of :attr:`num_sold`, kept for compatibility."""
        return self.num_sold

    @property
    def is_expired(self) -> bool | None:
        """``True`` when :attr:`end_date` is in the past, ``None`` if unknown."""
        if self.end_date is None:
            return None
        return self.end_date <= utcnow()

    def supports(self, platform: str) -> bool:
        """Return ``True`` when ``platform`` appears in :attr:`platforms`."""
        needle = platform.strip().lower()
        return any(value.lower() == needle for value in self.platforms)

    def items(self) -> "ProductCollection[BundleItem]":
        """Fetch the items contained in this bundle.

        The bundle is asked for its items through the client that created it.
        Bundles loaded from a category feed carry no tiers, so this performs a
        request; bundles loaded from a bundle page reuse the tiers already in
        :attr:`tiers`.

        Returns:
            Mapping of item key to :class:`BundleItem`.

        Example:
            >>> from humblebundle import HumbleBundleClient
            >>> client = HumbleBundleClient()
            >>> bundle = client.bundle("survival-fittest")
            >>> for item in bundle.items().values():
            ...     print(item.title, item.msrp)
        """
        if self._client is not None:
            return self._client.items(self)

        from .client import HumbleBundleClient

        return HumbleBundleClient().items(self)

    def stepin(self) -> "ProductCollection[BundleItem]":
        """Deprecated alias of :meth:`items`."""
        warnings.warn(
            "Bundle.stepin() is deprecated; use Bundle.items() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.items()

    @classmethod
    def from_feed_item(
        cls,
        feed_item: Any,
        *,
        client: Any = None,
    ) -> "Bundle | None":
        """Build a bundle from one ``feedItems`` entry of a category page.

        Args:
            feed_item: A ``{"relationTo": ..., "value": {...}}`` entry.
            client: Client to attach for lazy :meth:`items` calls.

        Returns:
            The bundle, or ``None`` for editorial entries that do not describe
            a product.
        """
        if not isinstance(feed_item, Mapping):
            return None
        value = feed_item.get("value")
        if not isinstance(value, Mapping):
            return None

        title = value.get("title")
        key = value.get("productKey") or value.get("slug") or value.get("id")
        if not title or not key:
            return None

        display = value.get("displayPrice")
        display = display if isinstance(display, Mapping) else {}

        url = absolute_url(_opt_str(value.get("url")))

        return cls(
            key=str(key),
            title=str(title),
            raw=value,
            url=url,
            product_url=url,
            slug=_opt_str(value.get("slug")),
            category=_opt_str(value.get("category")),
            product_type=_opt_str(value.get("productType")),
            description=_opt_str(value.get("description")),
            headline=_opt_str(value.get("tagline") or value.get("tag")),
            bundle_types=text_list(value.get("bundleTypes")),
            logo_image_url=_opt_str(value.get("titleImageUrl")),
            thumbnail=_opt_str(value.get("thumbnail")),
            title_image_url=_opt_str(value.get("titleImageUrl")),
            items_count=_opt_int(value.get("itemsCount")),
            included_item_titles=text_list(value.get("includedItemTitles")),
            price=Money.from_payload(display.get("currentPrice")),
            base_price=Money.from_payload(display.get("basePrice")),
            retail_value=Money.from_payload(value.get("value")),
            on_sale=_opt_bool(display.get("isSale")),
            platforms=text_list(value.get("platforms")),
            delivery_methods=text_list(value.get("deliveryMethods")),
            start_date=parse_datetime(value.get("startDate")),
            end_date=parse_datetime(value.get("endDate")),
            num_sold=_opt_int(value.get("numSold")),
            _client=client,
        )

    @classmethod
    def from_page(
        cls,
        data: Mapping[str, Any],
        *,
        requested: str | None = None,
        client: Any = None,
    ) -> "Bundle":
        """Build a bundle from the detail object of a bundle page.

        Args:
            data: The bundle detail object returned by
                :func:`humblebundle._parser.bundle_detail`.
            requested: The slug or URL the caller asked for, used as a fallback
                key when the page does not expose a slug.
            client: Client to attach for lazy :meth:`items` calls.

        Returns:
            The parsed bundle, including :attr:`tiers`.
        """
        slug = _opt_str(data.get("slug"))
        key = slug or requested or _opt_str(data.get("id")) or "bundle"
        section = _opt_str(data.get("bundleType")) or "games"
        url = absolute_url(f"/{section}/{slug}") if slug else absolute_url(requested)

        value = data.get("value")
        value = value if isinstance(value, Mapping) else {}

        tiers: list[Tier] = []
        for position, tier in enumerate(data.get("tiers") or ()):
            if isinstance(tier, Mapping):
                tiers.append(Tier.from_payload(tier, position=position))

        return cls(
            key=str(key),
            title=_opt_str(data.get("title")),
            raw=data,
            url=url,
            product_url=url,
            slug=slug,
            category=_opt_str(data.get("bundleType")),
            description=_opt_str(data.get("description")),
            headline=_opt_str(data.get("headline")),
            bundle_types=text_list(data.get("bundleTypes")),
            logo_image_url=_opt_str(data.get("logoImageUrl")),
            thumbnail=_opt_str(data.get("thumbnailImageUrl")),
            title_image_url=_opt_str(data.get("logoImageUrl")),
            retail_value=Money.from_payload(value),
            num_sold=_opt_int(data.get("numSold")),
            start_date=parse_datetime(data.get("startDate")),
            end_date=parse_datetime(data.get("endDate")),
            tiers=tuple(tiers),
            _client=client,
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class ChoiceGame(Product):
    """One game from the current Humble Choice month.

    Attributes:
        price: Current subscription price for this month, when published.
        developers: Developer names.
        genres: Genre names.
        media: Image and video URLs.
        product_url: Absolute URL of the game.
    """

    description: str | None = field(
        default=None, metadata={"doc": "Marketing description."}
    )
    thumbnail: str | None = field(default=None, metadata={"doc": "Thumbnail image URL."})
    price: Money | None = field(
        default=None, metadata={"doc": "Current Humble Choice price."}
    )
    developers: tuple[str, ...] = field(default=(), metadata={"doc": "Developer names."})
    genres: tuple[str, ...] = field(default=(), metadata={"doc": "Genre names."})
    delivery_methods: tuple[str, ...] = field(
        default=(), metadata={"doc": "Delivery methods (steam, ...)."}
    )
    platforms: tuple[str, ...] = field(
        default=(), metadata={"doc": "Platform names (windows, ...)."}
    )
    media: tuple[str, ...] = field(
        default=(), metadata={"doc": "Image and video URLs."}
    )
    product_url: str | None = field(
        default=None, metadata={"doc": "Absolute game URL."}
    )
    parent_url: str | None = field(
        default=None, metadata={"doc": "Humble Choice membership URL."}
    )
    product_type: str | None = field(default=None, metadata={"doc": "Site product type."})
    end_date: datetime | None = field(
        default=None, metadata={"doc": "End of the availability window."}
    )
    on_sale: bool | None = field(
        default=None, metadata={"doc": "Whether the subscription is discounted."}
    )

    @property
    def currency(self) -> str | None:
        """Currency of :attr:`price`, if known."""
        return self.price.currency if self.price else None

    @classmethod
    def from_payload(
        cls,
        product: Mapping[str, Any],
        *,
        media_items: Iterable[Mapping[str, Any]] = (),
        parent_url: str | None = MEMBERSHIP_URL,
    ) -> "ChoiceGame | None":
        """Build a game from a ``subscriptionProducts`` entry, or ``None``."""
        key = product.get("id")
        if not key:
            return None

        title = _opt_str(product.get("title"))
        display = product.get("displayPrice")
        display = display if isinstance(display, Mapping) else {}

        media = [
            entry.get("imageUrl") or entry.get("videoUrl")
            for entry in media_items
            if _opt_str(entry.get("title")) == title
        ]

        return cls(
            key=str(key),
            title=title,
            raw=product,
            description=_opt_str(product.get("description")),
            thumbnail=_opt_str(product.get("thumbnail")),
            price=Money.from_payload(display.get("currentPrice")),
            developers=name_list(product.get("developers")),
            genres=name_list(product.get("genres")),
            delivery_methods=text_list(product.get("deliveryMethods")),
            platforms=text_list(product.get("platforms")),
            media=tuple(str(url) for url in media if url),
            product_url=_opt_str(product.get("url")),
            parent_url=parent_url,
            product_type=_opt_str(product.get("productType")),
            end_date=parse_datetime(product.get("endDate")),
            on_sale=_opt_bool(display.get("isSale")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class HumbleChoice(Mapping[str, ChoiceGame]):
    """A month of Humble Choice.

    The object is itself a mapping of game key to :class:`ChoiceGame`, so it can
    be used exactly like the dictionary previous releases returned::

        choice = HumbleBundleClient().choices()
        len(choice)                     # number of games
        choice["some-game-id"].title    # lookup by key
        for game in choice.values():    # iterate games
            ...

    Attributes:
        month: Human-readable month label, when known.
        year: Year the games were offered, when known.
        url: URL of the Humble Choice page.
        games: Mapping of game key to :class:`ChoiceGame`.
        raw: Untouched ``subscriptionProducts`` block.
    """

    month: str | None = field(default=None, metadata={"doc": "Month label."})
    year: int | None = field(default=None, metadata={"doc": "Year the games were offered."})
    url: str | None = field(
        default=MEMBERSHIP_URL, metadata={"doc": "Humble Choice page URL."}
    )
    games: Mapping[str, ChoiceGame] = field(
        default_factory=dict, metadata={"doc": "Game key to ChoiceGame mapping."}
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )

    def __getitem__(self, key: str) -> ChoiceGame:
        return self.games[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.games)

    def __len__(self) -> int:
        return len(self.games)

    def __repr__(self) -> str:
        label = f"{self.month} {self.year}" if self.month and self.year else "current"
        return f"HumbleChoice({label!r}, {len(self.games)} games)"

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the month as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "month": self.month,
            "year": self.year,
            "url": self.url,
            "games": {key: game.to_dict() for key, game in self.games.items()},
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data


ProductT = TypeVar("ProductT", bound=Product)


class ProductCollection(Mapping[str, ProductT], Generic[ProductT]):
    """An immutable mapping of product key to product, with conveniences.

    The client returns this type instead of a bare ``dict``. It behaves like a
    read-only dictionary and adds :meth:`to_dict` and :meth:`search`::

        bundles = client.bundles("games")
        len(bundles)                 # number of bundles
        bundles["some_bundle"].title # lookup by key
        bundles.search("survival")   # filtered copy
        bundles.to_dict()            # JSON-ready nested dictionary

    Args:
        items: A mapping or an iterable of ``(key, product)`` pairs.
    """

    __slots__ = ("_items",)

    def __init__(
        self,
        items: Mapping[str, ProductT] | Iterable[tuple[str, ProductT]] | None = None,
    ) -> None:
        self._items: dict[str, ProductT] = dict(items or {})

    def __getitem__(self, key: str) -> ProductT:
        return self._items[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({len(self._items)} items)"

    @property
    def first(self) -> ProductT | None:
        """Return the first product, or ``None`` when the collection is empty."""
        return next(iter(self._items.values()), None)

    @property
    def titles(self) -> dict[str, str]:
        """Return a ``key -> title`` mapping."""
        return {
            key: product.title or key for key, product in self._items.items()
        }

    def to_dict(self, *, include_raw: bool = False) -> dict[str, dict[str, Any]]:
        """Return every product as a JSON-serialisable dictionary."""
        return {
            key: product.to_dict(include_raw=include_raw)
            for key, product in self._items.items()
        }

    def search(self, query: str) -> "ProductCollection[ProductT]":
        """Return the products whose key or title contains ``query``.

        Matching is case-insensitive.

        Args:
            query: Text to look for, e.g. ``"survival"``.

        Returns:
            A new collection with the matching products, preserving order.
        """
        needle = query.strip().lower()
        if not needle:
            return ProductCollection(self._items)
        return ProductCollection(
            (key, product)
            for key, product in self._items.items()
            if needle in key.lower() or needle in (product.title or "").lower()
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreLink:
    """A labelled outbound link published on a store product page."""

    title: str | None = field(default=None, metadata={"doc": "Link label."})
    url: str | None = field(default=None, metadata={"doc": "Link target."})

    def to_dict(self) -> dict[str, Any]:
        """Return the link as a JSON-serialisable dictionary."""
        return {"title": self.title, "url": self.url}

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "StoreLink | None":
        """Build a link from an ``otherLinks`` entry, or ``None``."""
        url = payload.get("link") or payload.get("url") or payload.get("href")
        title = payload.get("title") or payload.get("label")
        if not url and not title:
            return None
        return cls(title=_opt_str(title), url=_opt_str(url))


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class CriticReview:
    """One critic review shown on a store product page."""

    source: str | None = field(default=None, metadata={"doc": "Publication name."})
    score: str | None = field(default=None, metadata={"doc": "Score as published."})
    reviewer: str | None = field(default=None, metadata={"doc": "Reviewer name."})
    text: str | None = field(default=None, metadata={"doc": "Review excerpt."})
    url: str | None = field(default=None, metadata={"doc": "Review URL."})

    def to_dict(self) -> dict[str, Any]:
        """Return the review as a JSON-serialisable dictionary."""
        return {
            "source": self.source,
            "score": self.score,
            "reviewer": self.reviewer,
            "text": self.text,
            "url": self.url,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "CriticReview | None":
        """Build a review from a ``criticReviews`` entry, or ``None``."""
        source = _opt_str(payload.get("source"))
        score = _opt_str(payload.get("score"))
        text = _opt_str(payload.get("text"))
        if not (source or score or text):
            return None
        return cls(
            source=source,
            score=score,
            reviewer=_opt_str(payload.get("reviewer")),
            text=text,
            url=_opt_str(payload.get("url")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreDistribution:
    """A way humblebundle.com delivers a store product.

    Attributes:
        key: Stable distribution key (the SKU, falling back to the id).
        sku: Stock keeping unit used for pricing.
        platforms: Platform names such as ``"steam"`` or ``"gog"``.
        via: Delivery service (``"steam"``, ``"gog"``, ``"download"``, ...).
        operating_systems: Operating system labels.
        inventory_state: Site inventory state such as ``"available"``.
        region_blocked: Whether the distribution is blocked in this country.
        default: Whether this is the default distribution for the product.
    """

    key: str = field(metadata={"doc": "Distribution key (SKU or id)."})
    sku: str | None = field(default=None, metadata={"doc": "Distribution SKU."})
    platforms: tuple[str, ...] = field(
        default=(), metadata={"doc": "Platform names (steam, gog, ...)."}
    )
    via: str | None = field(default=None, metadata={"doc": "Delivery service."})
    operating_systems: tuple[str, ...] = field(
        default=(), metadata={"doc": "Operating system labels."}
    )
    inventory_state: str | None = field(
        default=None, metadata={"doc": "Inventory state (available, ...)."}
    )
    region_blocked: bool | None = field(
        default=None, metadata={"doc": "Whether the distribution is region blocked."}
    )
    default: bool | None = field(
        default=None, metadata={"doc": "Whether this is the default distribution."}
    )

    def to_dict(self) -> dict[str, Any]:
        """Return the distribution as a JSON-serialisable dictionary."""
        return {
            "key": self.key,
            "sku": self.sku,
            "platforms": list(self.platforms),
            "via": self.via,
            "operating_systems": list(self.operating_systems),
            "inventory_state": self.inventory_state,
            "region_blocked": self.region_blocked,
            "default": self.default,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "StoreDistribution | None":
        """Build a distribution from a ``distributions`` entry, or ``None``."""
        key = payload.get("sku") or payload.get("id")
        if not key:
            return None
        return cls(
            key=str(key),
            sku=_opt_str(payload.get("sku")),
            platforms=text_list(payload.get("platforms")),
            via=_opt_str(payload.get("via")),
            operating_systems=name_list(payload.get("operatingSystems")),
            inventory_state=_opt_str(payload.get("inventoryState")),
            region_blocked=_opt_bool(payload.get("isRegionBlocked")),
            default=_opt_bool(payload.get("isDefault")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreEdition:
    """An edition (standard, deluxe, ...) of a store product.

    The site publishes editions in several shapes, so this model keeps the
    common fields typed and the untouched entry in :attr:`raw`.
    """

    key: str = field(metadata={"doc": "Edition key, slug or SKU."})
    name: str | None = field(default=None, metadata={"doc": "Edition display name."})
    sku: str | None = field(default=None, metadata={"doc": "Edition SKU."})
    price: Money | None = field(default=None, metadata={"doc": "Current edition price."})
    base_price: Money | None = field(
        default=None, metadata={"doc": "Pre-discount edition price."}
    )
    available: bool | None = field(
        default=None, metadata={"doc": "Whether the edition can be purchased."}
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the edition as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "key": self.key,
            "name": self.name,
            "sku": self.sku,
            "price": _jsonable(self.price),
            "base_price": _jsonable(self.base_price),
            "available": self.available,
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "StoreEdition | None":
        """Build an edition from an ``editions`` entry, or ``None``."""
        key = (
            payload.get("key")
            or payload.get("slug")
            or payload.get("sku")
            or payload.get("id")
            or payload.get("title")
        )
        if not key:
            return None
        return cls(
            key=str(key),
            name=_opt_str(
                payload.get("title")
                or payload.get("name")
                or payload.get("label")
                or payload.get("localizedTitle")
            ),
            sku=_opt_str(payload.get("sku")),
            price=Money.from_payload(
                payload.get("price") or payload.get("currentPrice") or payload.get("displayPrice")
            ),
            base_price=Money.from_payload(
                payload.get("basePrice") or payload.get("originalPrice")
            ),
            available=_opt_bool(
                payload.get("available")
                if payload.get("available") is not None
                else payload.get("isAvailableInThisCountry")
            ),
            raw=payload,
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreProduct(Product):
    """A product listed for sale in the Humble Store.

    Attributes:
        url: Absolute product page URL.
        slug: Product slug used in the URL.
        category: Site category, when published.
        product_type: Site product type such as ``"storefront-game-product"``.
        thumbnail: Card image URL.
        title_image_url: Wide title image URL.
        platforms: Platform names such as ``"windows"`` or ``"switch"``.
        delivery_methods: Delivery methods such as ``"steam"`` or ``"gog"``.
        tag: Badge tag such as ``"earlyAccess"``.
        price: Current price.
        base_price: Pre-discount price.
        on_sale: Whether the product is currently discounted.
        valid_until: End of the current price, when published.
        sku: Product SKU.
        choice_discount_eligible: Whether Humble Choice members get a discount.
        choice_discount_percent: Extra Choice discount percentage.
        items_count: Number of items, for bundle-style store products.
    """

    url: str | None = field(default=None, metadata={"doc": "Absolute product page URL."})
    product_url: str | None = field(
        default=None, metadata={"doc": "Alias of url, kept for compatibility."}
    )
    slug: str | None = field(default=None, metadata={"doc": "Product slug."})
    category: str | None = field(default=None, metadata={"doc": "Site category."})
    product_type: str | None = field(default=None, metadata={"doc": "Site product type."})
    thumbnail: str | None = field(default=None, metadata={"doc": "Card image URL."})
    title_image_url: str | None = field(
        default=None, metadata={"doc": "Wide title image URL."}
    )
    platforms: tuple[str, ...] = field(
        default=(), metadata={"doc": "Platform names (windows, switch, ...)."}
    )
    delivery_methods: tuple[str, ...] = field(
        default=(), metadata={"doc": "Delivery methods (steam, gog, ...)."}
    )
    tag: str | None = field(default=None, metadata={"doc": "Badge tag (earlyAccess, ...)."})
    price: Money | None = field(default=None, metadata={"doc": "Current price."})
    base_price: Money | None = field(default=None, metadata={"doc": "Pre-discount price."})
    on_sale: bool | None = field(
        default=None, metadata={"doc": "Whether the product is currently discounted."}
    )
    valid_until: datetime | None = field(
        default=None, metadata={"doc": "End of the current price (UTC)."}
    )
    sku: str | None = field(default=None, metadata={"doc": "Product SKU."})
    choice_discount_eligible: bool | None = field(
        default=None, metadata={"doc": "Whether Humble Choice members get a discount."}
    )
    choice_discount_percent: int | None = field(
        default=None, metadata={"doc": "Extra Humble Choice discount percentage."}
    )
    items_count: int | None = field(
        default=None, metadata={"doc": "Number of items in a bundle-style product."}
    )

    @property
    def currency(self) -> str | None:
        """Currency of :attr:`price` or :attr:`base_price`, if known."""
        for money in (self.price, self.base_price):
            if money and money.currency:
                return money.currency
        return None

    @property
    def discount_percent(self) -> int | None:
        """Whole-percent discount off :attr:`base_price`, when computable."""
        if not self.price or not self.base_price:
            return None
        current = self.price.amount
        base = self.base_price.amount
        if current is None or base is None or base <= 0:
            return None
        return max(0, round((base - current) / base * 100))

    @classmethod
    def from_payload(cls, payload: Any) -> "StoreProduct | None":
        """Build a store product from one listing entry, or ``None``.

        Args:
            payload: A product object from a store section or search result.

        Returns:
            The product, or ``None`` when the entry has no key or title.
        """
        if not isinstance(payload, Mapping):
            return None

        title = _opt_str(payload.get("title"))
        key = payload.get("productKey") or payload.get("slug") or payload.get("id")
        if not title or not key:
            return None

        display = payload.get("displayPrice")
        display = display if isinstance(display, Mapping) else {}
        slug = _opt_str(payload.get("slug"))

        return cls(
            key=str(key),
            title=title,
            raw=payload,
            url=absolute_url(_opt_str(payload.get("url")))
            or (absolute_url(f"/store/{slug}") if slug else None),
            product_url=absolute_url(_opt_str(payload.get("url")))
            or (absolute_url(f"/store/{slug}") if slug else None),
            slug=slug,
            category=_opt_str(payload.get("category")),
            product_type=_opt_str(payload.get("productType")),
            thumbnail=_opt_str(payload.get("thumbnail")),
            title_image_url=_opt_str(payload.get("titleImageUrl")),
            platforms=text_list(payload.get("platforms")),
            delivery_methods=text_list(payload.get("deliveryMethods")),
            tag=_opt_str(payload.get("tag")),
            price=Money.from_payload(display.get("currentPrice")),
            base_price=Money.from_payload(display.get("basePrice")),
            on_sale=_opt_bool(display.get("isSale")),
            valid_until=parse_datetime(display.get("validUntil")),
            sku=_opt_str(display.get("sku")),
            choice_discount_eligible=_opt_bool(display.get("choiceDiscountEligible")),
            choice_discount_percent=_opt_int(display.get("choiceDiscountReductionPct")),
            items_count=_opt_int(payload.get("itemsCount")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreProductDetail(StoreProduct):
    """Everything a store product page publishes about one product.

    In addition to the listing fields inherited from :class:`StoreProduct`, the
    detail page adds descriptions, credits, media, ratings, requirements and the
    available editions.
    """

    description: str | None = field(
        default=None, metadata={"doc": "Marketing description (HTML)."}
    )
    description_text: str | None = field(
        default=None, metadata={"doc": "Marketing description as plain text."}
    )
    developers: tuple[str, ...] = field(default=(), metadata={"doc": "Developer names."})
    publishers: tuple[str, ...] = field(default=(), metadata={"doc": "Publisher names."})
    genres: tuple[str, ...] = field(default=(), metadata={"doc": "Genre names."})
    operating_systems: tuple[str, ...] = field(
        default=(), metadata={"doc": "Operating system labels."}
    )
    media: tuple[str, ...] = field(
        default=(), metadata={"doc": "Image and YouTube URLs from the carousel."}
    )
    carousel: tuple[Any, ...] = field(
        default=(), metadata={"doc": "Raw carousel entries."}
    )
    distributions: tuple[StoreDistribution, ...] = field(
        default=(), metadata={"doc": "Ways the product is delivered."}
    )
    editions: tuple[StoreEdition, ...] = field(
        default=(), metadata={"doc": "Available editions."}
    )
    critic_reviews: tuple[CriticReview, ...] = field(
        default=(), metadata={"doc": "Critic reviews."}
    )
    links: tuple[StoreLink, ...] = field(
        default=(), metadata={"doc": "Outbound product links."}
    )
    dlc: bool | None = field(
        default=None, metadata={"doc": "Whether the product is downloadable content."}
    )
    dlc_base_game: str | None = field(
        default=None, metadata={"doc": "Base game required by this DLC."}
    )
    release_tag: str | None = field(
        default=None, metadata={"doc": "Release tag such as preorder."}
    )
    released_at: datetime | None = field(
        default=None, metadata={"doc": "Release date (UTC)."}
    )
    release_end: datetime | None = field(
        default=None, metadata={"doc": "End of the release window (UTC)."}
    )
    esrb_rating: str | None = field(default=None, metadata={"doc": "ESRB rating code."})
    esrb_descriptors: tuple[str, ...] = field(
        default=(), metadata={"doc": "ESRB content descriptors."}
    )
    pegi_rating: str | None = field(default=None, metadata={"doc": "PEGI rating code."})
    pegi_descriptors: tuple[str, ...] = field(
        default=(), metadata={"doc": "PEGI content descriptors."}
    )
    minimum_age: int | None = field(
        default=None, metadata={"doc": "Minimum age from the age gate."}
    )
    system_requirements: str | None = field(
        default=None, metadata={"doc": "System requirements (HTML)."}
    )
    system_requirements_text: str | None = field(
        default=None, metadata={"doc": "System requirements as plain text."}
    )
    vr_system_requirements: str | None = field(
        default=None, metadata={"doc": "VR system requirements (HTML)."}
    )
    legal_disclaimer: str | None = field(
        default=None, metadata={"doc": "Legal / copyright notice."}
    )
    purchase_limit: int | None = field(
        default=None, metadata={"doc": "Maximum units per purchase."}
    )
    available: bool | None = field(
        default=None,
        metadata={"doc": "Whether the product can be bought in this country."},
    )
    region_blocked: bool | None = field(
        default=None, metadata={"doc": "Whether every variant is region blocked."}
    )
    out_of_keys: bool | None = field(
        default=None, metadata={"doc": "Whether the product is out of keys."}
    )
    low_on_keys: bool | None = field(
        default=None, metadata={"doc": "Whether the product is low on keys."}
    )
    requires_steam_linking: bool | None = field(
        default=None, metadata={"doc": "Whether Steam account linking is required."}
    )

    @classmethod
    def from_page(
        cls,
        data: Mapping[str, Any],
        *,
        pricing: Mapping[str, Any] | None = None,
        requested: str | None = None,
    ) -> "StoreProductDetail":
        """Build a store product from the detail object of its page.

        Args:
            data: The product object returned by
                :func:`humblebundle._parser.store_product_detail`.
            pricing: The price block for the product's SKU, when the page
                publishes one.
            requested: The slug or URL the caller asked for, used as a fallback
                key and URL.

        Returns:
            The parsed product detail.
        """
        slug = _opt_str(data.get("slug"))
        key = (
            _opt_str(data.get("key"))
            or slug
            or _opt_str(data.get("id"))
            or requested
            or "product"
        )
        url = absolute_url(f"/store/{slug}") if slug else absolute_url(requested)

        pricing = pricing if isinstance(pricing, Mapping) else {}
        storefront = data.get("storefrontProduct")
        storefront = storefront if isinstance(storefront, Mapping) else {}

        distributions = tuple(
            distribution
            for distribution in (
                StoreDistribution.from_payload(entry)
                for entry in data.get("distributions") or ()
                if isinstance(entry, Mapping)
            )
            if distribution is not None
        )
        editions = tuple(
            edition
            for edition in (
                StoreEdition.from_payload(entry)
                for entry in data.get("editions") or ()
                if isinstance(entry, Mapping)
            )
            if edition is not None
        )
        reviews = tuple(
            review
            for review in (
                CriticReview.from_payload(entry)
                for entry in data.get("criticReviews") or ()
                if isinstance(entry, Mapping)
            )
            if review is not None
        )
        links = tuple(
            link
            for link in (
                StoreLink.from_payload(entry)
                for entry in data.get("otherLinks") or ()
                if isinstance(entry, Mapping)
            )
            if link is not None
        )
        carousel = tuple(data.get("carousel") or ())

        delivery_methods = tuple(
            dict.fromkeys(
                distribution.via for distribution in distributions if distribution.via
            )
        )

        available = None
        if (
            data.get("unavailable") is not None
            or data.get("isAvailableInThisCountry") is not None
        ):
            available = bool(data.get("isAvailableInThisCountry", True)) and not bool(
                data.get("unavailable")
            )

        description = _opt_str(data.get("description"))
        requirements = _opt_str(data.get("systemRequirements"))

        return cls(
            key=str(key),
            title=_opt_str(data.get("title")),
            raw=data,
            url=url,
            product_url=url,
            slug=slug,
            category=_opt_str(storefront.get("category")),
            product_type=_opt_str(data.get("productType")),
            thumbnail=_opt_str(data.get("heroImageUrl")),
            title_image_url=_opt_str(data.get("heroImageUrl")),
            platforms=text_list(data.get("platforms")),
            delivery_methods=delivery_methods,
            tag=_opt_str(data.get("releaseTag")),
            price=Money.from_payload(
                pricing.get("currentPrice") or pricing.get("price")
            ),
            base_price=Money.from_payload(pricing.get("basePrice")),
            on_sale=_opt_bool(pricing.get("isSale")),
            valid_until=parse_datetime(pricing.get("validUntil")),
            sku=_opt_str(pricing.get("sku") or data.get("sku")),
            choice_discount_eligible=_opt_bool(pricing.get("choiceDiscountEligible")),
            choice_discount_percent=_opt_int(pricing.get("choiceDiscountReductionPct")),
            description=description,
            description_text=plain_text(description),
            developers=name_list(data.get("developers")),
            publishers=name_list(data.get("publishers")),
            genres=text_list(storefront.get("genres")),
            operating_systems=name_list(data.get("operatingSystems")),
            media=carousel_urls(carousel),
            carousel=carousel,
            distributions=distributions,
            editions=editions,
            critic_reviews=reviews,
            links=links,
            dlc=_opt_bool(data.get("dlc")),
            dlc_base_game=_opt_str(data.get("dlcBaseGame")),
            release_tag=_opt_str(data.get("releaseTag")),
            released_at=parse_datetime(data.get("releaseValidFrom")),
            release_end=parse_datetime(data.get("releaseValidTo")),
            esrb_rating=_opt_str(data.get("esrbRating")),
            esrb_descriptors=text_list(data.get("esrbRatingDetails")),
            pegi_rating=_opt_str(data.get("pegiRating")),
            pegi_descriptors=text_list(data.get("pegiRatingDetails")),
            minimum_age=_opt_int(data.get("minimumAge")),
            system_requirements=requirements,
            system_requirements_text=plain_text(requirements),
            vr_system_requirements=_opt_str(data.get("vrSystemRequirements")),
            legal_disclaimer=_opt_str(data.get("legalDisclaimer")),
            purchase_limit=_opt_int(data.get("purchaseLimit")),
            available=available,
            region_blocked=_opt_bool(data.get("allVariantsRegionRestricted")),
            out_of_keys=_opt_bool(data.get("outOfKeys")),
            low_on_keys=_opt_bool(data.get("lowOnKeys")),
            requires_steam_linking=_opt_bool(data.get("requiresSteamLinking")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StorePromotion(Product):
    """An editorial store promotion linked from the store landing page."""

    url: str | None = field(default=None, metadata={"doc": "Absolute promotion URL."})
    slug: str | None = field(default=None, metadata={"doc": "Promotion slug."})
    page_type: str | None = field(default=None, metadata={"doc": "Site page type."})
    image: str | None = field(default=None, metadata={"doc": "Card image id."})
    thumbnail: str | None = field(default=None, metadata={"doc": "Card thumbnail URL."})

    @classmethod
    def from_payload(cls, payload: Any) -> "StorePromotion | None":
        """Build a promotion from one landing-page entry, or ``None``."""
        if not isinstance(payload, Mapping):
            return None
        title = _opt_str(payload.get("title"))
        slug = _opt_str(payload.get("slug"))
        key = slug or payload.get("id")
        if not title or not key:
            return None
        card = payload.get("card")
        card = card if isinstance(card, Mapping) else {}
        return cls(
            key=str(key),
            title=title,
            raw=payload,
            url=absolute_url(_opt_str(payload.get("url"))),
            slug=slug,
            page_type=_opt_str(payload.get("pageType")),
            image=_opt_str(card.get("image")),
            thumbnail=_opt_str(card.get("thumbnail")),
        )


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class StoreSection:
    """One carousel, grid or feed of products on a store page."""

    key: str = field(metadata={"doc": "Stable section key derived from its label."})
    title: str | None = field(default=None, metadata={"doc": "Section display title."})
    layout: str | None = field(default=None, metadata={"doc": "Section layout style."})
    card_count: int | None = field(
        default=None, metadata={"doc": "Cards per row, when published."}
    )
    products: tuple[StoreProduct, ...] = field(
        default=(), metadata={"doc": "Products in this section."}
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the section as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "key": self.key,
            "title": self.title,
            "layout": self.layout,
            "card_count": self.card_count,
            "products": [_jsonable(product) for product in self.products],
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    def __repr__(self) -> str:
        label = self.title or self.key
        return f"StoreSection({label!r}, {len(self.products)} products)"

    @classmethod
    def from_payload(
        cls, payload: Mapping[str, Any], *, position: int = 0
    ) -> "StoreSection":
        """Build a section (and its products) from one store page block."""
        header = payload.get("header")
        header = header if isinstance(header, Mapping) else {}
        title = _opt_str(header.get("title")) or _opt_str(payload.get("itemListName"))
        key = (
            slugify(payload.get("itemListName"))
            or slugify(title)
            or f"section-{position}"
        )

        products: dict[str, StoreProduct] = {}
        for entry in payload.get("feedItems") or ():
            if not isinstance(entry, Mapping):
                continue
            product = StoreProduct.from_payload(entry.get("value"))
            if product is not None:
                products.setdefault(product.key, product)

        return cls(
            key=key,
            title=title,
            layout=_opt_str(payload.get("layout")),
            card_count=_opt_int(payload.get("cardCount")),
            products=tuple(products.values()),
            raw=payload,
        )


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class Store(Mapping[str, StoreProduct]):
    """The Humble Store landing page, or a store promotion / category page.

    The object is a mapping of product key to :class:`StoreProduct`, so it can
    be iterated and indexed like the other collections, and it keeps the page
    structure in :attr:`sections` and :attr:`promotions`::

        store = HumbleBundleClient().store()
        len(store)                          # products across every section
        store["cult-of-the-lamb"].price     # lookup by product key
        [s.title for s in store.sections]   # "Featured Deals", ...
        store.section("featured").products  # one section

    Attributes:
        url: URL of the store page.
        sections: The product sections, in page order.
        promotions: Editorial promotion cards linked from the page.
        products: Mapping of product key to :class:`StoreProduct`.
        raw: Untouched landing block, when the page has one.
    """

    url: str | None = field(default=STORE_URL, metadata={"doc": "Store page URL."})
    sections: tuple[StoreSection, ...] = field(
        default=(), metadata={"doc": "Product sections in page order."}
    )
    promotions: tuple[StorePromotion, ...] = field(
        default=(), metadata={"doc": "Editorial promotion cards."}
    )
    products: ProductCollection[StoreProduct] = field(
        default_factory=ProductCollection,
        metadata={"doc": "Product key to StoreProduct mapping."},
    )
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )
    _client: Any = field(
        default=None,
        repr=False,
        compare=False,
        metadata={"doc": "Client used for follow-up calls."},
    )

    def __getitem__(self, key: str) -> StoreProduct:
        return self.products[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.products)

    def __len__(self) -> int:
        return len(self.products)

    def __repr__(self) -> str:
        return f"Store({len(self.sections)} sections, {len(self.products)} products)"

    @property
    def first(self) -> StoreProduct | None:
        """Return the first product, or ``None`` when the store is empty."""
        return self.products.first

    @property
    def titles(self) -> dict[str, str]:
        """Return a ``product key -> title`` mapping."""
        return self.products.titles

    def section(self, name: str) -> StoreSection | None:
        """Return the section called ``name``, or ``None``.

        Matching is case-insensitive and accepts the section key, its display
        title, or the title with spaces replaced by hyphens.

        Args:
            name: A section key such as ``"featured-deals"`` or a title such as
                ``"Featured Deals"``.

        Returns:
            The matching section, or ``None`` when no section matches.
        """
        needle = name.strip().lower()
        key = slugify(name)
        for section in self.sections:
            if needle in {section.key, (section.title or "").lower()} or key == section.key:
                return section
        return None

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the store page as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "url": self.url,
            "sections": [section.to_dict(include_raw=include_raw) for section in self.sections],
            "promotions": [_jsonable(promotion) for promotion in self.promotions],
            "products": self.products.to_dict(include_raw=include_raw),
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    @classmethod
    def from_page(
        cls,
        sections: Iterable[Mapping[str, Any]],
        *,
        promotions: Iterable[Mapping[str, Any]] = (),
        url: str | None = None,
        raw: Mapping[str, Any] | None = None,
        client: Any = None,
    ) -> "Store":
        """Build a store page from its parsed sections and promotions."""
        parsed_sections = tuple(
            StoreSection.from_payload(section, position=position)
            for position, section in enumerate(sections)
        )
        parsed_promotions = tuple(
            promotion
            for promotion in (StorePromotion.from_payload(entry) for entry in promotions)
            if promotion is not None
        )

        products: dict[str, StoreProduct] = {}
        for section in parsed_sections:
            for product in section.products:
                products.setdefault(product.key, product)

        return cls(
            url=url or STORE_URL,
            sections=parsed_sections,
            promotions=parsed_promotions,
            products=ProductCollection(products),
            raw=raw or {},
            _client=client,
        )


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class StoreSearch(Mapping[str, StoreProduct]):
    """One page of Humble Store search results.

    The object is a mapping of product key to :class:`StoreProduct`, and it also
    reports the query, pagination, sort order and the filter counts (facets)
    that came back with the page::

        results = HumbleBundleClient().store_search("witcher")
        results.total                 # number of matching products
        results.facets["genres"]      # {"rpg": 14, "adventure": 17, ...}
        results.next_page()           # the following page, if any

    Attributes:
        query: The search text (empty for browsing the whole store).
        page: Page number, starting at 1.
        pages: Number of available pages.
        total: Total number of matching products.
        per_page: Products requested per page.
        sort: Sort order sent to the site, or ``None`` for relevance.
        refinements: Applied filters, e.g. ``{"genres": ("rpg",)}``.
        facets: Filter names mapped to ``value -> count``.
        products: Mapping of product key to :class:`StoreProduct`.
        url: URL of the search request.
        raw: Untouched search block.
    """

    query: str = field(default="", metadata={"doc": "Search text (empty for browse)."})
    page: int = field(default=1, metadata={"doc": "Page number, starting at 1."})
    pages: int = field(default=0, metadata={"doc": "Number of available pages."})
    total: int = field(default=0, metadata={"doc": "Total number of matches."})
    per_page: int = field(default=0, metadata={"doc": "Products requested per page."})
    sort: str | None = field(
        default=None, metadata={"doc": "Sort order sent to the site."}
    )
    refinements: Mapping[str, tuple[str, ...]] = field(
        default_factory=dict, metadata={"doc": "Applied filters by facet name."}
    )
    facets: Mapping[str, Mapping[str, int]] = field(
        default_factory=dict, metadata={"doc": "Facet name to value/count mapping."}
    )
    products: ProductCollection[StoreProduct] = field(
        default_factory=ProductCollection,
        metadata={"doc": "Product key to StoreProduct mapping."},
    )
    url: str | None = field(default=None, metadata={"doc": "URL of the search request."})
    raw: Mapping[str, Any] = field(
        default_factory=dict, repr=False, compare=False, metadata={"doc": "Source object."}
    )
    _client: Any = field(
        default=None,
        repr=False,
        compare=False,
        metadata={"doc": "Client used to fetch adjacent pages."},
    )

    def __getitem__(self, key: str) -> StoreProduct:
        return self.products[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.products)

    def __len__(self) -> int:
        return len(self.products)

    def __repr__(self) -> str:
        parts = [f"page {self.page}/{self.pages or 1}", f"{self.total} matches"]
        if self.query:
            parts.insert(0, repr(self.query))
        return f"StoreSearch({', '.join(parts)})"

    @property
    def first(self) -> StoreProduct | None:
        """Return the first product, or ``None`` when this page is empty."""
        return self.products.first

    @property
    def titles(self) -> dict[str, str]:
        """Return a ``product key -> title`` mapping."""
        return self.products.titles

    @property
    def has_next(self) -> bool:
        """Whether a later page exists."""
        return self.page < self.pages

    @property
    def has_previous(self) -> bool:
        """Whether an earlier page exists."""
        return self.page > 1

    def next_page(self) -> "StoreSearch":
        """Fetch the following page of results.

        Returns:
            The next :class:`StoreSearch`.

        Raises:
            ValueError: When this is the last page.
        """
        if not self.has_next:
            raise ValueError(f"page {self.page} is the last page of the results")
        return self._page(self.page + 1)

    def previous_page(self) -> "StoreSearch":
        """Fetch the previous page of results.

        Returns:
            The previous :class:`StoreSearch`.

        Raises:
            ValueError: When this is the first page.
        """
        if not self.has_previous:
            raise ValueError(f"page {self.page} is the first page of the results")
        return self._page(self.page - 1)

    def _page(self, number: int) -> "StoreSearch":
        client = self._client
        if client is None:
            from .client import HumbleBundleClient

            client = HumbleBundleClient()
        return client.store_search(
            self.query,
            page=number,
            per_page=self.per_page or 25,
            sort=self.sort,
            **self.refinements,
        )

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        """Return the search results as a JSON-serialisable dictionary."""
        data: dict[str, Any] = {
            "query": self.query,
            "page": self.page,
            "pages": self.pages,
            "total": self.total,
            "per_page": self.per_page,
            "sort": self.sort,
            "refinements": _jsonable(self.refinements),
            "facets": _jsonable(self.facets),
            "products": self.products.to_dict(include_raw=include_raw),
        }
        if include_raw and self.raw:
            data["raw"] = _jsonable(self.raw)
        return data

    @classmethod
    def from_page(
        cls,
        block: Mapping[str, Any],
        *,
        query: str = "",
        page: int = 1,
        per_page: int = 0,
        sort: str | None = None,
        refinements: Mapping[str, Iterable[str]] | None = None,
        url: str | None = None,
        client: Any = None,
    ) -> "StoreSearch":
        """Build a search page from the parsed search block."""
        pagination = block.get("pagination")
        pagination = pagination if isinstance(pagination, Mapping) else {}

        products: dict[str, StoreProduct] = {}
        for entry in block.get("products") or ():
            product = StoreProduct.from_payload(entry)
            if product is not None:
                products.setdefault(product.key, product)

        facets: dict[str, dict[str, int]] = {}
        raw_facets = block.get("facets")
        if isinstance(raw_facets, Mapping):
            for name, values in raw_facets.items():
                if not isinstance(values, Mapping):
                    continue
                counts = {
                    str(value): int(count)
                    for value, count in values.items()
                    if _opt_int(count) is not None
                }
                if counts:
                    facets[str(name)] = counts

        applied: dict[str, tuple[str, ...]] = {}
        for name, values in (refinements or {}).items():
            cleaned = text_list(values)
            if cleaned:
                applied[str(name)] = cleaned

        return cls(
            query=query,
            page=_opt_int(pagination.get("page")) or page,
            pages=_opt_int(pagination.get("totalPages")) or 0,
            total=_opt_int(pagination.get("total")) or 0,
            per_page=per_page,
            sort=sort or None,
            refinements=applied,
            facets=facets,
            products=ProductCollection(products),
            url=url,
            raw=block,
            _client=client,
        )


def describe_models() -> dict[str, Any]:
    """Describe the public models as a JSON-serialisable dictionary.

    This powers the ``humblebundle schema`` command and gives AI agents a
    machine-readable summary of the data the library returns.

    Returns:
        A dictionary with ``categories`` and ``models`` keys. Each model lists
        its fields, their type annotations and their descriptions.
    """

    def describe(model: type) -> dict[str, Any]:
        entries: dict[str, Any] = {}
        for item in fields(model):
            if item.name in _HIDDEN_FIELDS or item.name.startswith("_"):
                continue
            entries[item.name] = {
                "type": str(item.type),
                "description": item.metadata.get("doc", ""),
            }
        summary = (model.__doc__ or "").strip().splitlines()[0]
        return {"description": summary, "fields": entries}

    return {
        "categories": [member.value for member in Category],
        "store_sorts": [member.value for member in StoreSort],
        "models": {
            "Bundle": describe(Bundle),
            "BundleItem": describe(BundleItem),
            "ChoiceGame": describe(ChoiceGame),
            "CriticReview": describe(CriticReview),
            "HumbleChoice": describe(HumbleChoice),
            "Money": {
                "description": (Money.__doc__ or "").strip().splitlines()[0],
                "fields": {
                    "amount": {"type": "float | None", "description": "Decimal amount."},
                    "currency": {
                        "type": "str | None",
                        "description": "ISO-4217 currency code.",
                    },
                },
            },
            "Store": describe(Store),
            "StoreDistribution": describe(StoreDistribution),
            "StoreEdition": describe(StoreEdition),
            "StoreLink": describe(StoreLink),
            "StoreProduct": describe(StoreProduct),
            "StoreProductDetail": describe(StoreProductDetail),
            "StorePromotion": describe(StorePromotion),
            "StoreSearch": describe(StoreSearch),
            "StoreSection": describe(StoreSection),
            "Tier": describe(Tier),
        },
    }
