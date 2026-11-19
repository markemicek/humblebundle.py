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
    media_urls,
    name_list,
    parse_datetime,
    text_list,
    utcnow,
)

__all__ = [
    "Bundle",
    "BundleItem",
    "Category",
    "ChoiceGame",
    "HumbleChoice",
    "Money",
    "Product",
    "ProductCollection",
    "Tier",
    "describe_models",
]

MEMBERSHIP_URL = f"{BASE_URL}/membership"

#: Fields that are deliberately hidden from ``keys()``/``to_dict()``.
_HIDDEN_FIELDS = frozenset({"raw"})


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
    if isinstance(value, (Money, Product, Tier, HumbleChoice)):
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
        "models": {
            "Bundle": describe(Bundle),
            "BundleItem": describe(BundleItem),
            "ChoiceGame": describe(ChoiceGame),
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
            "Tier": describe(Tier),
        },
    }
