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
)
```

| Method | Returns | Network |
| --- | --- | --- |
| `bundles(categories=None)` | `ProductCollection[Bundle]` | one request per category |
| `bundle(slug_or_url)` | `Bundle` (tiers populated) | one request |
| `items(bundle_or_slug)` | `ProductCollection[BundleItem]` | none if tiers already parsed, else one |
| `choices(month=None, year=None)` | `HumbleChoice` | one request |
| `login(username, password, **options)` | `None` | two requests |
| `close()` | `None` | — |

Also: `http` (the transport), `session` (the underlying `requests.Session` or
`None`), and context-manager support.

`source` accepts any object with `get_text(path_or_url: str) -> str`. This is the
seam used by tests and by applications that cache pages or route through a
proxy.

## `AsyncHumbleBundleClient`

Same surface with `await`, plus `async with`. Each call runs in a worker thread
via `asyncio.to_thread`, so the event loop stays responsive.

```python
AsyncHumbleBundleClient(client=None, **options)
await client.bundles(...) / bundle(...) / items(...) / choices(...) / login(...)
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
│   └── BundleNotFoundError
└── AuthenticationError
```

## Advanced: `HttpClient`

```python
from humblebundle import HttpClient

with HttpClient(timeout=10, retries=2) as http:
    html = http.get_text("games")
```

`HttpClient` is the default transport: browser headers, timeout, retries with
exponential backoff, `Retry-After` support, and `FetchError`/`RateLimitError`
translation. Subclass it or pass your own object with a compatible `get_text`
method to `HumbleBundleClient(source=...)`.
