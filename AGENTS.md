# AGENTS.md

Instructions for AI coding agents maintaining **this repository**. For the user
facing API, read [`llms.txt`](llms.txt) (compact, machine oriented) and
[`README.md`](README.md) (human oriented). This file covers the internals: how
the package is put together, how to use it while working on it, and how to keep
the structure intact when you change something.

## 1. What this project is

`humblebundle.py` is an unofficial, typed Python client for humblebundle.com.
It reads public page data without signing in, and an account's own pages
(wallet, account, library, keys, downloads, orders) when handed a session. It
never buys, redeems or claims anything.

* Runtime dependency: `requests` only. Python floor: 3.10.
* All results are frozen dataclasses that behave like read-only mappings.
* Tests never touch the network.

## 2. Using the library (for maintainers)

```python
from humblebundle import HumbleBundleClient

client = HumbleBundleClient()                  # reuse one client per process
bundles = client.bundles("games")              # ProductCollection[Bundle]
bundle = client.bundle("survival-fittest")     # Bundle with tiers
items = client.items(bundle)                   # no second request
choice = client.choices()
store = client.store()
detail = client.store_product("cult-of-the-lamb")
results = client.store_search("witcher", sort="top-discounts")
```

Account calls need a session:

```python
from humblebundle import HumbleBundleClient, SessionManager, CookieAuthenticator

client = HumbleBundleClient(
    auth=SessionManager(CookieAuthenticator.from_header("ory_session_...=..."))
)
client.wallet(); client.library(); client.library_item(item_id)
client.download_manifest(item_id)      # signed URLs, no I/O
client.download(item_id, "./library")  # writes files, returns DownloadReport
```

Rules that matter when calling it from your own code:

* Models are not dicts. Call `to_dict()` before JSON encoding.
* `price` is a `Money`, not a float. Use `.amount` and `.currency`.
* Reuse one client; creating one per call discards the connection pool.
* Public calls work signed out. Account calls raise `AuthenticationError` when
  there is no session, which means "sign in first", not "the site changed".

## 3. Repository layout

| Path | Responsibility |
| --- | --- |
| `humblebundle/__init__.py` | public exports, `__version__`, `NullHandler` |
| `humblebundle/client.py` | `HumbleBundleClient`, `AsyncHumbleBundleClient` |
| `humblebundle/models.py` | frozen models, `describe_models()`, `_jsonable()` |
| `humblebundle/get.py` | module-level helpers on a per-thread default client |
| `humblebundle/cli.py` | argparse CLI (`python -m humblebundle`) |
| `humblebundle/download.py` | the only code that writes bytes |
| `humblebundle/logger.py` | `configure_logging()`, `silence()`, `get_logger()` |
| `humblebundle/exceptions.py` | the error hierarchy |
| `humblebundle/_http.py` | transport: GET, server-action POST, retries, cookies |
| `humblebundle/_parser.py` | locates blocks inside resolved page data |
| `humblebundle/_rsc.py` | Next.js flight payload reader |
| `humblebundle/_values.py` | URL/date/list/HTML normalisation |
| `humblebundle/_auth/` | authentication (see §5) |
| `tests/` | hermetic pytest suite |
| `docs/` | reference documentation |

Each module has exactly one job. Keep it that way:

* `_rsc.py` converts the flight stream into plain Python values. No Humble
  knowledge, no model imports.
* `_parser.py` finds blocks (`feedItems`, `tiers.bundleItems`,
  `subscriptionProducts`, `storeLayout`, `products`, `entitlements`,
  `downloads`, order `cart`/`lineItems`) inside resolved rows.
* `models.py` builds typed values with `from_*` constructors. No I/O.
* `client.py` orchestrates transport + parser + models. No inline parsing.
* `_http.py` owns headers, timeouts, retries, cookies and transport errors.

When a payload changes, prefer fixing `_parser.py`. Only touch `_rsc.py` when
the flight framing itself changes.

## 4. Conventions

**Models**

* Frozen dataclasses with `slots=True`, `kw_only=True`, fields declared at class
  level with a type and `metadata={"doc": "..."}`.
* `describe_models()` (and therefore `humblebundle schema`) publishes that
  metadata, so every public field needs a doc string.
* Prefix a field with `_` to keep it out of the public surface.
* `to_dict()` must stay JSON serialisable. Route new values through
  `_jsonable()`; never leak `datetime` or `Money` objects.

**Docstrings**

* Google style, with `Args`, `Returns` and `Raises` where they apply.
* Give every newcomer-facing callable a short runnable example.
* Network examples are marked `# doctest: +SKIP`.

**Errors**

* Raise from `exceptions.py` only.
* `FetchError` carries `url` and `status_code`.
* Never swallow an exception. A page that cannot be parsed raises
  `PageDataError`, not `None`.
* Add a new error class deliberately and map it to a CLI exit code (§6). Do not
  collapse a specific error into a generic one; scripts branch on the class.

**Logging**

* Use `logger.get_logger()`. Never `print()` in library code.
* Handlers are configured only in `logger.configure_logging()`.

**Secrets**

* Passwords, cookie values, session tokens and redeemable keys go in `Secret`.
* `repr`, `str` and `format` render `***`; `reveal()` is the only way out.
* `to_dict()` redacts unless `include_secrets=True`.
* Never log a revealed secret, never put one in an exception message, and never
  accept one as a CLI argument. The CLI reads secrets from stdin or a prompt.

**Style**

* PEP 604 annotations (`str | None`) with `from __future__ import annotations`.
* Line length 100; `ruff` and `ruff format` are authoritative.
* Public API is exported from `__init__.py`. Adding a name there makes it
  permanent — choose deliberately.

## 5. Site-specific behaviour

These are properties of humblebundle.com, not preferences. Verify against the
live site before changing any of them.

**Store search is a POST.** It goes through `HttpClient.post_text()` (multipart,
implemented with `http.client` because Cloudflare rejects `requests`/`urllib3`
on that endpoint) and needs the Next.js server-action id returned by
`_parser.search_action_from_script()`. The id rotates with each deployment, so
it is discovered on first use, cached per client, and overridable with
`store_search_action=`.

**Age gates are answered with a cookie.** Set
`age_gate_verified_birthdate`, then re-fetch the page. Cover both the unlocked
page and the `AgeVerificationError` path in tests.

**The library listing filters through a server action.** Paging, searching and
sorting are a POST to the action the page publishes. Discover the id from the
page's JavaScript chunks, cache it per client, and allow an override through
`actions=`. Do not hard-code an id at a call site.

**The library is two lists, in two different places.** *Purchased* is the
paginated, searchable server action above. *Bundles* is not a filter of it: the
bundles the account bought are props of the `UserLibrary` server component in
the `home/library` page payload (`bundleItems`), found by
`_parser.library_page_block()`. That tab is neither paginated nor searchable, so
bundle titles are matched locally. `library(kind=...)` decides which of the two
is fetched (`LibraryKind`), and `both` — the default — merges the bundle entries
into page 1 and counts them in `total`. Never gate bundle entries on the listing
action: that is what made `--kind bundle` return nothing. Bundle detail pages
live at `home/library/<id>`; `home/library/content/<id>` answers 200 there but
carries no `userLibraryItem`.

**Download ids are three different values.** A listing row's `id` is the
library item id (also the `/home/library/content/<id>` route id). The detail
page's `userLibraryItem.id` is the product id and does not resolve as a route.
`getSignedUrlsForEntitlements` takes the owning `entitlements.downloads[].id`
(`LibraryDownload.entitlement_id`). Keep `LibraryItem.from_payload(payload,
key=<requested id>)` so the requested id wins.

**Download groups are two levels deep.** An entitlement publishes a subproduct
whose `downloads[]` hold the real groups, and each group's `downloadStruct[]`
holds the files. The listing publishes the same subproduct with
`downloads: $undefined`. Flattening lives in
`LibraryDownload.groups_from_entitlement()` / `signed_urls()`. Do not re-walk
the payload elsewhere and do not collapse it to one level.

**Item pages sign their own URLs.** The detail payload carries
`subproduct.signedUrls.signedUrls{<machine>{<groupKey>{<file>: url}}}`, so
`library_item()` returns fetchable `DownloadFile.url` values.
`download_manifest()` uses the published links as its fallback.

**Orders are keyed by UUID.** `/home/purchases/<orderNumber>` renders an empty
page while `/home/purchases/<uuid>` carries the full view. `order()` prefers the
listing rows, which already include `lineItems`, and loads the UUID page only
when items are missing. Listing line prices are net:
`item.total_price + donations + tax_total == total`.

**Keys are `Secret`s.** `LibraryKey.key` is wrapped, `reveal()` unwraps it,
`to_dict()` redacts, and the CLI masks it unless `--reveal` is passed.

**Account reads are read-only.** The library, wallet, order and download code
may `GET` pages and `POST` the site's own read actions
(`filterUserLibrary`, `getSignedUrlsForEntitlements`,
`walletNavBalanceAction`). It must never add to a cart, check out, claim or
redeem a key, or accept a purchase.

**The wishlist is off site-wide.** Every entry point 4xxes, so
`client.wishlist()` raises `WishlistUnavailableError` and is not retried or
worked around. Remove the raise only after verifying the feature is back.

**Bundle `key` and `slug` differ.** `survivalfittest_bundle` is the feed key;
`survival-fittest` is the slug that resolves a page. Listings print the `SLUG`
column when it differs from the key, and `bundle()` / `items()` resolve a key or
title against the feeds before failing. A listing must always name its product
in a form the next command accepts.

## 6. CLI contract

The grammar is `NOUN VERB [ARGS]`, the shape `gh` and `kubectl` use.

```
bundles list [CATEGORY ...] | bundles show BUNDLE | bundles items BUNDLE [NAME]
choices list                | choices show NAME
store list [PATH]           | store search [QUERY] | store show PRODUCT
library list [FILTERS]      | library show ITEM    | library download ITEM [--to DIR]
orders list                 | orders show ORDER
account | wallet | wishlist                     (single action, no verb)
auth login | auth status | auth logout
session | schema
```

* `list` always lists; `show` opens the record you name; the record is always
  positional.
* Each verb has its own sub-parser, so argparse rejects a flag given to a verb
  that does not own it. Do not reintroduce post-parse validation.
* A new capability is a new **verb** on a noun (or a new noun), not a flag that
  changes what a verb means.
* Dispatch goes through `_HANDLERS[(noun, verb)]`. `_VERB_NOUNS` tells `main()`
  that a bare noun prints its verbs. Adding a handler makes the command
  available in `session` automatically.
* Exit codes: `0` ok, `1` other error, `2` usage (argparse), `3` sign-in,
  `4` not found, `5` network, mapped by `_exit_code()`. A wrapper must preserve
  the exception class so the exit code does not change.
* Output is `-o table|json|jsonl|tsv`. `json` keeps the page envelope;
  `jsonl` and `tsv` describe records, one per line. `--raw` implies
  `-o json`; `-q` drops counts, tips and progress. Use `-t/--to` for a
  download destination, never `-o`.
* Colour is decided in `_configure()`. `NO_COLOR` beats `auto` but not
  `--color always`.
* Every data command works signed out. Sign-in options (`--email`,
  `--password-stdin`, `--totp-stdin`, `--cookie-stdin`, `--keep-alive`) are on
  the root parser and on every data sub-parser, **all with
  `default=argparse.SUPPRESS`**. A sub-parser's absent flag would otherwise
  overwrite the root's value with `None`.
* `session` is the only place a session outlives one command. It holds the
  session in memory, exposes the whole CLI, and writes nothing to disk. A
  command that fails prints to stderr and returns to the prompt; only `quit`,
  `exit`, a successful `logout`, ctrl-c at the prompt or end of input leave.

## 7. Testing

```bash
python -m pytest
python -m pytest --cov=humblebundle --cov-report=term-missing
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

The suite is hermetic. Build fixtures with `tests/conftest.py::make_page` /
`feed_page` and inject a fake source (`FakeSource`, or the `source_factory`
fixture) into `HumbleBundleClient`. Never call the live site from a test.

When a payload changes, work fixture first:

1. Add a test that reproduces the new payload shape and fails.
2. Fix `_parser.py` (preferred) or `_rsc.py`.
3. Update the relevant `from_*` constructor, keeping field names stable.
4. Update `llms.txt`, `docs/` and `CHANGELOG.md`.

`tests/` has no `__init__.py`, so test modules are top level (`test_cli`,
`conftest`, ...). `pyproject.toml` lists them explicitly in the mypy override
because mypy 2.x rejects wildcards in the first component. Add a new test module
to that list.

## 8. Documentation

| File | Audience | Purpose |
| --- | --- | --- |
| `README.md` | users | install, quick start, CLI, sign-in, fair use |
| `llms.txt` | LLM agents | signatures, return types, errors, guidance |
| `docs/quickstart.md` | users | worked examples |
| `docs/api.md` | users | every method, model and field |
| `docs/cli.md` | users | every command, option and exit code |
| `docs/architecture.md` | maintainers | why the layers exist |
| `docs/auth-and-library-scope.md` | maintainers | design decisions for the auth/library layer |
| `AGENTS.md` | AI agents | this file |
| `CHANGELOG.md` | everyone | release history |

Rules:

* Document behaviour that exists, in the present tense. Do not narrate removed
  code, past bugs or migration paths.
* Links in `README.md` are absolute (`https://github.com/.../blob/master/...`)
  so they work on PyPI.
* `CHANGELOG.md` follows Keep a Changelog and SemVer. Add entries under
  `[Unreleased]`; describe the behaviour, not the diff.
* Update `llms.txt` whenever the public surface changes — it is the reference
  agents read.

## 9. Release

Version lives in `humblebundle/__init__.py::__version__` and is read by
`pyproject.toml` (`dynamic = ["version"]`). Bump it and add a CHANGELOG entry
before releasing; PyPI rejects a version that already exists.

```bash
python build_release.py    # sdist + wheel with normalized names
pwsh ./publish.ps1         # twine check, then upload
```

`deploy.ps1` wraps both with a commit and push (`-Test` for TestPyPI,
`-SkipPublish` to stop before upload). `publish.ps1` finds an interpreter that
has `setuptools`, `wheel` and `twine`; override with `-Python <path>` or
`HB_PYTHON`. Set `$env:HB_PYPI_TOKEN` to skip the token prompt.

`MANIFEST.in` controls the sdist only. The wheel's non-Python files come from
`[tool.setuptools.package-data]` plus `include-package-data`. Keep the sdist to
files a reader of the source needs; `python -m build` then
`tar -tzf dist/*.tar.gz` is the check.

## 10. Definition of done

* New behaviour has a test that fails without the change.
* `pytest`, `ruff check`, `ruff format --check` and `mypy` are clean.
* Public surface changes are reflected in `README.md`, `llms.txt` and
  `CHANGELOG.md`.
* `humblebundle schema` still describes every model field.
* No secrets, account data or personal paths in code, fixtures or docs.
