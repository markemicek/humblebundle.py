# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Humble Store support, following the same structure as the bundle API:
  - `client.store(path_or_url="store")` → `Store` for the landing page, a
    promotion page (`store/page/<slug>`) or a category feed.
  - `client.store_product(slug_or_url)` → `StoreProductDetail` for one product,
    including description, developers, publishers, genres, media, editions,
    distributions, critic reviews, links, ESRB/PEGI ratings, age ratings, system
    requirements and DLC relationships.
  - `client.store_search(query="", page=1, per_page=25, sort=None, genres=None,
    platforms=None, delivery_methods=None)` → `StoreSearch`, with paging
    (`has_next`, `next_page()`, …), sorting and refinement filters.
- Models: `Store`, `StoreSection`, `StoreProduct`, `StoreProductDetail`,
  `StorePromotion`, `StoreSearch`, `StoreDistribution`, `StoreEdition`,
  `StoreLink` and `CriticReview`. All are frozen, mapping-like, JSON-safe and
  keep the source payload in `.raw`.
- `StoreSort` (`RELEVANCE`, `TOP_DISCOUNTS`, `ALPHABETICAL`, `NEWEST`) with
  `coerce()` for strings and aliases.
- `Store.section(name)`, `Store.sections`, `Store.promotions`,
  `StoreProduct.discount_percent`, `StoreProduct.currency` and
  `StoreSearch.facets` for the filter counts the site returns.
- Store-aware module helpers: `humblebundle.store()`, `store_product()` and
  `store_search()`.
- Exceptions: `StoreProductNotFoundError` (a product page carried no product
  data) and `AgeVerificationError` (an age gate could not be answered).
- `HumbleBundleClient(age_gate_birthdate=...)` — adult products are unlocked by
  answering the store's age gate; `store_product(..., birthdate=...)` overrides
  it per call. Pass `None` to disable and get `AgeVerificationError` instead.
- `HumbleBundleClient(store_search_action=...)` — override the Next.js server
  action id used for search, which is otherwise discovered from the page's
  JavaScript and cached per client.
- `HttpClient.post_text(...)` for multipart form POSTs and
  `HttpClient.set_cookie(...)` for session cookies.
- CLI: `store`, `store-product` and `store-search` commands. Tables gained
  `BASE_PRICE` and `DISCOUNT_PERCENT` columns, shown only when they carry
  information, with blank cells for products that have no discount.
- Parser support for the store: `store_sections`, `store_landing`,
  `store_promotions`, `store_product_detail`, `store_price_block`,
  `search_block`, `is_age_gate`, `script_paths` and `search_action_from_script`.
- `_values` helpers `plain_text()`, `slugify()` and `carousel_urls()`.
- `tests/test_store.py` and extra HTTP/CLI coverage — the suite stays hermetic
  (no network access).

### Changed

- `describe_models()` now also reports `store_sorts` and the store models.
- Store search is a multipart POST sent with `http.client` rather than
  `requests`: Cloudflare rejects the `urllib3` TLS fingerprint on that endpoint.
  GET requests are unchanged.
- Table output degrades gracefully when the console cannot encode a title
  (for example `～` on a legacy Windows code page) instead of raising
  `UnicodeEncodeError`.

## [1.0.0] — 2026-11-19

### Added

- `HumbleBundleClient` — one object that owns the HTTP transport and returns
  typed models. Context manager support, configurable timeout, retries with
  exponential backoff, `Retry-After` handling and optional session reuse.
- `AsyncHumbleBundleClient` — the same API for `asyncio` code.
- Typed, frozen models: `Bundle`, `BundleItem`, `ChoiceGame`, `Tier`,
  `Money` and `HumbleChoice`. All are mapping-like, JSON-serialisable via
  `to_dict()` and keep the original payload in `.raw`.
- `ProductCollection` — read-only mapping with `first`, `titles`, `search()`
  and `to_dict()`.
- `Category` enum for feed selection (`games`, `books`, `software`, `bundles`,
  `all`).
- Exception hierarchy: `HumbleBundleError`, `FetchError`, `RateLimitError`,
  `PageDataError`, `BundleNotFoundError`, `AuthenticationError`. `FetchError`
  exposes `status_code` and `url`.
- `humblebundle.configure_logging()` / `silence()` helpers. The library now uses
  standard `logging` only (no printing, no root-logger configuration).
- `py.typed` marker (PEP 561) so type checkers see the annotations.
- `humblebundle schema` command and `humblebundle.describe_models()` — a
  machine-readable description of every model field, intended for AI agents.
- `llms.txt`, `AGENTS.md`, `CONTRIBUTING.md` and `docs/` guides.
- Hermetic `pytest` suite covering the RSC reader, models, client, HTTP
  transport, CLI and logging (no network access).
- `pyproject.toml` packaging metadata, ruff and mypy configuration, pre-commit
  hooks and a GitHub Actions CI workflow.

### Changed

- `product.price`, `product.msrp` and `product.retail_value` are `Money` value
  objects (`amount`, `currency`) instead of bare floats. Use
  `product.price.amount` for the number.
- `bundles()` returns `ProductCollection[Bundle]` and `choices()` returns
  `HumbleChoice` instead of plain dictionaries. Both remain `Mapping`s, so
  ``len()``, indexing, iteration, ``.values()`` and ``dict(...)`` keep working.
- Timestamps (`start_date`, `end_date`) are timezone-aware UTC `datetime`
  objects rather than raw strings.
- `Bundle.stepin()` is deprecated in favour of `Bundle.items()`.
- `choices(month, year)` no longer pretends to fetch historical months; the
  arguments label the result because Humble removed the per-month pages.
- The reverse-engineered `Logger` decorator (which swallowed exceptions) is
  gone; errors propagate and logging is opt-in.
- Minimum Python version is now 3.10.

### Removed

- `humblebundle._get`, `humblebundle.api` internals and the `logger.Logger`
  decorator class. Their replacements are `client`, `_parser` and
  `humblebundle.configure_logging`.
- The undocumented `_Login` class; use `HumbleBundleClient.login()`.

### Fixed

- Login attempts no longer silently return an unparsed `requests.Response`;
  failures raise `AuthenticationError` with the site's reason.
- Page-data changes now raise `PageDataError` with an actionable message
  instead of `KeyError`/`TypeError` deep inside parsing.

## [0.2.0] — 2026-11-18

### Changed

- Rewrote the page reader for Humble's Next.js (App Router) front end: page data
  now comes from the React Server Components flight payload instead of
  `application/json` script islands.

## [0.1.0]

- Initial release: bundle feed, bundle items and Humble Choice helpers.
