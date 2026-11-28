# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **`library(kind="bundle")` and `library list --kind bundle` returned an empty
  library.** The kind filter was applied to the *purchases* listing only, so the
  bundle entries it was meant to keep were never fetched. The site keeps the two
  kinds in two different places: the Purchased tab is a paginated, searchable
  server action, while the Bundles tab is rendered into the library page payload
  and is neither paginated nor searchable. `library()` now reads the bundle list
  from the page, filters it locally by `kind`, and merges it into page 1 for the
  default `both`, so `library.total` still counts the whole library.

### Added

- **`LibraryKind`** (`BOTH`, `PURCHASED`, `BUNDLE`) with `coerce()`, accepting
  `None`, `"all"`, `"none"`, `"purchases"`, `"bundles"` and the other spellings.
  `None` means everything, so a filter nobody asked for is never applied.
- **`library(kind=...)`** selects the entry kind, and async
  `AsyncHumbleBundleClient.library(kind=...)` with it. Filtering to `"bundle"`
  returns every bundle at once, because there is only one page of them.
- **`HumbleBundleClient.library_bundles()`**, `humblebundle.library_bundles()`
  and the async equivalent: the bundle entries of the library on their own, read
  once and cached (`refresh=True` re-reads).
- **`Library.kind`** records which entries the page holds, and **`Library.bundles`**
  always holds the bundle entries that were listed alongside it.
- **`LibraryItem.is_group`** distinguishes an `entitlement-group` row (a bundle
  entry) from an ordinary product, and `is_bundle` now covers both that and
  `content_type == "bundle"`. `to_dict()` adds `is_group` next to `is_bundle`.

### Changed

- **`library_item()` also tries `home/library/<id>`.** Bundle detail pages live
  under that route rather than `home/library/content/<id>`, so a bundle id is now
  opened instead of failing.

## [2.1.1] — 2026-11-25

### Changed

- **The CLI grammar is `NOUN VERB [ARGS]`.** This is the POSIX/GNU shape
  `gh`, `kubectl` and `docker` use: `list` always lists, `show` always opens the
  record it was given, the record is always positional, and each verb owns its
  own options so argparse — not hand-written validation — rejects misuse before
  any request is made.

  ```
  bundles list [CATEGORY ...] | bundles show BUNDLE | bundles items BUNDLE [NAME]
  choices list                | choices show NAME
  store list [PATH]           | store search [QUERY] | store show PRODUCT
  library list [FILTERS]      | library show ITEM    | library download ITEM [--to DIR]
  orders list                 | orders show ORDER
  account | wallet | wishlist          (no verb: one action each)
  auth login | auth status | auth logout
  session | schema
  ```

  A flag that means "open one thing" is a verb, so a record is opened with
  `store show hades`, a bundle's contents with `bundles items SLUG`, and files
  are saved with `library download ITEM --to DIR`. A spelling that is not in
  `--help` does not exist.

- `library list --kind all|purchase|bundle` filters by entry kind, with
  `--kind all` (the default) keeping every entry.
- **`library download` uses the library downloader.** The CLI builds a
  `Downloader` and renders its `DownloadReport`, so the file-name safety checks,
  checksums and retries live in one place.

### Added

- **Downloading is part of the library now.** `download_manifest()` still does no
  I/O, but `HumbleBundleClient.download(item, DIR)` and
  `humblebundle.Downloader` write an item's files for you and return a
  `DownloadReport` instead of a pile of URLs. A `Downloader` holds the policy
  (overwrite, verification, attempts, chunk size, progress callback) for a batch,
  so an application can configure it once and reuse it. Each file is streamed
  into `name.part` and `os.replace`d into place only after the transfer finished
  and the published `sha1`/`md5` matched, so an interrupted download never leaves
  a truncated file behind under the real name.
- **`DownloadReport`, `DownloadedFile`, `DownloadProgress` and `DownloadStatus`.**
  A failure is recorded per file (`report.failed`) rather than raised, so one bad
  link does not lose the rest of the item; `report.ok` answers "did everything
  land?". `DownloadProgress` events are delivered through `progress=` because
  library code never prints. All four are in `humblebundle schema`.
- **`humblebundle.download.select_files()`** — the `--file`/`--torrent`
  selection rule, reusable outside the CLI.
- **`HttpClient.iter_bytes()`** and `_http.iter_session_bytes()` stream a response
  body in chunks with the same retry, backoff and `Retry-After` handling as the
  page transport.
- `DownloadError` and `ChecksumMismatchError`, both under `HumbleBundleError`.
- **`-o/--output table|json|jsonl|tsv`**, with `--json` kept as a shorthand for
  `-o json`. `jsonl` prints one object per line for line-oriented tools, and
  `tsv` prints a header row plus tab-separated rows for spreadsheets; both
  describe the records rather than the page envelope.
- **`-q/--quiet`** drops everything on stdout that is not data — the trailing
  count, the `tip:` hint and download progress — while still printing every row.
- **`--color {auto,always,never}`, `--no-color` and `NO_COLOR`**
  (https://no-color.org). Colour is on only for a terminal, the environment
  variable switches it off, and `--color always` overrides the variable because
  the more specific request wins.
- **Meaningful exit codes**, so a script can branch without parsing text: `2`
  usage (from argparse), `3` sign-in failure (`AuthenticationError`), `4` record
  not found (`...NotFoundError`, an ambiguous name, an HTTP 404) and `5` network
  failure (`FetchError`), with `1` left for anything unexpected. `EXIT_*`
  constants are public, and a `tip:` added to an error no longer changes its
  class (and therefore no longer changes the exit code).
- **`library list --from-bundle BUNDLE`** lists the entries that came from one
  bundle, keyed off each entry's `subtitle` after trying the site's own search.
  An unknown name exits `4` with the bundle names it does know.
- **`library list --kind all|purchase|bundle`** filters by entry kind using
  `LibraryItem.is_bundle`, and `--kind all` is the default because a filter
  nobody asked for is a bug.
- `LibraryItem.is_bundle` (and `is_bundle` in `to_dict()`): whether a library
  entry *is* a bundle rather than one of its products.
- `humblebundle library`, `humblebundle store` and friends print their own verbs
  when given no verb, so the grammar is discoverable one level at a time.
- A one-record view keeps every field on its own single line: long values
  (marketing descriptions arrive as HTML) are collapsed and shortened with `…`,
  and `--fields` is the way to read one in full. In `tsv` a money field prints
  as `19.99 USD` instead of a JSON object, so `--fields price` is a usable
  column.

### Fixed

- **`bundles list` works on Python 3.10 again.** A `choices`-constrained
  `nargs="*"` positional made argparse check the empty list it produces when no
  category is named and exit `2` with `invalid choice: []`; the categories are
  now validated by an action that skips the empty case and keeps the same
  message for a typo.
- **An interrupted download no longer leaves a truncated file called
  `Archive.zip`.** The bytes go to `Archive.zip.part` and are moved into place
  with `os.replace` once complete and checksummed, so the next run cannot mistake
  a half-written file for a finished one.
- **`library download --torrent` writes `Archive.zip.torrent`** instead of
  saving the torrent's bytes under the archive's name.
- **A failed file no longer aborts the whole item.** The remaining files are
  still downloaded, the failure is listed, and the command exits `5` for a
  network failure (or `1` for anything else) after printing what was saved.
- **`library download` now signs the ids the site expects.** A library detail
  page names the *product* in its payload, but `/home/library/content/<id>` (and
  `getSignedUrlsForEntitlements`) are keyed by the *library item id*, so
  `library download <id>` posted an id the site did not recognise and failed
  with `upstream_error`. Items keep the id their page was fetched with, and the
  action receives the owning `entitlements.downloads[].id`
  (`LibraryDownload.entitlement_id`) exactly like the site's own download button.
- `library show` no longer prints a different `key` from the one `library list`
  printed for the same item, and its `library_url` now resolves.

## [2.0.0] — 2026-11-24

### Added

- **`humblebundle session`** — sign in once, then run catalogue commands at a
  prompt against that one in-memory session until you quit (`status`, `help`,
  `quit`/ctrl-c). A failed command reports and returns to the prompt; a failed
  sign-in exits `1` and runs nothing. Nothing is written to disk.
  The prompt exposes the **whole** CLI, not a subset: every data command runs
  against the shared session, `status`/`login`/`renew`/`logout` drive the same
  manager (so an expired session can be renewed in place, and `logout` revokes
  and leaves), and `schema`/`version` work locally.
- **Sign-in options on every data command.** `--email`, `--password-stdin`,
  `--totp-stdin`, `--cookie-stdin` and `--keep-alive` are accepted before or
  after the command name, so `humblebundle bundles games` reads the public pages
  and `humblebundle bundles games --email me@example.com` signs in for that call.
- `HumbleBundleClient.authenticated(..., keep_alive=True)` holds the session open
  for the life of the client; `close()` (and the context manager) stops the
  background thread as well as releasing the transport.
- **Sessions can be kept alive for as long as the process runs.**
  `SessionManager(..., keep_alive=True)` starts a daemon thread that re-establishes
  the session just before it expires, so a long import or a bot never fails
  halfway through. `start()`, `stop()`, `close()` and `logout()` control it, and
  `logout()` always stops it first so a revoked session cannot be signed back in.
  The CLI exposes the same thing as `humblebundle auth login --keep-alive`.
- `humblebundle._auth._refresh.extend_session()` — best-effort session extension
  over `PATCH /self-service/session`, reading the CSRF token off the rendered
  sign-in page (Ory's `csrf_token_<hash>` cookie holds a different string, so
  echoing the cookie is rejected). When the deployment does not serve that
  route, the refusal is memoised and tried once per process.
- Authentication layer (`humblebundle._auth`), wrapping Humble Bundle's Ory
  (Kratos) deployment at `auth.humblebundle.com`:
  - `Authenticator` protocol — the seam between *how* to sign in and *when*.
    Two implementations ship: `KratosAuthenticator` (headless `api` flow:
    identifier, password, optional one-time code) and `CookieAuthenticator` (a
    session cookie exported from a signed-in browser — the zero-password path).
  - **Every password-based sign-in the site offers is covered**: password; TOTP;
    a `lookup_secret` backup code; an e-mailed/SMS `code` (all three through the
    same `totp=callable`); and any of them via a pasted cookie
    (`CookieAuthenticator`). WebAuthn security keys cannot be scripted and say so
    explicitly. Accounts created through a third-party button have no password
    and are pointed at the cookie path.
  - `SessionManager` — owns the session lifecycle. It reuses a cached or stored
    session until it is within `refresh_skew` of expiring, then signs in again;
    `invalidate()`, `logout()`, `apply()`, `session()` and `status()` round it
    out. Thread-safe.
  - `SessionStore` protocol and `MemorySessionStore`. Persistence is
    deliberately the caller's job, so a multi-user service can put sessions in
    Redis, Postgres or a KMS without the library guessing.
  - Value objects: `AuthSession`, `AuthStatus`, `Cookie`, `Credentials`,
    `AuthMethod`, and `Secret` — a string whose `repr`, `str` and `format` all
    render `***`, with constant-time equality. Every `to_dict()` redacts by
    default (`include_secrets=True` opts in).
  - `HumbleBundleClient(auth=...)`, `client.auth`, `client.auth_status()` and
    `HumbleBundleClient.authenticated(email, password, *, totp=None)`. A page
    that answers HTTP 401 invalidates the session, re-authenticates and retries
    once before raising `SessionExpiredError`.
  - New exceptions: `InvalidCredentialsError` (deliberately generic, so account
    existence cannot be probed), `ProviderSignInRequiredError` (the account has
    no password; use a cookie), `SecondFactorRequiredError`,
    `SessionExpiredError` and `AccountLockedError`, all under
    `AuthenticationError`.
  - `CookieAuthenticator` reads the session cookie regardless of its name. Ory
    Network names it `ory_session_<project-slug>`, not `ory_kratos_session`, and
    the name is load-bearing — a valid token under the wrong name is refused. A
    pasted `name=value` is used verbatim; a bare token is tried against
    `_ory.SESSION_COOKIE_NAMES` until one is accepted, with `cookie_name=` to
    pin a name and `whoami`'s `X-Session-Token` used to tell "expired" apart
    from "renamed".
  - `AuthMethod` gains `OIDC`; `AuthSession` and `AuthStatus` gain `provider`.
  - Constants `AUTH_BASE_URL`, `COOKIE_DOMAIN` and `ORY_SESSION_COOKIE`.
- CLI: `humblebundle auth login|status|logout`. Secrets are read from stdin
  (`--password-stdin`, `--totp-stdin`, `--cookie-stdin`) or an interactive
  prompt — never from `argv`. `login --export` prints the session cookie so you
  can persist it yourself.
- Docs: [docs/api.md](docs/api.md#authentication) has the full auth surface;
  [docs/quickstart.md](docs/quickstart.md#authentication) a walkthrough;
  [docs/auth-and-library-scope.md](docs/auth-and-library-scope.md) the design
  notes.
- **The client now reads the whole account** once it has a session:
  `wallet()`, `account()`, `library()`, `library_item()`, `download_manifest()`,
  `orders()` and `order()`, mirrored on `AsyncHumbleBundleClient` and as
  module-level helpers (`humblebundle.wallet()`, `...library_item()`, …).
- Models: `Wallet`, `Account`, `Library`, `LibraryItem`, `LibraryKey`,
  `LibraryDownload`, `DownloadFile`, `DownloadManifest`, `OrderHistory`,
  `Order`, `OrderItem`, plus the `LibrarySort` and `OrderSort` enums.
  `Library` and `OrderHistory` are mappings with page metadata
  (`page`/`pages`/`total`) and `next_page()` / `previous_page()`.
- **Every downloadable format the site offers is described, not fetched.**
  `DownloadManifest.files` carries the filename, human size, byte count, `md5`,
  `sha1`, architecture, upload time, the signed `url`, the `.torrent` URL and
  any stream URLs; `download_manifest()` performs no file I/O, so a caller can
  stream to disk, to object storage or resume a partial file itself (the CLI has
  `download --out DIR` for the common case). Windows/macOS/Linux archives,
  DRM-free audio and video, ebooks (PDF/EPUB/MOBI/CBZ), comics, game keys and
  third-party redemption links are all covered.
- **Library items expose keys and files separately.** `LibraryItem.product_keys`
  holds `LibraryKey` values (`key` is a `Secret`, `reveal()` unwraps it,
  `redemption_url` covers the "claim it on Steam/Uplay/Epic" case) and
  `.downloads` holds `LibraryDownload` groups with their files. `has_keys`,
  `has_downloads`, `.files`, `.platforms`, `.download(platform)` and
  `.redeemable_keys()` make "what can I do with this item" a one-liner.
- **Order history is paginated and sortable.** `orders(sort=None, *, page=1)`
  returns an `OrderHistory` with `page`, `pages`, `total` and
  `next_page()`/`previous_page()`; `order(order_number_or_id)` opens one order
  with its line items, charity/gratuity split and tax breakdown.
- CLI: `account`, `wallet`, `library`, `library-item`, `download`, `orders`,
  `order` and `wishlist`, all available signed in *and* at the `session`
  prompt. `library-item` masks keys as `***` (and `--json` never leaks them)
  unless `--reveal` is passed; `download` prints the signed URLs and only writes
  files when `--out DIR` is given (`--torrent`, `--overwrite`, `--platform`,
  `--group` to narrow it down).
- Docs: new `## Account commands` in [docs/cli.md](docs/cli.md), a
  `## Your account` section and model table rows in
  [README.md](README.md), model sections and method rows in
  [docs/api.md](docs/api.md), and the full field reference in
  [llms.txt](llms.txt) so agents can use the account surface without guessing.
- `HumbleBundleClient(actions=...)` overrides the site's Next.js server-action
  ids (library filter, signed URLs, wallet balance) per client; each has a
  built-in default and is discovered lazily like `store_search_action`.
- New exceptions: `LibraryItemNotFoundError` (lists the closest matches),
  `OrderNotFoundError` and `WishlistUnavailableError`.

### Changed

- **Listings name the handle you can use.** Tables now print the bundle `SLUG`
  next to its `KEY` when the two differ, and close with a `tip:` line giving the
  exact next command (`tip: bundle survival-fittest --items …`,
  `tip: store-product <slug> opens it`). `bundle` and `items` also accept the
  key that `bundles` prints, resolving it against the live feeds, so a name from
  a listing always works.
- **A bundle name that is wrong now explains itself** instead of quoting a bare
  `404`: it names the command that lists live bundles and the column to copy.
- **Nothing typed at the session prompt can end the session.** A failed request,
  an expired session, a wrong bundle name or a bug in one command is reported
  and the prompt survives; ctrl-c cancels the running command, and only ctrl-c
  at the prompt (or `quit`/`logout`) leaves. A failed re-authentication leaves
  the previous session intact instead of discarding it.
- **Password sign-in completes the site's second factor.** Account pages require
  a strong session and the password alone leaves one they refuse, so the flow
  continues into the one-time-code challenge and asks for a code only when the
  site requests one. Sign-in stays headless: no browser window and no automation
  dependency.
- `HumbleBundleClient.bundles()`, `bundle()`, `choices()`, `store()`,
  `store_product()` and `store_search()` now route page fetches through one
  authenticated helper, so configuring `auth=` is enough to make any of them
  read account pages.

### Fixed

- **Every password sign-in failed with "check the e-mail address and password"
  even when the password was correct.** Kratos answers HTTP `400` for a step
  that merely *advanced* the flow (it returns the password nodes after the
  identifier step, with no message), and the status code alone was treated as a
  rejection. A step is now only a failure when the site explains why, or when
  the reply leaves nothing to continue with.
- A required second-factor step-up is no longer reported as bad credentials, and
  a rejected one-time code now says the code was rejected instead of asking for
  one again.
- The session is validated with `X-Session-Token` as well as the cookie jar, so
  `auth login` reports the real e-mail address and identity instead of
  `unknown`.

### Removed

- Third-party (Google) sign-in is not supported. Ory binds the OIDC round-trip
  to cookies it sets only on its `browser` flow, so a provider sign-in cannot be
  driven from a script, and the package keeps `requests` as its only dependency.
  Sign in through the website and use `CookieAuthenticator` / `--cookie-stdin`,
  or use `KratosAuthenticator`. `AuthMethod.OIDC` and `AuthSession.provider`
  are metadata for a cookie that came from such a sign-in.
- Sign-in is `HumbleBundleClient.authenticated(...)`, `KratosAuthenticator` or
  `CookieAuthenticator`. Humble Bundle moved sign-in to Ory, whose endpoints the
  client speaks directly.

## [1.0.0] — 2026-11-19

### Added

- `HumbleBundleClient` — one object that owns the HTTP transport and returns
  typed models. Context manager support, configurable timeout, retries with
  exponential backoff, `Retry-After` handling and optional session reuse.
- `AsyncHumbleBundleClient` — the same API for `asyncio` code.
- Typed, frozen models: `Bundle`, `BundleItem`, `ChoiceGame`, `Tier`,
  `Money` and `HumbleChoice`. All are mapping-like, JSON-serialisable via
  `to_dict()` and keep the original payload in `.raw`.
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
- Store models: `Store`, `StoreSection`, `StoreProduct`, `StoreProductDetail`,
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
- `ProductCollection` — read-only mapping with `first`, `titles`, `search()`
  and `to_dict()`.
- `Category` enum for feed selection (`games`, `books`, `software`, `bundles`,
  `all`).
- Exception hierarchy: `HumbleBundleError`, `FetchError`, `RateLimitError`,
  `PageDataError`, `BundleNotFoundError`, `StoreProductNotFoundError`,
  `AgeVerificationError`, `AuthenticationError`. `FetchError` exposes
  `status_code` and `url`.
- `humblebundle.configure_logging()` / `silence()` helpers. The library now uses
  standard `logging` only (no printing, no root-logger configuration).
- `py.typed` marker (PEP 561) so type checkers see the annotations.
- `humblebundle schema` command and `humblebundle.describe_models()` — a
  machine-readable description of every model field, intended for AI agents.
- `llms.txt`, `AGENTS.md`, `CONTRIBUTING.md` and `docs/` guides.
- Hermetic `pytest` suite covering the RSC reader, models, client, HTTP
  transport, CLI, store and logging (no network access).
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
- `describe_models()` now also reports `store_sorts` and the store models.
- Store search is a multipart POST sent with `http.client` rather than
  `requests`: Cloudflare rejects the `urllib3` TLS fingerprint on that endpoint.
  GET requests are unchanged.
- Table output degrades gracefully when the console cannot encode a title
  (for example `～` on a legacy Windows code page) instead of raising
  `UnicodeEncodeError`.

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
