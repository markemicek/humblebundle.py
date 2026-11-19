# CLI reference

Installing the package creates `humblebundle`; `python -m humblebundle` behaves
identically. Every command writes results to stdout and errors to stderr.

```
usage: humblebundle [-h] [--version] [-v] [--timeout SECONDS] COMMAND ...
```

## Global options

| Option | Meaning |
| --- | --- |
| `--version` | print the library version and exit `0` |
| `-v`, `--verbose` | log to stderr; repeat for `DEBUG` |
| `--timeout SECONDS` | HTTP timeout (default `30`) |

## Output options (all data commands)

| Option | Meaning |
| --- | --- |
| `--json` | print JSON instead of a table |
| `--fields key,title,...` | only include these fields |
| `--limit N` | print at most `N` products |
| `--raw` | include the untouched source payload (JSON only) |

## Commands

### `bundles [CATEGORY ...]`

List live bundles. Categories: `games` (default), `books`, `software`,
`bundles`, `all`.

```bash
humblebundle bundles
humblebundle bundles games books --limit 10
humblebundle bundles books --json --fields key,title,price,end_date
```

### `bundle SLUG [--items]`

Show one bundle. With `--items`, list its contents instead.

```bash
humblebundle bundle survival-fittest
humblebundle bundle survival-fittest --items --fields key,title,msrp,developers
```

`SLUG` may be a slug (`survival-fittest`), a path (`books/some-bundle`) or a full
URL.

### `items SLUG`

List the items inside a bundle.

```bash
humblebundle items survival-fittest --json
```

### `choices [--month M] [--year Y]`

Show this month's Humble Choice. `--month`/`--year` label the result; Humble only
publishes the current month.

```bash
humblebundle choices
humblebundle choices --json --fields title,price,developers
```

### `store [PATH] [-s SECTION]`

List the products of a store page. `PATH` defaults to `store`; it may also be a
promotion or category path (`store/page/summer-sale`) or a full URL. `--section`
keeps a single section, by key or title; an unknown section fails with the list
of available keys.

```bash
humblebundle store
humblebundle store store/page/summer-sale --limit 10
humblebundle store --section featured-deals --fields key,title,price,discount_percent
```

### `store-product SLUG [--birthdate YYYY-MM-DD]`

Show one store product, including its description, developers, genres, media,
editions, distributions, reviews and system requirements.

```bash
humblebundle store-product cult-of-the-lamb
humblebundle store-product cyberpunk-2077 --json --fields title,price,developers,genres
humblebundle store-product monster-hunter-wilds --birthdate 1990-01-01
```

Age-gated products are unlocked automatically with the client's default
birthdate; `--birthdate` overrides it for this call.

### `store-search [QUERY] [options]`

Search the Humble Store. With no `QUERY` it browses everything.

| Option | Meaning |
| --- | --- |
| `--page N` | page number (default `1`) |
| `--per-page N` | results per page, `1`–`100` (default `25`) |
| `--sort ORDER` | `relevance` (default), `top-discounts`, `alphabetical`, `newest` |
| `--genre NAME` | restrict to a genre (repeatable) |
| `--platform NAME` | restrict to a platform (repeatable) |
| `--delivery NAME` | restrict to a delivery method (repeatable) |

```bash
humblebundle store-search witcher
humblebundle store-search witcher --sort top-discounts --genre rpg --per-page 50
humblebundle store-search --platform windows --json --fields title,price
```

### `schema`

Print a JSON description of every model and field — intended for AI agents and
for code generation.

```bash
humblebundle schema
humblebundle schema --indent 0 > models.json
```

## Output shapes

Table output uses `KEY`, `TITLE`, and whichever of `PRICE`, `MSRP`, `BASE_PRICE`,
`DISCOUNT_PERCENT`, `END_DATE`, `DEVELOPERS` have values, and ends with a product
count. `BASE_PRICE` only appears when at least one product is on sale and
`DISCOUNT_PERCENT` only when some discount is greater than zero; within those
columns a product that has no base price gets a blank cell rather than a
misleading `0`.

`--limit` applies after `--section`, so
`store --section featured-deals --limit 5` returns five products.

JSON output is keyed by product:

```json
{
  "survivalfittest_bundle": {
    "key": "survivalfittest_bundle",
    "title": "Survival Fittest",
    "price": { "amount": 12.5, "currency": "USD" },
    "end_date": "2026-12-01T18:00:00+00:00"
  }
}
```

`choices --json` returns the `HumbleChoice` object:

```json
{
  "month": "November",
  "year": 2026,
  "url": "https://www.humblebundle.com/membership",
  "games": { "game-id": { "title": "Game" } }
}
```

`store --json` returns the `Store` object and `store-search --json` the
`StoreSearch` object — page metadata plus the products, so scripts keep `url`,
`sections`, `pagination` and refinement information:

```json
{
  "url": "https://www.humblebundle.com/store",
  "sections": [
    { "key": "featured-deals", "title": "Featured Deals",
      "products": [ { "title": "Cult of the Lamb" } ] }
  ],
  "promotions": [],
  "products": { "cult-of-the-lamb": { "title": "Cult of the Lamb" } }
}
```

```json
{
  "query": "witcher",
  "page": 1,
  "pages": 3,
  "total": 21,
  "per_page": 25,
  "sort": "relevance",
  "products": { "the-witcher-3-wild-hunt": { "title": "The Witcher 3: Wild Hunt" } }
}
```

With `--fields`, both commands project the product records (including each
section's `products` list) and leave the metadata intact. `store-product` is a
single product and is keyed like the other product commands.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | success (also for `--help`, `--version`, and no command) |
| `1` | the library raised (`HumbleBundleError` or subclass); message on stderr |
| `2` | invalid usage (argparse) |

## Scripting tips

* `--json` output is stable and safe to pipe into `jq` or an LLM tool call.
* Use `--fields` to cut payload size (for example when feeding data to a model).
* Use `--limit` to keep request volume and output small.
* Prefer the Python API when you need many calls — the CLI creates a fresh client
  per invocation.
