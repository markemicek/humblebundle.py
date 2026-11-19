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

### `schema`

Print a JSON description of every model and field — intended for AI agents and
for code generation.

```bash
humblebundle schema
humblebundle schema --indent 0 > models.json
```

## Output shapes

Table output uses `KEY`, `TITLE`, and whichever of `PRICE`, `MSRP`, `END_DATE`,
`DEVELOPERS` have values, and ends with a product count.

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
