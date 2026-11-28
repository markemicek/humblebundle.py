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
    actions: Mapping[str, str] | None = None,
    auth: SessionManager | None = None,
)
```

Passing `auth` a :class:`SessionManager` lets the client read account pages: it
applies the session's cookies to the transport before each request, and renews
the session once (then raises :class:`SessionExpiredError`) if a page answers
HTTP 401. Public data never needs it. See [Authentication](#authentication).

`actions` overrides the Next.js server-action ids the account calls use, as
`{"filterUserLibrary": "60072667..."}`. Ids are content hashes that rotate with
each deployment, so by default each one is discovered from the site's JavaScript
bundles on first use and cached for the client's lifetime.

| Method | Returns | Network |
| --- | --- | --- |
| `bundles(categories=None)` | `ProductCollection[Bundle]` | one request per category |
| `bundle(slug_or_url)` | `Bundle` (tiers populated) | one request |
| `items(bundle_or_slug)` | `ProductCollection[BundleItem]` | none if tiers already parsed, else one |
| `choices(month=None, year=None)` | `HumbleChoice` | one request |
| `store(path_or_url="store")` | `Store` | one request |
| `store_product(slug_or_url, birthdate=None)` | `StoreProductDetail` | one request (two when age-gated) |
| `store_search(query="", **options)` | `StoreSearch` | one request, plus one when discovering the search action |
| `wallet()` | `Wallet` | one request |
| `account()` | `Account` (with its `Wallet`) | one request, or two when the balance is available |
| `library(**options)` | `Library` | one request for purchases, one for the bundle list |
| `library_bundles(*, refresh=False)` | `tuple[LibraryItem, ...]` | one request (cached after the first; `refresh=True` re-reads) |
| `library_item(item_or_id)` | `LibraryItem` (keys and files populated) | one request, plus a library lookup when a title is given |
| `download_manifest(item_or_id, *, download_key=None, platform=None)` | `DownloadManifest` | one POST, plus the item page when a string is given |
| `download(item_or_id, destination, **options)` | `DownloadReport` | the manifest request, then one request per file |
| `orders(sort=None, *, page=1)` | `OrderHistory` | one request |
| `order(order_number_or_id)` | `Order` | one request, or two when the listing lacks line items |
| `wishlist()` | never returns — raises `WishlistUnavailableError` | — |
| `close()` | `None` | — |

Every account method raises :class:`AuthenticationError` when the client has no
session, rather than reporting a page-parse failure.

The account methods take the same clear arguments as the CLI:

```python
library = client.library(
    page=1,
    per_page=100,               # 1..500
    sort=LibrarySort.TITLE_A_TO_Z,    # or "a-to-z"
    query="soundtrack",         # server-side title filter
    hide_revealed=False,
    hide_expired=False,
    kind=LibraryKind.BUNDLE,    # or "bundle"; None/"both" keeps everything
)
orders = client.orders(OrderSort.TOTAL, page=2)
manifest = client.download_manifest("Project Winter Soundtrack", platform="audio")
report = client.download("Project Winter Soundtrack", "./music", verify=True)
```

Also: `http` (the transport), `session` (the underlying `requests.Session` or
`None`), `auth` (the configured :class:`SessionManager`, or `None`),
`auth_status()`, `absolute_url(target)` and context-manager support.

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
await client.store(...) / store_product(...) / store_search(...)
await client.wallet() / account() / library() / library_item()
await client.download_manifest(...) / download(...) / orders() / order(...)
client.auth_status() / a copy of the sync methods, off the event loop
```

`AsyncHumbleBundleClient` has no `login` of its own; configure a
:class:`SessionManager` on the underlying sync client it wraps.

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

## Account models

### `Wallet`

`balance: Money`, `currency`, `total_minor` (the balance in the smallest unit).
It is a `Product`, so it also has `key`, `title` and `raw`.

```python
wallet = client.wallet()
float(wallet.balance)        # 12.34
wallet.total_minor           # 1234
```

### `Account`

`email`, `email_verified`, `created_at`, `country` (detected at sign-up),
`steam_account_id`, `newsletter`, `registration_method`, `wallet` (when one was
requested alongside it), `url`.

### `Library`

A `Mapping[str, LibraryItem]` with the request's own metadata:

| Member | Description |
| --- | --- |
| `query`, `page`, `pages`, `total`, `per_page`, `sort` | what was asked for |
| `kind` | which entries the page holds: `"both"`, `"purchased"` or `"bundle"` |
| `entries` | `ProductCollection[LibraryItem]` |
| `bundles` | the bundle entries listed alongside the page, whatever `kind` was |
| `first`, `titles` | convenience accessors |
| `has_next`, `has_previous`, `next_page()`, `previous_page()` | pagination; both raise `ValueError` at the edge |
| `search(query)` | a new `Library` for a server-side title filter |
| `to_dict(include_raw=False)` | `{query, page, pages, total, per_page, sort, kind, items}` |

The library page keeps two lists and `library()` can serve either one. The
**Purchased** tab is paginated and searchable, so it comes from a server action;
the **Bundles** tab is rendered into the page payload, is not paginated and has
no search box. `kind` therefore also decides how many requests are made:
`"purchased"` posts the action, `"bundle"` reads the page payload, and `"both"`
(the default) does both, adding the bundles to page 1 and counting them in
`total`, because `library.total` should be the size of the whole library.

### `LibraryItem`

Everything `Product` exposes plus `subtitle`, `item_type`, `content_type`
(`"steam"`, `"download_drm_free"`, `"uplay"`, `"external_key"`, `"bundle"`, ...),
`content_id`, `product_entitlement_id`, `delivery_methods`, `release_date`,
`choice_date`, `preorder`, `product_keys`, `downloads`, `library_url`.

Buying a bundle gives you two kinds of entry: the bundle itself, and each product
it contains as an ordinary item that names the bundle in `subtitle`. So
`subtitle` is how you ask "what did that bundle give me" without guessing:

```python
from humblebundle import HumbleBundleClient

library = HumbleBundleClient(auth=auth).library(per_page=500)
bundles = [item for item in library.values() if item.is_bundle]
members = [item for item in library.values() if "Humble LEGO" in (item.subtitle or "")]

only_bundles = HumbleBundleClient(auth=auth).library(kind="bundle")
```

Extra members:

| Member | Description |
| --- | --- |
| `is_bundle` | whether this entry *is* a bundle (`entitlement-group` row or `content_type == "bundle"`) |
| `is_group` | whether this entry groups others rather than being one |
| `has_keys` | whether the item carries a product key |
| `has_downloads` | whether it carries files |
| `files` | every `DownloadFile` of every download group, in page order |
| `platforms` | the platform labels of its download groups |
| `download(platform=None)` | one download group, or the first when `platform` is `None` |
| `redeemable_keys()` | the keys that are neither redeemed nor expired |

The CLI exposes the same two questions as `library list --kind bundle` /
`--kind purchase` (entry kind) and `library list --from-bundle BUNDLE`
(membership by `subtitle`).

### `LibraryKey`

`title`, `subtitle`, `key` (a :class:`Secret`, so `repr()`, logs and `to_dict()`
show `***`), `key_type` (the platform, e.g. `"steam"`), `redeemable`,
`direct_redeem`, `redeemed_at`, `expired`, `unavailable_after`, `redemption_url`,
`instructions` (HTML stripped), `raw`.

Extra members: `reveal()` → the key material, `is_redeemed`.

### `LibraryDownload`

One download group — a platform or format bundle:

`key`, `entitlement_id`, `title`, `subproduct` (the machine name of the group's
parent on the item page), `platform`, `download_type`, `delivery_methods`,
`desktop_app_only`, `notes`, `files: tuple[DownloadFile, ...]`, and the
`total_bytes` sum.

humblebundle.com nests these two levels deep on the item page (a subproduct that
holds the groups, each group holding its files); the model flattens that, so
`item.downloads` is always one entry per group. `entitlement_id` is the id of
the `entitlements.downloads` entry the group belongs to — the id the site's own
download button sends to `getSignedUrlsForEntitlements`.

### `DownloadFile`

`name` (format label such as `"ZIP"` or `"PDF"`), `filename`, `size`
(`"156.9 MB"`), `size_bytes`, `md5`, `sha1`, `arch`, `uploaded_at`, `url`,
`torrent_url`, `stream_urls`.

`url` and `torrent_url` are signed and time-limited; the item page already
publishes them for the files it lists, and `download_manifest()` signs the rest.
The site publishes `url.web` as a bare filename, which is what `filename` holds.

### `DownloadManifest`

`item_id`, `title`, `expires_at`, `files: tuple[DownloadFile, ...]`, `raw`, plus
`urls` (`{filename: signed URL}`) and `file(name)` (match by filename or format
label, case-insensitive).

**Nothing is fetched.** The manifest is the map, not the vehicle. To write the
files, hand it to a :class:`Downloader` (or call
`client.download(...)`, which does both steps).

### `OrderHistory`

A `Mapping[str, Order]` keyed by order number, with `page`, `pages`, `total`,
`sort`, `orders`, `url`, `raw`, plus `first`, `titles`, `has_next`,
`has_previous`, `next_page()`, `previous_page()` and `to_dict(include_raw=False)`.

### `Order`

`order_number` (the item's key), `order_id` (the UUID its page is keyed by),
`status`, `payment_status`, `created_at`, `currency`, `total` (what was charged,
with tax), `subtotal` (before tax), `tax_total`, `taxes: tuple[(name, Money), ...]`,
`donations: tuple[(name, Money), ...]` (the charity and gratuity splits),
`items: tuple[OrderItem, ...]`, `payment_method`, `email`, `country`, `url`.

The listing's line prices are net, so `item.total_price` + `donations` + `tax_total`
reconciles with `total`.

Some orders publish tax portions that are all zero; in that case `taxes` reports
a single `("Tax", tax_total)` line rather than a breakdown that does not add up.

### `OrderItem`

A product inside an order: `quantity`, `price` (unit), `total_price` (line),
`product_slug`, `product_id`, `category`, `store_url`, plus the usual `Product`
fields.

### `LibraryKind`, `LibrarySort` and `OrderSort`

`str` enums. `LibraryKind`: `BOTH = "both"` (the default), `PURCHASED =
"purchased"`, `BUNDLE = "bundle"`. `LibrarySort`: `MOST_RECENT = "mostRecent"`,
`TITLE_A_TO_Z = "aToZ"`, `TITLE_Z_TO_A = "zToA"`. `OrderSort`:
`NEWEST = "newest"`, `OLDEST = "oldest"`, `TOTAL`, `STATUS`, `NUMBER`.
All have `coerce(value)` that accepts the enum, its values, aliases (`"a-z"`,
`"title"`, `"date"`, `"price"`, `"purchases"`, `"bundles"`, `"none"`, ...) and
`None` (the default). `LibraryKind.coerce(None)` is `BOTH`, so leaving the filter
off lists everything: a filter nobody asked for would be a bug. The site sorts
the library server-side but not the order history, so `orders()` sorts the page
locally.

## Downloading

`DownloadManifest` describes; this section writes. Both the client method and
the CLI use the same implementation.

### `Downloader`

`Downloader(client=None, *, overwrite=False, verify=True, attempts=2,
chunk_size=65536, timeout=None, progress=None, stream=None)`

Writes the files of a manifest, with one policy for a whole batch:

| Method | Description |
| --- | --- |
| `save(manifest, destination, *, files=None, torrent=False)` | write every selected file; returns a `DownloadReport` |
| `save_item(item_or_id, destination, **options)` | fetch the manifest with the client, then `save()` |
| `save_file(file, path, *, torrent=False, relative=None)` | write one `DownloadFile`; returns a `DownloadedFile` |
| `close()` | release the temporary transport created when no client was given |

Behaviour:

* each file is streamed into `name.part` and moved into place with
  `os.replace` only after the transfer completed **and** the published `sha1`
  (or `md5`) matched, so an interrupted download never leaves a truncated file
  under the real name;
* an existing file is skipped, without a request, unless `overwrite=True`;
* each file is restarted up to `attempts` times on a transport error, and the
  transport itself still applies the client's retry/`Retry-After` policy to the
  start of the response;
* a transport failure is recorded on the report; a checksum mismatch, an
  unusable destination or a file name that would escape the destination raises
  `DownloadError`;
* `progress` receives a `DownloadProgress` when a file starts, after each
  chunk, and when it finishes. The library never prints, so this is the only
  way to observe a transfer from inside the library.

### `DownloadReport`, `DownloadedFile`, `DownloadProgress`

* `DownloadReport`: `item_id`, `title`, `root` (absolute destination), `files`,
  plus `saved`, `skipped`, `failed`, `bytes_written`, `ok`, iteration over
  `files` and `to_dict()`.
* `DownloadedFile`: `filename` (relative), `path` (absolute, `""` when nothing
  was written), `size_bytes`, `status`, `url`, `status_code`, `verified`,
  `error`, plus `ok` and `to_dict()`.
* `DownloadProgress`: `filename`, `bytes_written`, `total_bytes`, `status`
  (`None` while running), plus `fraction` and `to_dict()`.
* `DownloadStatus`: `SAVED`, `SKIPPED`, `FAILED`.

`humblebundle.download.select_files(manifest, *, files=None, torrent=False)` is
the selection rule on its own: it matches a filename or a format label
case-insensitively and raises `DownloadError` when nothing matched.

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
| `wallet()` | same, for the store credit balance |
| `account()` | same, for the signed-in profile |
| `library(**options)` | same, for one page of the library |
| `library_bundles(*, refresh=False)` | same, for the bundle entries of the library |
| `library_item(item_or_id)` | same, for one owned item with its keys and files |
| `download_manifest(item_or_id, **options)` | same, for the signed download URLs |
| `download(item_or_id, destination, **options)` | same, for writing an item's files to disk |
| `orders(sort=None, *, page=1)` | same, for the order history |
| `order(order_number_or_id)` | same, for one order |
| `wishlist()` | same; always raises `WishlistUnavailableError` |
| `default_client()` | the per-thread shared client |
| `set_default_client(client)` | install your own client for this thread |
| `reset_default_client()` | close and forget the shared client |
| `configure_logging(level, stream=None, fmt=...)` | stderr handler on `humblebundle` |
| `silence()` | remove handlers, set `CRITICAL` |
| `get_logger(name=None)` | namespaced logger |
| `describe_models()` | machine-readable model schema (JSON-serialisable) |

Also exported from `humblebundle`: `AUTH_BASE_URL`, `COOKIE_DOMAIN`,
`ORY_SESSION_COOKIE`, `AuthMethod`, `AuthSession`, `AuthStatus`, `Authenticator`,
`Cookie`, `CookieAuthenticator`, `Credentials`, `KratosAuthenticator`,
`MemorySessionStore`, `Secret`, `SessionManager`, `SessionStore`, and the auth
exceptions listed above.

## Exceptions

```
HumbleBundleError
├── FetchError            url, status_code
│   └── RateLimitError    HTTP 429 after retries
├── PageDataError
│   ├── BundleNotFoundError
│   ├── StoreProductNotFoundError
│   ├── LibraryItemNotFoundError   no owned item matched (message lists matches)
│   └── OrderNotFoundError         no order on the account has that number or id
├── AgeVerificationError  age gate could not be answered
├── WishlistUnavailableError  the wishlist is switched off site-wide
├── DownloadError  a file could not be written, or the request made no sense
│   └── ChecksumMismatchError  the bytes did not match the published checksum
└── AuthenticationError   sign-in or session rejected
    ├── InvalidCredentialsError  the e-mail/password pair was refused
    ├── ProviderSignInRequiredError  the account has no password (use a cookie)
    ├── SecondFactorRequiredError  a 2FA code is needed (pass totp=callable)
    ├── SessionExpiredError  a stored session was rejected after renewal
    └── AccountLockedError  sign-in throttled or the account locked
```

Every account method raises `AuthenticationError` when the client has no
session — before any page is parsed — so a signed-out caller is told to sign in
rather than being handed a `PageDataError` about a page it was never allowed to
read.

`LibraryItemNotFoundError` reports the candidates it considered, because the
library is large and a near-miss (a title in another edition) is far more likely
than a genuinely missing item. `WishlistUnavailableError` is raised from
`wishlist()` unconditionally: the feature is off site-wide, so the call is not
retried.

The message of `InvalidCredentialsError` is deliberately generic so a caller
cannot tell whether the e-mail address or the password was wrong — Kratos asks
for the identifier before the password and reports whether the account exists.

## Authentication

Humble Bundle signs in through an Ory (Kratos) deployment at
`auth.humblebundle.com`. The library wraps that in three seams:

* **`Authenticator`** — knows *how* to sign in and returns an
  [`AuthSession`](#authsession-and-authstatus). Two ship: `KratosAuthenticator`
  (password, optional one-time code) and `CookieAuthenticator` (a session cookie exported
  from a signed-in browser).
* **`SessionStore`** — knows *where* a session lives. `MemorySessionStore` is
  process-local; persistence is the caller's job (e.g. Redis/Postgres/KMS for a
  multi-user service). `SessionManager` owns the lifecycle: it reuses a cached
  or stored session until it is within `refresh_skew` of expiring, then signs in
  again. `SessionManager(..., keep_alive=True)` starts a daemon thread that does
  that in the background, so a process that runs for days never loses the
  session mid-request; `stop()`, `close()` and `logout()` end it.
* **[`Secret`](#secret)**, `AuthSession`, `AuthStatus`, and the auth exceptions
  below.

Every way the site lets a person sign in with a password is covered:

| Sign-in method | Authenticator | Headless? |
| --- | --- | --- |
| E-mail + password | `KratosAuthenticator` | yes |
| …plus TOTP | `KratosAuthenticator(totp=...)` | yes |
| …plus a backup code (`lookup_secret`) | `KratosAuthenticator(totp=...)` | yes |
| …plus an e-mailed/SMS code (`code`) | `KratosAuthenticator(totp=...)` | yes |
| …plus a security key (WebAuthn) | — | no: needs the hardware |
| Any of the above, via a pasted cookie | `CookieAuthenticator` | yes |

```python
from humblebundle import (
    CookieAuthenticator, HumbleBundleClient, KratosAuthenticator,
    SessionManager,
)

# Option 1: password (kept only for the handshake, never stored).
auth = SessionManager(
    KratosAuthenticator(email="me@example.com", password="...")
)

# Option 2: a session cookie exported from a signed-in browser (no password).
auth = SessionManager(CookieAuthenticator.from_header(cookie_header))

client = HumbleBundleClient(auth=auth)
print(client.auth_status())
```

The convenience `HumbleBundleClient.authenticated(email, password, *, totp=None, keep_alive=False)`
builds the manager for the password path in one call. Pass `keep_alive=True` to
have the session renewed in the background for the life of the client — the
client's `close()` stops that thread, and the context manager does it for you:

```python
with HumbleBundleClient.authenticated(email, password, keep_alive=True) as client:
    bundles = client.bundles()          # signed in, renewed as needed
# session gone; nothing was written to disk
```

Signing in is optional. Without `auth=`, the client reads the public pages, so
the same code works for anonymous callers:

```python
client = HumbleBundleClient()          # signed out: public pages only
client = HumbleBundleClient.authenticated(email, password)   # signed in
```

The client applies the session to its long-lived transport before every
account request. If a page rejects the session with HTTP 401, the client
invalidates it, re-authenticates, and retries once; if that attempt is also
refused it raises `SessionExpiredError`, which means the account was signed out
elsewhere (e.g. `humblebundle auth logout`).

### `SessionManager`

```python
SessionManager(
    authenticator: Authenticator,
    *,
    store: SessionStore | None = None,   # MemorySessionStore by default
    key: str = "default",               # use one per account when sharing a store
    refresh_skew: float = 60.0,          # renew this many seconds early
)
```

* `ensure_valid(*, force=False) -> AuthSession` — ensure a valid session, signing
  in when the cached/stored one is missing, expired, or `force=True`.
* `session() -> requests.Session` — a fresh transport carrying the session.
* `apply(session)` — copy the session's cookies onto an existing transport.
* `invalidate()` — forget the session locally so the next call signs in again.
* `logout() -> bool` — revoke the session server-side and forget it locally.
* `status() -> AuthStatus` — a secret-free summary.
* `close()` / context-manager — forget the local session and stop the keep-alive
  thread.

### `KratosAuthenticator`

```python
KratosAuthenticator(
    credentials: Credentials | None = None,
    *,
    email: str | None = None,
    password: str | None = None,
    totp: Callable[[], str] | None = None,
    timeout: float = 30.0,
    base_url: str = AUTH_BASE_URL,
    session: requests.Session | None = None,
)
```

Implements the headless `api` login: identifier, then password, then TOTP when
the account has a second factor. Raises `InvalidCredentialsError` (generic
message), `SecondFactorRequiredError` when no `totp` callable was supplied,
`AccountLockedError` on throttling, or `FetchError` if the deployment cannot
be reached.

### `CookieAuthenticator`

```python
CookieAuthenticator(
    cookie, *, cookie_name=None, timeout=30.0, base_url=AUTH_BASE_URL, session=None
)
CookieAuthenticator.from_header("ory_session_<project-slug>=...; csrf_token_x=y")
```

Validates the cookie with `/sessions/whoami` before trusting it, so a stale
export fails immediately with a clear `AuthenticationError`. This is the
zero-password path — setting it up requires the user to copy the cookie once;
see [the CLI](cli.md#auth) for how.

The **cookie name matters**: Ory Network names it `ory_session_<project-slug>`
and self-hosted Ory uses `ory_kratos_session`, and a valid token presented
under the wrong name is refused with `401`. A pasted `name=value` is therefore
used verbatim; a bare token is tried against `_ory.SESSION_COOKIE_NAMES` until
one is accepted, and `cookie_name=` pins a name when a deployment introduces a
new one.

`authenticate(method=AuthMethod.COOKIE, provider=None)` accepts overrides: pass
`method=AuthMethod.OIDC` and `provider="Google"` when the cookie came from a
third-party sign-in you performed in a browser, so the session records where it
came from.

```python
# library: password + TOTP, or a cookie the user supplied — both headless
from humblebundle import CookieAuthenticator, HumbleBundleClient, SessionManager

client = HumbleBundleClient(auth=SessionManager(CookieAuthenticator("ory_session_...=...")))
```

### Accounts without a password

An account created through a third-party button never gets a password step. A
password attempt raises `ProviderSignInRequiredError`, whose message says to
sign in through the website and hand the session cookie to
`CookieAuthenticator`. Note that, unlike `InvalidCredentialsError`, it does
reveal that the account exists — acceptable when the caller supplied and can
read the address; a service signing in on behalf of untrusted users should map
it to its own generic error.

### `Secret`

`Secret` wraps a sensitive string (password, cookie value, session token,
redeemable key). `repr`, `str`, and `format` all render `***`, so a secret can
never leak into a log line or an exception message by accident; read the real
value only with `secret.reveal()`. Equality is constant-time.

### `AuthSession` and `AuthStatus`

`AuthSession` is the value object an authenticator returns: `identity_id`,
`email`, `expires_at`, `issued_at`, `method` (`AuthMethod`), `assurance`,
`provider`, `cookies` (`tuple[Cookie, ...]`), and `token` (a `Secret`). It is
truthy when it carries cookies or a token, reports `is_expired(skew=...)`,
applies itself with `apply_to(requests.Session)` / `to_requests_session()`, and
serialises with `to_dict(include_secrets=False)` — secrets stay redacted unless
you ask.

`Cookie` holds `name`, `value` (a `Secret`), `domain`, `path`, `secure`, and
`expires`, and `to_dict()` redacts the value by default.

`AuthStatus` is the secret-free summary the client and CLI surface: `valid`,
`expired`, `method`, `email`, `identity_id`, `expires_at`, `assurance`,
`provider`. Use `AuthStatus.from_session(session)` to build one.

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
