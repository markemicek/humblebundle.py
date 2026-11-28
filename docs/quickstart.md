# Quick start

## Install

```bash
pip install humblebundle.py
```

Requires Python 3.10 or newer. The only runtime dependency is `requests`.

## Read the live bundles

```python
from humblebundle import HumbleBundleClient

client = HumbleBundleClient()

bundles = client.bundles("games")

print(f"{len(bundles)} live game bundles")
for key, bundle in bundles.items():
    ends = bundle.end_date.date() if bundle.end_date else "n/a"
    print(f"{bundle.title:<40} {bundle.price!s:>12}  ends {ends}")
```

Categories: `games`, `books`, `software`, `bundles`, `all`. Pass a list to merge
several feeds: `client.bundles(["games", "books"])`.

## Read what is inside a bundle

```python
items = client.items("survival-fittest")

for item in items.values():
    print(item.title)
    print("  msrp      ", item.msrp)
    print("  developers", ", ".join(item.developers))
    print("  platforms ", ", ".join(item.platforms))
```

If you already fetched the bundle page, pass the object instead of the slug —
the parsed tiers are reused and no second request is made:

```python
bundle = client.bundle("survival-fittest")
items = client.items(bundle)          # no extra request
```

## Read Humble Choice

```python
choice = client.choices()

print(f"Humble Choice {choice.month} {choice.year}: {len(choice)} games")
for game in choice.values():
    print(game.title, game.price, game.genres)
```

`HumbleChoice` is a `Mapping[str, ChoiceGame]`, so `choice["key"]`,
`choice.values()`, `dict(choice)` and `json.dumps(choice.to_dict())` all work.

## Browse the Humble Store

```python
store = client.store()

print(store.url, len(store.sections), len(store))
for section in store.sections:
    print(section.key, section.title, len(section.products))

featured = store.section("featured-deals")      # key, title or hyphenated title
for product in featured.products:
    print(product.title, product.price, f"-{product.discount_percent}%")

# A promotion or category page behaves the same way
sale = client.store("store/page/summer-sale")
```

## Search the store

```python
results = client.store_search("witcher", per_page=10)

print(results)                       # StoreSearch('witcher', page 1/3, 21 matches)
print(results.total, results.pages)   # 21 3
print(results.facets["genres"])       # {'rpg': 12, 'action': 9, ...}

for product in results.values():
    print(product.title, product.price, product.discount_percent)

more = results.next_page() if results.has_next else results

filtered = client.store_search(
    "rpg",
    sort="top-discounts",
    genres=["rpg"],
    platforms=["windows"],
    delivery_methods=["steam"],
)
```

Calling `store_search()` with no query browses the whole catalogue. `sort`
accepts a `StoreSort` member or a string (`"relevance"`, `"top-discounts"`,
`"alphabetical"`, `"newest"`).

## Read one store product

```python
product = client.store_product("cult-of-the-lamb")

print(product.title, product.price, product.base_price)
print(product.developers, product.publishers, product.genres)
print(product.description_text[:200])
print(product.media[:3])              # images and YouTube URLs
print(product.system_requirements_text)
```

Adult titles sit behind an age gate. The client answers it automatically with
`age_gate_birthdate` (default `"1990-01-01"`); pass
`store_product(..., birthdate="YYYY-MM-DD")` to answer for one call, or
`age_gate_birthdate=None` to opt out and handle `AgeVerificationError` yourself.

## Work with the data

```python
# Money is a value object, not a float
bundle = client.bundles("games").first
amount = bundle.price.amount
currency = bundle.price.currency

# Collections are read-only mappings with helpers
survival = client.bundles("games").search("survival")
titles = survival.titles

# JSON in one call
import json
payload = client.bundles("games").to_dict()
print(json.dumps(payload, indent=2))

# Raw page data, when you need a field the models do not expose
raw = client.bundles("games").first.raw
```

## Handle failures explicitly

```python
from humblebundle import (
    AgeVerificationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    PageDataError,
    StoreProductNotFoundError,
)

try:
    bundle = client.bundle("does-not-exist")
except BundleNotFoundError:
    print("no bundle data on that page")
except PageDataError:
    print("humblebundle.com changed its page structure")
except FetchError as exc:
    print("request failed:", exc.status_code, exc.url)
except HumbleBundleError:
    print("unexpected library error")
```

Store pages raise the same hierarchy, plus `StoreProductNotFoundError` and
`AgeVerificationError`:

```python
try:
    product = client.store_product("some-slug")
except StoreProductNotFoundError:
    print("no product data on that page")
except AgeVerificationError:
    print("this product is age gated and the gate was not answered")
```

## Tune the transport

```python
client = HumbleBundleClient(
    timeout=10,          # seconds per request
    retries=2,           # extra attempts on 429/5xx/connection errors
    user_agent=None,     # keep the default browser UA
)

with HumbleBundleClient() as client:   # closes the session when done
    print(client.choices().games.keys())
```

## Authentication

Public data needs no sign-in. Account pages do, and there are two ways in — pick
whichever suits the trust level of the process.

**Cookie (recommended).** Sign in to humblebundle.com in your browser, copy the
session cookie (DevTools → Application → Cookies), and hand it over. No password
ever enters your application. The cookie is named `ory_session_<project-slug>` —
look for that prefix in DevTools, and paste the whole `name=value` line when you can.

```python
from humblebundle import CookieAuthenticator, HumbleBundleClient, SessionManager

client = HumbleBundleClient(
    auth=SessionManager(CookieAuthenticator.from_header(cookie_value))
)
print(client.auth_status())
```

**Password.** Fine for a local script you own. The password is used for one
handshake and is not stored.

```python
from humblebundle import HumbleBundleClient

client = HumbleBundleClient.authenticated("me@example.com", "...")
print(client.auth_status())
```

If the account has 2FA, pass a callable that returns the current code. The same
callable answers a TOTP code, a backup code, or an e-mailed code:

```python
client = HumbleBundleClient.authenticated(
    "me@example.com", "...", totp=lambda: input("code: ").strip()
)
```

For library use — a bot, a service, anything running unattended — sign in with
`KratosAuthenticator` (password, plus `totp=` if the account has 2FA) or wrap a
cookie the end user supplied in `CookieAuthenticator`:

```python
from humblebundle import CookieAuthenticator, HumbleBundleClient, SessionManager

client = HumbleBundleClient(auth=SessionManager(CookieAuthenticator("ory_session_...=...")))
```

Accounts created through a third-party button have no password, so a password
sign-in for them raises `ProviderSignInRequiredError`; use the cookie route.

A session lives for the life of the process unless you ask for more. Pass
`keep_alive=True` to keep it signed in for as long as the process runs:

```python
auth = SessionManager(KratosAuthenticator(email="me@example.com", password="..."), keep_alive=True)
```

Either way, `auth_status()` returns a secret-free `AuthStatus`, and a session
that the site has revoked is renewed once before
`SessionExpiredError` is raised:

```python
from humblebundle import AuthenticationError

status = client.auth_status()
if not status.valid and not status.expired:
    print("no session configured")

try:
    client.auth_status()
except AuthenticationError as exc:      # one catch-all for the whole family
    print("sign-in problem:", exc)
```

For a long-running service that serves several accounts, give each one its own
manager and key, and a store that persists:

```python
from humblebundle import KratosAuthenticator, SessionManager

manager = SessionManager(
    KratosAuthenticator(email=account.email, password=account.password),
    key=account.email,
    store=my_redis_store,     # anything with load/save/delete
)
```

## Read your wallet, library and orders

Once the client has a session, the account is data like anything else:

```python
client = HumbleBundleClient(auth=auth)

wallet = client.wallet()
print(wallet.balance)                 # 12.34 USD

me = client.account()
print(me.email, me.country, me.created_at)

page = client.library(query="soundtrack", sort="a-to-z", per_page=100)
print(page.total, "items,", page.pages, "pages")
for item in page.values():
    print(item.key, item.title, item.platforms)
```

A bundle purchase puts two kinds of entry in the library: the bundle itself, and
each product it contains (naming the bundle in `subtitle`). `kind` picks one of
them, and leaving it out keeps both:

```python
bundles = client.library(kind="bundle")        # the bundles you bought
products = client.library(kind="purchased")    # the individual products
everything = client.library()                  # the default: both

print(len(bundles), len(products), len(client.library_bundles()))
```

An item is either a key, a set of files, both, or a link to somewhere else:

```python
item = client.library_item("Project Winter Soundtrack")

if item.has_keys:
    for key in item.redeemable_keys():
        print(key.key_type, key.reveal())      # key.reveal() is the only way out

if item.has_downloads:
    for group in item.downloads:
        print(group.platform, group.title, len(group.files), group.total_bytes)
```

`download_manifest()` turns those files into signed URLs and writes nothing:

```python
manifest = client.download_manifest(item, platform="audio")
print(manifest.expires_at, len(manifest.files))
for entry in manifest.files:
    print(entry.filename, entry.size, entry.url)
```

The URLs expire, so fetch them when you need them rather than caching the
manifest.

To have the library write them, one call is enough:

```python
report = client.download(item, "music", platform="audio")
print(report.saved, report.bytes_written)
for entry in report.failed:
    print("retry later:", entry.filename, entry.error)
```

Each file is written to `name.part`, verified against `entry.md5`/`entry.sha1`
when the site publishes one, and moved into place only when the transfer is
complete, so an interrupted download never leaves a truncated file. A file that
fails is recorded on the report instead of raising.

For a reusable policy, build the downloader once and keep it:

```python
from humblebundle import Downloader

downloader = Downloader(client, overwrite=False, progress=print)
report = downloader.save(manifest, "music", files=["Album.zip"])
```

Orders work the same way, page by page:

```python
history = client.orders(sort="total")
print(history.page, "of", history.pages, "-", history.total, "orders")

order = client.order("TEST000000000000")
print(order.created_at, order.total, order.status)
for line in order.items:
    print(line.quantity, line.title, line.total_price)
print(order.tax_total, order.donations)     # charity and gratuity splits
```

Every account call raises `AuthenticationError` when the client has no session,
so a signed-out client tells you to sign in rather than reporting a broken page.

## Async

```python
import asyncio
from humblebundle import AsyncHumbleBundleClient


async def main() -> None:
    async with AsyncHumbleBundleClient() as client:
        bundles = await client.bundles(["games", "books"])
        choice = await client.choices()
        print(len(bundles), len(choice))

        results = await client.store_search("witcher")
        product = await client.store_product("cult-of-the-lamb")
        print(len(results), product.title)

        # Every account method has an async twin.
        wallet = await client.wallet()
        page = await client.library(per_page=500)
        history = await client.orders()
        print(wallet.balance, len(page), len(history))


asyncio.run(main())
```

## Command line

Every command is a **noun** and a **verb**: `bundles list`, `store show`,
`library download`. Run the noun on its own to see the verbs it has.

```bash
humblebundle bundles list games --limit 5
humblebundle bundles items survival-fittest --fields key,title,msrp
humblebundle choices list --json
humblebundle store list --section featured-deals
humblebundle store search witcher --sort top-discounts
humblebundle schema > models.json
```

Account pages, without typing a secret into `argv`:

```bash
humblebundle auth login --email me@example.com --password-stdin
humblebundle auth login --email me@example.com --password-stdin --keep-alive
humblebundle auth login --cookie-stdin --export
humblebundle auth status --json
humblebundle auth logout
```

Account data (or run `humblebundle session` once and type these at its prompt):

```bash
humblebundle account
humblebundle wallet
humblebundle library list --query soundtrack --sort a-z
humblebundle library show "Project Winter Soundtrack"
humblebundle library show "Project Winter Soundtrack" --reveal
humblebundle library download "Project Winter Soundtrack" --to ./music --file flac
humblebundle orders list --sort total
humblebundle orders show TEST000000000000
```

Keys print as `***` until you pass `--reveal`, and `--json` never leaks them.
`library download` lists the signed URLs unless you give it `--to DIR`.

`humblebundle session` signs in once and keeps the CLI open, which is the
nicer way to browse a library of several hundred items:

```bash
humblebundle session --email me@example.com --password-stdin
# humbleprompt> library list --per-page 500
# humbleprompt> library download "Project Winter Soundtrack" --to ./music
# humbleprompt> orders show TEST000000000000
# humbleprompt> quit
```

Next: [API reference](api.md) · [CLI reference](cli.md) · [Architecture](architecture.md)
