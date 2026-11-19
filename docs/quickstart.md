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


asyncio.run(main())
```

## Command line

```bash
humblebundle bundles games --limit 5
humblebundle items survival-fittest --fields key,title,msrp
humblebundle choices --json
humblebundle store --section featured-deals
humblebundle store-search witcher --sort top-discounts
humblebundle schema > models.json
```

Next: [API reference](api.md) · [CLI reference](cli.md) · [Architecture](architecture.md)
