# humblebundle.py

[![PyPI](https://img.shields.io/pypi/v/humblebundle.py.svg)](https://pypi.org/project/humblebundle.py/)
[![Python versions](https://img.shields.io/pypi/pyversions/humblebundle.py.svg)](https://pypi.org/project/humblebundle.py/)
[![Typed](https://img.shields.io/badge/typing-typed-blue.svg)](https://peps.python.org/pep-0561/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE.txt)

Unofficial, typed Python client for [humblebundle.com](https://www.humblebundle.com).

It answers these questions, and nothing else:

| Question | Call |
| --- | --- |
| Which bundles are live right now? | `client.bundles("games")` |
| What is inside one bundle? | `client.bundle("survival-fittest")` / `client.items(...)` |
| What is in this month's Humble Choice? | `client.choices()` |
| What is in the Humble Store? | `client.store()` / `client.store_search("witcher")` / `client.store_product("cult-of-the-lamb")` |
| How much store credit do I have? | `client.wallet()` |
| Who am I signed in as? | `client.account()` |
| What do I own? | `client.library()` / `client.library_item(id)` |
| Where do I download it from? | `client.download_manifest(id)` |
| What have I bought? | `client.orders()` / `client.order(number)` |
| What did the site actually send? | `product.raw` |

The last five need a signed-in session; everything else is public.

Everything is immutable, typed, JSON-serialisable and documented in-place — the
library is designed to be used by people and by AI agents (see
[`llms.txt`](llms.txt) and [`AGENTS.md`](AGENTS.md)).

```bash
pip install humblebundle.py
```

Requires Python 3.10+. The only runtime dependency is `requests`.

## Quick start

```python
from humblebundle import HumbleBundleClient

client = HumbleBundleClient()          # reuse it; it holds a pooled HTTP session

for bundle in client.bundles("games").values():
    ends = bundle.end_date.date() if bundle.end_date else "no end date"
    print(f"{bundle.title} — {bundle.price} — ends {ends}")

items = client.items("survival-fittest")
for item in items.values():
    print(item.title, item.msrp, ", ".join(item.developers))

choice = client.choices()
for game in choice.values():
    print(game.title, game.price)

store = client.store()
for section in store.sections:
    print(section.title, len(section.products))

for product in client.store_search("witcher", sort="top-discounts").values():
    print(product.title, product.price, f"-{product.discount_percent}%")

game = client.store_product("cult-of-the-lamb")
print(game.title, game.developers, game.genres, game.price)
```

Prefer a context manager when you want the session closed deterministically:

```python
with HumbleBundleClient(timeout=10) as client:
    print(client.bundles("books").titles)
```

Short scripts can skip the class entirely:

```python
import humblebundle

print(humblebundle.bundles("books").titles)
print(humblebundle.items("survival-fittest").first)
```

## What you get back

`bundles()` returns a `ProductCollection[Bundle]`; `items()` returns a
`ProductCollection[BundleItem]`; `choices()` returns a `HumbleChoice`, which *is*
a mapping of game key to `ChoiceGame`; `store()` returns a `Store` and
`store_search()` a `StoreSearch`, both mappings of product key to
`StoreProduct`, and `store_product()` returns a single `StoreProductDetail`.

The account calls follow the same pattern: `library()` returns a `Library` and
`orders()` an `OrderHistory`, both mappings of id to model with their own
pagination; `wallet()`, `account()`, `library_item()`, `download_manifest()` and
`order()` return one record each.

`ProductCollection` is a read-only mapping with extras:

```python
bundles = client.bundles(["games", "books"])

len(bundles)                       # count
bundles["some_bundle"]             # lookup by key
bundles.first                      # first product or None
bundles.titles                     # {key: title}
bundles.search("survival")         # case-insensitive filter, returns a new collection
bundles.to_dict()                  # JSON-ready nested dict
```

### Models

| Model | Returned by | Highlights |
| --- | --- | --- |
| `Bundle` | `bundles()`, `bundle()` | `title`, `price`, `retail_value`, `included_item_titles`, `platforms`, `end_date`, `tiers`, `items()` |
| `BundleItem` | `items()` | `title`, `description`, `msrp`, `developers`, `publishers`, `platforms`, `delivery_methods`, `media`, `tier_key` |
| `ChoiceGame` | `choices()` | `title`, `price`, `developers`, `genres`, `platforms`, `media`, `end_date` |
| `Store` | `store()` | `url`, `sections`, `promotions`, `products`, `section(name)` |
| `StoreSection` | `Store.sections` | `key`, `title`, `layout`, `card_count`, `products` |
| `StoreProduct` | `Store`, `StoreSearch` | `title`, `price`, `base_price`, `discount_percent`, `platforms`, `delivery_methods`, `on_sale` |
| `StoreProductDetail` | `store_product()` | everything in `StoreProduct` plus `description`, `developers`, `publishers`, `genres`, `media`, `editions`, `distributions`, `critic_reviews`, ratings, requirements |
| `StoreSearch` | `store_search()` | `query`, `page`, `pages`, `total`, `sort`, `refinements`, `facets`, `next_page()` |
| `StoreSort` | `store_search(sort=...)` | `RELEVANCE`, `TOP_DISCOUNTS`, `ALPHABETICAL`, `NEWEST` |
| `Wallet` | `wallet()` | `balance` (`Money`), `currency`, `total_minor` |
| `Account` | `account()` | `email`, `email_verified`, `created_at`, `country`, `steam_account_id`, `registration_method`, `wallet` |
| `Library` | `library()` | `query`, `page`, `pages`, `total`, `sort`, `entries`, `titles`, `next_page()`, `search()` |
| `LibraryItem` | `Library`, `library_item()` | `title`, `subtitle`, `content_type`, `product_keys`, `downloads`, `files`, `platforms`, `has_keys`, `has_downloads`, `redeemable_keys()` |
| `LibraryKey` | `LibraryItem.product_keys` | `title`, `key_type`, `redeemable`, `redeemed_at`, `unavailable_after`, `redemption_url`, `reveal()` — the key itself is a redacted `Secret` |
| `LibraryDownload` | `LibraryItem.downloads` | `key`, `title`, `subproduct`, `platform`, `delivery_methods`, `notes`, `files`, `total_bytes` |
| `DownloadFile` | `LibraryDownload.files` | `name`, `filename`, `size`, `size_bytes`, `md5`, `sha1`, `arch`, `uploaded_at`, `url`, `torrent_url`, `stream_urls` |
| `DownloadManifest` | `download_manifest()` | `item_id`, `title`, `expires_at`, `files`, `urls`, `file(name)` |
| `LibrarySort` | `library(sort=...)` | `MOST_RECENT`, `A_TO_Z`, `Z_TO_A` |
| `OrderHistory` | `orders()` | `page`, `pages`, `total`, `sort`, `orders`, `titles`, `next_page()` |
| `Order` | `OrderHistory`, `order()` | `order_number`, `order_id`, `status`, `payment_status`, `created_at`, `total`, `subtotal`, `tax_total`, `taxes`, `donations`, `items`, `email`, `country`, `url` |
| `OrderItem` | `Order.items` | `title`, `quantity`, `price`, `total_price`, `product_slug`, `product_id`, `category`, `store_url` |
| `OrderSort` | `orders(sort=...)` | `NEWEST`, `OLDEST`, `TOTAL`, `STATUS`, `NUMBER` |
| `Money` | `price` / `msrp` / `retail_value` | `amount` (float), `currency` (ISO-4217) |
| `Tier` | `Bundle.tiers` | `key`, `price`, `items` |

Every model:

* is **frozen** — safe to share, cache and compare;
* is **mapping-like** — `product["title"]`, `dict(product)`, `product.keys()`;
* is **JSON-ready** — `to_dict()` converts `Money` to `{"amount", "currency"}` and
  dates to ISO-8601 strings;
* keeps the source payload in `.raw` and exposes it in JSON with
  `to_dict(include_raw=True)`.

Dates are timezone-aware UTC `datetime` objects. `Bundle.is_expired` and
`Bundle.supports("windows")` are provided for convenience.

`humblebundle schema` prints a machine-readable description of every model and
field — handy for LLM tooling and for keeping docs honest.

## Command line

Installing the package adds a `humblebundle` command. The grammar is
`humblebundle NOUN VERB [ARGS]` — the same shape as `gh`, `kubectl` and
`docker` — so `list` always lists, `show` always opens the record you named, and
the record is always positional:

```bash
humblebundle bundles list games
humblebundle bundles list books software --limit 5
humblebundle bundles items survival-fittest --fields key,title,msrp
humblebundle bundles show survival-fittest -o json
humblebundle choices list -o json
humblebundle store list
humblebundle store list --section featured-deals --limit 10
humblebundle store show cult-of-the-lamb -o json
humblebundle store search witcher --sort top-discounts --genre rpg
humblebundle schema                # JSON model description for AI agents
humblebundle --version
```

With a session (see [Account access](#account-access-optional)), the same nouns
read your own account:

```bash
humblebundle auth login                       # or: auth login --cookie-stdin
humblebundle account                          # who you are signed in as
humblebundle wallet                           # store credit
humblebundle library list --sort aToZ --query soundtrack
humblebundle library list --kind purchase     # individual purchases only
humblebundle library list --kind bundle       # bundle entries only
humblebundle library list --from-bundle "Humble LEGO Built To Bundle"
humblebundle library show 01234567-0000-4000-8000-000000000000 --reveal
humblebundle library download 01234567-0000-4000-8000-000000000000 --to ./music
humblebundle orders list --sort total
humblebundle orders show TEST000000000000
humblebundle wishlist                         # reports the site-wide outage
```

Output is a human-readable table by default. `-o json` gives a stable payload,
`-o jsonl` one object per line, and `-o tsv` a header row plus columns;
`--fields` projects, `--limit` trims, `--raw` keeps the untouched source data and
`-q` drops counts and hints. Colour follows the terminal and honours `NO_COLOR`.

Errors go to stderr as one line, and the exit code says what kind of failure it
was: `2` usage, `3` sign-in, `4` not found, `5` network, `1` anything else. The
same command works without installation via `python -m humblebundle`.


## Error handling

```python
from humblebundle import (
    AgeVerificationError,
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    PageDataError,
    RateLimitError,
    StoreProductNotFoundError,
)

try:
    bundle = client.bundle("survival-fittest")
except RateLimitError as exc:
    print("slow down:", exc.status_code, exc.url)
except BundleNotFoundError:
    print("that bundle page had no bundle data")
except PageDataError:
    print("humblebundle.com changed its page structure")
except FetchError as exc:
    print("network or HTTP failure:", exc.status_code, exc.url)
except HumbleBundleError:
    print("anything else from this library")
```

Store-specific failures are `StoreProductNotFoundError` (the product page had no
product data) and `AgeVerificationError` (an age-gated product could not be
unlocked). `FetchError.status_code` / `.url` carry the offending response
details.

## Configuration

```python
HumbleBundleClient(
    timeout=30.0,        # per-request timeout, seconds
    retries=3,           # extra attempts for 429/5xx and connection errors
    user_agent=None,     # override the browser User-Agent
    session=None,        # reuse your own requests.Session
    source=None,         # replace the transport (any object with get_text(path))
    base_url=...,        # point at a mirror
    age_gate_birthdate="1990-01-01",   # answer the store's age gate automatically
    store_search_action=None,          # override the discovered search action id
)
```

Age-gated store products (adult titles) show a birthday form instead of the
product. The client answers it with a plain cookie and re-fetches the page; pass
`age_gate_birthdate=None` to opt out and get `AgeVerificationError` instead, or
`store_product(..., birthdate="YYYY-MM-DD")` to answer for one product only.

Transient failures (HTTP 429/500/502/503/504, connection errors, timeouts) are
retried with exponential backoff and honour `Retry-After`. Permanent failures
raise `FetchError`/`RateLimitError` immediately.

### Async

For `asyncio` code, `AsyncHumbleBundleClient` runs the synchronous transport in a
worker thread, so the event loop is never blocked:

```python
import asyncio
from humblebundle import AsyncHumbleBundleClient

async def main():
    async with AsyncHumbleBundleClient(timeout=15) as client:
        bundles, choice = await asyncio.gather(
            client.bundles("games"),
            client.choices(),
        )
        print(len(bundles), len(choice))

asyncio.run(main())
```

### Logging

The library never configures logging and never prints. Enable diagnostics when
you want them:

```python
import humblebundle

humblebundle.configure_logging("DEBUG")   # stderr handler on the "humblebundle" logger
humblebundle.silence()                    # back to silent
```

## Account access (optional)

Public data needs no login. Account pages do, and Humble Bundle now signs in
through an Ory (Kratos) deployment at `auth.humblebundle.com`. The library wraps
that in three pieces: an **authenticator** (how to sign in), a **store** (where
the session lives) and a **`SessionManager`** (when to renew).

```python
from humblebundle import CookieAuthenticator, HumbleBundleClient, SessionManager

# Zero-password: copy the ory_session_... cookie out of a signed-in browser.
client = HumbleBundleClient(
    auth=SessionManager(CookieAuthenticator.from_header(cookie_value))
)

# Or a password for a local script (used for one handshake, never stored).
client = HumbleBundleClient.authenticated("me@example.com", "...", totp=None)

print(client.auth_status())          # secret-free AuthStatus
```

Every password-based sign-in the site offers is covered:

| Sign-in method | How |
| --- | --- |
| E-mail + password | `HumbleBundleClient.authenticated(...)` |
| + TOTP, backup code, or e-mailed code | `totp=callable` |
| + security key (WebAuthn) | not scriptable — use a cookie |
| Anything, via a pasted cookie | `CookieAuthenticator` |

Accounts created through a third-party button have no password; sign in through
the website and hand the session cookie to `CookieAuthenticator` (or
`humblebundle auth login --cookie-stdin`). Third-party sign-in itself is
**not** implemented: it needs a human at a real browser, so the package stays on
`requests` alone.

Add `--keep-alive` to a login and the session is re-established in the background
just before it expires, for as long as the command runs. Library code gets the
same guarantee with `SessionManager(..., keep_alive=True)`. The session lives in
memory for the life of the process — nothing is written to disk, and two separate
invocations do not share one (see `session` below to share one).

Secrets are wrapped in `Secret`, whose `repr`, `str` and `format` all render
`***`, and every `to_dict()` redacts by default. From the shell:

```bash
humblebundle auth login --email me@example.com --password-stdin
humblebundle auth login --email me@example.com --password-stdin --keep-alive
humblebundle auth status --cookie-stdin -o json
humblebundle auth logout
```

Every data command accepts the same sign-in options, so one command can be run
signed out or signed in without changing anything else:

```bash
humblebundle bundles list games                          # signed out
humblebundle bundles list games --email me@example.com   # signed in for this call
```

To keep a session open across several commands, use `session` — sign in once and
type commands at a prompt until you quit. Every command works there, plus
`status`, `login` (re-authenticate when the session expired), `logout`, `schema`
and `version`. The session is held in memory and nothing is written to disk:

```console
$ humblebundle session --email me@example.com --password-stdin
humblebundle> bundles list games --limit 3
humblebundle> choices list -o json
humblebundle> quit
```

Nothing a command does costs you the session: a failed request, an expired
session, a bad bundle name or even a bug in one command is reported and the
prompt stays. ctrl-c cancels the running command, and only ctrl-c *at the prompt*
(or `quit`, or `logout`) leaves. A mistyped one-time code during `login` leaves
the existing session exactly as it was.

Listings hand you the handle the next command wants — `bundles list games`
prints both the `KEY` and the `SLUG`, and closes with the exact follow-up
command — and either name is accepted positionally:

```console
$ humblebundle bundles list games --limit 2
KEY                                   TITLE                       SLUG               PRICE      END_DATE
------------------------------------  --------------------------  -----------------  ---------  ----------
survivalfittest_bundle                …Survival of the Fittest     survival-fittest   15.00 USD  2026-12-08

2 products
tip: bundles items survival-fittest shows what is inside it
```

There is no third-party OAuth client: every `client_id` the deployment
advertises answers `invalid_client`, so a device-code or PKCE flow is not
available. See [docs/api.md](docs/api.md#authentication) for the full surface.

## Your account

Five account features sit on top of the session, and each one is a single call
that returns typed models:

```python
from humblebundle import HumbleBundleClient, LibrarySort, OrderSort

client = HumbleBundleClient.authenticated("me@example.com", "...")

# Wallet and profile
client.wallet()          # Wallet(balance=Money(12.34, "USD"))
client.account()         # Account(email="me@example.com", country="US", ...)

# Library: sorted, searched, paged
library = client.library(sort=LibrarySort.A_TO_Z, per_page=100)
library.total            # 128
library.titles           # {id: title}
library.next_page()      # the next Library, if any

item = client.library_item("Project Winter Soundtrack")
item.content_type        # "download_drm_free"
item.platforms           # ("audio",)
item.files               # the two ZIPs, with sizes, sizes in bytes, MD5s

# Downloads: signed URLs only, no I/O
manifest = client.download_manifest(item)
manifest.expires_at      # when the URLs stop working
manifest.urls            # {"projectwinter_soundtrack-mp3.zip": "https://cdn.humble.com/..."}

# Orders: sorted, paged, and openable one by one
history = client.orders(sort=OrderSort.TOTAL)
history.total            # 1
order = client.order("TEST000000000000")
order.total              # 19.45 USD
order.items              # the bundle that was bought
order.donations          # charity and gratuity splits
```

An item can carry **keys**, **files**, or **links**, and the model tells you
which without guessing:

| Property | Meaning |
| --- | --- |
| `item.has_keys` | it came with a product key (`item.product_keys`) |
| `item.has_downloads` | it has files (`item.files`) |
| `item.downloads` | one entry per platform/format group, each with `notes` and `desktop_app_only` |
| `item.product_keys[i].redemption_url` | the publisher's redemption link, when the key is redeemed there |

### Downloading is left to you

`download_manifest()` returns the signed URLs and **fetches nothing**. That is
deliberate: writing to a path, resuming, checksumming and picking a torrent over
an archive are all policy decisions. The CLI shows one way to do it:

```python
import requests
from humblebundle import HumbleBundleClient

manifest = HumbleBundleClient(auth=auth).download_manifest("01234567-...")
session = requests.Session()
for entry in manifest.files:
    with session.get(entry.url, stream=True) as response, open(entry.filename, "wb") as handle:
        for chunk in response.iter_content(1 << 16):
            handle.write(chunk)
```

`humblebundle library download <item> --to DIR` does exactly that for you,
streams to a temporary name, skips files that already exist unless `--overwrite`
is given, and refuses a file name that would escape `DIR`.

### Keys are secrets

Key material is wrapped in `Secret`, so it never reaches `repr()`, a log line or
JSON. Ask for it explicitly:

```python
key = item.product_keys[0]
key                  # LibraryKey('Example Game')
key.reveal()         # "XXXXX-XXXXX-XXXXX"
```

`library show <item> --reveal` does the same in the CLI, and `-o json` never
includes key material even with `--reveal`.

### The wishlist is gone (for now)

`client.wishlist()` raises `WishlistUnavailableError`, and so does
`humblebundle wishlist`. humblebundle.com replaced `/store/wishlist` with a
"Wishlist Will Be Back ASAP" placeholder and publishes no wishlist data, so
there is nothing to read. The method exists — and is tested — so scripts can
depend on the call and get a clear answer today and data if the site ever
restores it.

## How it works

humblebundle.com is a Next.js (App Router) application. Page data is streamed
inside the React Server Components ("flight") payload as a series of
`self.__next_f.push([1, "..."])` calls rather than in
`<script type="application/json">` islands.

```mermaid
flowchart LR
    A[HttpClient] -->|HTML| B[_rsc.extract_flight]
    B -->|flight stream| C[_rsc.parse_flight]
    C -->|rows| D[_rsc.resolve]
    D -->|plain dicts| E[_parser]
    E -->|feed / tiers / products| F[models]
    F --> G[ProductCollection / HumbleChoice / Store]
```

Store search is the one exception: the site answers it through a Next.js
*server action* (a multipart POST to `/search` that carries a build-specific
action id). The id is read from the JavaScript chunks on first use and cached,
and the POST is sent with `http.client` because Cloudflare blocks the
`requests`/`urllib3` TLS fingerprint on that endpoint.

* `_rsc` — extracts, splits and resolves the flight payload (no Humble-specific
  knowledge);
* `_parser` — locates the blocks we need (`feedItems`, `tiers.bundleItems`,
  `subscriptionProducts`);
* `models` — typed, frozen value objects;
* `client` / `get` — the public API.

## Migrating from 0.2

`humblebundle.get.bundles(...)`, `get.bundle(...)` and `get.choices(...)` still
work, and top-level `humblebundle.bundles/bundle/choices` are unchanged. The
changes worth knowing:

| 0.2 | 1.0 |
| --- | --- |
| `_Product` objects with dynamic attributes | `Bundle` / `BundleItem` / `ChoiceGame` (declared fields, same attribute names) |
| `product.price` was a `float` | `product.price` is `Money`; use `product.price.amount` |
| `bundle.stepin()` | `bundle.items()` (`stepin()` still works, emits `DeprecationWarning`) |
| `bundles()` returned `dict` | returns `ProductCollection` (a read-only `Mapping`; `dict(bundles)` works) |
| `choices()` returned `dict` | returns `HumbleChoice` (a `Mapping`) |
| title-cased aliases (`Title`, `highlights`) | kept as properties where they existed |

See [CHANGELOG.md](CHANGELOG.md) for the full list.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
python -m ruff check .
python -m mypy
```

The test suite is hermetic: it builds synthetic Next.js payloads and never
touches the network. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Notes and fair use

- Anonymous use reads only public page data.
- Account access reads only your own account, and only with a session you
  supply. Nothing is purchased, redeemed or modified. Use it at your own risk:
  it drives the same endpoints the website does, so a site change can break it.
- humblebundle.com's `robots.txt` disallows automated retrieval under `/auth/`,
  `/api/`, `/home` and `/user`. Authenticated use of this library therefore goes
  against that policy — decide for yourself whether that is acceptable, keep
  request volume low, reuse one client, and cache results.
- Only the current Humble Choice month is available — Humble removed the
  per-month pages, so `choices(month=..., year=...)` records a label but cannot
  fetch history.
- This project is not affiliated with Humble Bundle.

## License

MIT — see [LICENSE.txt](LICENSE.txt).
