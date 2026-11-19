# API reference

All public names are importable from `humblebundle` directly. Every class and
function carries a docstring, so `help(...)` and IDE tooltips are authoritative;
this page is the map.

## `HumbleBundleClient`

```python
HumbleBundleClient(
    *,
    timeout: float = 30.0,
    retries: int = 3,
    user_agent: str | None = None,
    session: requests.Session | None = None,
    source: HtmlSource | None = None,
    base_url: str = "https://www.humblebundle.com",
    age_gate_birthdate: str | None = "1990-01-01",
    store_search_action: str | None = None,
)
```

| Method | Returns | Network |
| --- | --- | --- |
| `bundles(categories=None)` | `ProductCollection[Bundle]` | one request per category |
| `bundle(slug_or_url)` | `Bundle` (tiers populated) | one request |
| `items(bundle_or_slug)` | `ProductCollection[BundleItem]` | none if tiers already parsed, else one |
| `choices(month=None, year=None)` | `HumbleChoice` | one request |
| `store(path_or_url="store")` | `Store` | one request |
| `store_product(slug_or_url, birthdate=None)` | `StoreProductDetail` | one request (two when age-gated) |
| `store_search(query="", **options)` | `StoreSearch` | one request, plus one when discovering the search action |
| `login(username, password, **options)` | `None` | two requests |
| `close()` | `None` | — |

Also: `http` (the transport), `session` (the underlying `requests.Session` or
`None`), `absolute_url(target)` and context-manager support.

`source` accepts any object with `get_text(path_or_url: str) -> str`. The store
search additionally uses `post_text(path_or_url, data, *, headers=None)` and the
age gate uses `set_cookie(name, value, *, domain=...)`; both are looked up
defensively, so a `get_text`-only source still serves the read-only API.

## `AsyncHumbleBundleClient`

Same surface with `await`, plus `async with`. Each call runs in a worker thread
via `asyncio.to_thread`, so the event loop stays responsive.

```python
AsyncHumbleBundleClient(client=None, **options)
await client.bundles(...) / bundle(...) / items(...) / choices(...)
await client.store(...) / store_product(...) / store_search(...) / login(...)
```

## Models

All models are frozen (`dataclasses.FrozenInstanceError` on assignment), use
`__slots__`, and are constructed with keyword arguments only.

### `Product` (base class)

| Member | Description |
| --- | --- |
| `key` | Stable machine key (product key, slug or id) |
| `name` | Alias of `key` |
| `title` | Display title |
| `raw` | Untouched source payload |
| `keys()` | Public field names (excludes `raw` and private fields) |
| `product[field]` | Attribute access by name; `KeyError` when unknown |
| `field in product` | Membership test |
| `product.get(field, default)` | Safe access |
| `to_dict(include_raw=False)` | JSON-serialisable dictionary |
| `repr(product)` | `Bundle('Survival Fittest')` |

### `Bundle`

Feed and bundle-page fields: `url`/`product_url`, `slug`, `category`,
`product_type`, `description`, `headline`, `bundle_types`, `logo_image_url`,
`thumbnail`, `title_image_url`, `items_count`, `included_item_titles`
(`highlights`), `price`, `base_price`, `retail_value`, `on_sale`, `platforms`,
`delivery_methods`, `start_date`, `end_date`, `num_sold` (`bundles_sold`),
`tiers`, `raw`.

Extra members:

* `items()` → `ProductCollection[BundleItem]` — reuses `tiers` when present.
* `supports(platform)` → `bool` — case-insensitive platform check.
* `is_expired` → `bool | None` — `end_date` in the past (`None` when unknown).
* `currency` → `str | None` — first known currency among the price fields.
* `stepin()` — deprecated alias of `items()`.

### `BundleItem`

`key`, `title` (`Title` alias), `description`, `image`, `thumbnail`,
`msrp: Money | None`, `developers`, `publishers`, `delivery_methods`,
`platforms`, `item_content_type`, `media`, `carousel`, `tpkd_skus`, `tier_key`,
`tier_sku`, `currency`, `raw`.

### `Tier`

`key`, `name`, `price: Money | None`, `items: tuple[BundleItem, ...]`, `raw`.

### `ChoiceGame`

`key`, `title`, `description`, `thumbnail`, `price: Money | None`, `developers`,
`genres`, `delivery_methods`, `platforms`, `media`, `product_url`, `parent_url`,
`product_type`, `end_date`, `on_sale`, `currency`, `raw`.

### `HumbleChoice`

A `Mapping[str, ChoiceGame]` with `month`, `year`, `url`, `games`, `raw` and
`to_dict(include_raw=False)`.

### `Money`

`amount: float | None`, `currency: str | None`. Supports `float(money)`,
`str(money)` (`"19.50 USD"`), truthiness, `to_dict()` and
`Money.from_payload(value)` which understands both `{"amount": ...}` and
`{"centAmount": ..., "fractionDigits": ...}`.

### `Store`

A `Mapping[str, StoreProduct]` describing one store page — the landing page, a
promotion page or a category feed.

| Member | Description |
| --- | --- |
| `url` | Absolute URL of the page |
| `sections` | `tuple[StoreSection, ...]` in page order |
| `promotions` | `tuple[StorePromotion, ...]` linked from the page |
| `products` | `ProductCollection[StoreProduct]` across every section |
| `first`, `titles` | Convenience accessors |
| `section(name)` | Section by key, title or hyphenated title (`None` if absent) |
| `to_dict(include_raw=False)` | `{url, sections, promotions, products}` |

### `StoreSection`

`key` (slugified title), `title`, `layout`, `card_count`,
`products: tuple[StoreProduct, ...]`, `raw`.

### `StoreProduct`

Listing fields: `url`/`product_url`, `slug`, `category`, `product_type`,
`thumbnail`, `title_image_url`, `platforms`, `delivery_methods`, `tag`, `price`,
`base_price`, `on_sale`, `valid_until`, `sku`, `choice_discount_eligible`,
`choice_discount_percent`, `items_count`, `raw`.

Extra members: `currency` → `str | None`, `discount_percent` → `int | None`
(whole percent off `base_price`).

### `StoreProductDetail`

Everything `StoreProduct` exposes plus `description`, `description_text`
(HTML stripped), `developers`, `publishers`, `genres`, `operating_systems`,
`media` (image and YouTube URLs), `carousel`, `distributions`, `editions`,
`critic_reviews`, `links`, `dlc`, `dlc_base_game`, `release_tag`, `released_at`,
`release_end`, `esrb_rating`, `esrb_descriptors`, `pegi_rating`,
`pegi_descriptors`, `minimum_age`, `system_requirements`,
`system_requirements_text`, `vr_system_requirements`, `legal_disclaimer`,
`purchase_limit`, `available`, `region_blocked`, `out_of_keys`, `low_on_keys`,
`requires_steam_linking`.

Prices come from a separate object on the page and are matched on the product
SKU, so `price`, `base_price` and `on_sale` are populated here too.

### `StoreDistribution`, `StoreEdition`, `StoreLink`, `CriticReview`

* `StoreDistribution`: `key`, `sku`, `platforms`, `via`, `operating_systems`,
  `inventory_state`, `region_blocked`, `default`.
* `StoreEdition`: `key`, `name`, `sku`, `price`, `base_price`, `available`,
  `raw`.
* `StoreLink`: `title`, `url`.
* `CriticReview`: `source`, `score`, `reviewer`, `text`, `url`.

### `StorePromotion`

A `Product` with `url`, `slug`, `page_type`, `image`, `thumbnail`.

### `StoreSearch`

A `Mapping[str, StoreProduct]` for one page of search results, carrying
`query`, `page`, `pages`, `total`, `per_page`, `sort`,
`refinements: Mapping[str, tuple[str, ...]]`,
`facets: Mapping[str, Mapping[str, int]]`, `products`, `url`, `raw`.

Extra members: `first`, `titles`, `has_next`, `has_previous`, `next_page()`,
`previous_page()` (both raise `ValueError` at the edge) and
`to_dict(include_raw=False)`.

### `StoreSort`

A `str` enum: `RELEVANCE`, `TOP_DISCOUNTS`, `ALPHABETICAL`, `NEWEST`.
`StoreSort.coerce(value)` accepts the enum, its values, aliases such as
`"discounts"`, `"a-z"` and `"new"`, and `None` (meaning relevance).
`.request_value` is what is sent to the site (`""` for relevance, which is
omitted from the request).

### `ProductCollection`

Immutable `Mapping[str, P]` with `first`, `titles`, `search(text)`,
`to_dict(include_raw=False)`.

### `Category`

`GAMES`, `BOOKS`, `SOFTWARE`, `BUNDLES`, `ALL` (a `str` enum). Use
`Category.coerce(value)` for string input; unknown values raise `ValueError`.

## Functions

| Function | Purpose |
| --- | --- |
| `bundles(categories=None)` | `get.bundles` on the per-thread default client |
| `bundle(slug_or_url)` | same, for one bundle |
| `items(bundle_or_slug)` | same, for bundle contents |
| `choices(month=None, year=None)` | same, for Humble Choice |
| `store(path_or_url="store")` | same, for a store page |
| `store_product(slug_or_url, birthdate=None)` | same, for one store product |
| `store_search(query="", **options)` | same, for store search |
| `default_client()` | the per-thread shared client |
| `set_default_client(client)` | install your own client for this thread |
| `reset_default_client()` | close and forget the shared client |
| `configure_logging(level, stream=None, fmt=...)` | stderr handler on `humblebundle` |
| `silence()` | remove handlers, set `CRITICAL` |
| `get_logger(name=None)` | namespaced logger |
| `describe_models()` | machine-readable model schema (JSON-serialisable) |

## Exceptions

```
HumbleBundleError
├── FetchError            url, status_code
│   └── RateLimitError    HTTP 429 after retries
├── PageDataError
│   ├── BundleNotFoundError
│   └── StoreProductNotFoundError
├── AgeVerificationError  age gate could not be answered
└── AuthenticationError
```

## Advanced: `HttpClient`

```python
from humblebundle import HttpClient

with HttpClient(timeout=10, retries=2) as http:
    html = http.get_text("games")
    reply = http.post_text("search", [("_1_query", "witcher")],
                           headers={"next-action": "..."})
    http.set_cookie("age_gate_verified_birthdate", "1990-01-01")
```

`HttpClient` is the default transport: browser headers, timeout, retries with
exponential backoff, `Retry-After` support, and `FetchError`/`RateLimitError`
translation.

* `get_text(path_or_url)` — GET, through the shared `requests.Session`.
* `post_text(path_or_url, data, *, headers=None)` — multipart form POST, sent
  with `http.client` because Cloudflare blocks the `requests`/`urllib3` TLS
  fingerprint on the Next.js server-action endpoint provided for the store
  search. Cookies set with `set_cookie` therefore do not travel with it; the
  search endpoint does not need them.
* `set_cookie(name, value, *, domain=".humblebundle.com")` — stores a cookie on
  the session (used to answer the store's age gate).

Subclass it, or pass your own object with a compatible `get_text` method to
`HumbleBundleClient(source=...)`.
