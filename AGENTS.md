# AGENTS.md

Instructions for AI coding agents working **in this repository**. For instructions
on *using* the library, read [`llms.txt`](llms.txt) first — it is the compact API
reference. Human-oriented docs live in [`README.md`](README.md).

## What this project is

`humblebundle.py` is an unofficial, typed Python client for humblebundle.com.
It reads public page data without signing in, and an account's own pages (wallet,
account, library, keys, downloads, orders) when handed a session. It never buys,
redeems or claims anything. Runtime code lives in `humblebundle/`, tests in
`tests/`.

## Ground rules

1. **No network in tests.** Every test must run offline. Build page fixtures with
   `tests/conftest.py::make_page` / `feed_page` and inject a fake source
   (`FakeSource` or the `source_factory` fixture) into `HumbleBundleClient`.
   Never call the live site from a test.
2. **Keep the layers separate.** Each module has exactly one job:
   * `_rsc.py` — Next.js flight payload → plain Python values. No Humble-specific
     knowledge, no model imports.
   * `_parser.py` — locate the blocks (`feedItems`, `tiers.bundleItems`,
     `subscriptionProducts`, `storeLayout`, `products` + `pagination`,
     `entitlements`/`downloads`, order `cart`/`lineItems`) inside resolved rows.
   * `models.py` — typed, frozen value objects and their `from_*` constructors.
   * `client.py` — orchestration of transport + parser + models. No parsing or
     URL/anomaly logic inline.
   * `_http.py` — transport concerns only (headers, timeout, retries, cookies,
     errors).
   * `_auth/` — the authentication layer, split the same way: `_ory.py` holds
     the Ory HTTP primitives, `_kratos.py` the password flow, `_refresh.py` the
     best-effort session extension, `_cookie.py` the cookie hand-off, `_store.py`
     session storage, `_manager.py` the session lifecycle (including keep-alive)
     and `_models.py` the I/O-free value objects.
3. **Models are frozen dataclasses with `slots=True` and `kw_only=True`.**
   Fields must be declared at class level, typed, and carry
   `metadata={"doc": "..."}`, because `describe_models()` (and therefore
   `humblebundle schema`) publishes that metadata to users and AI agents.
   Skip fields from the public surface by prefixing the name with `_` (for
   example `Bundle._client`).
4. **`to_dict()` must stay JSON-serialisable.** Route new values through
   `_jsonable()` in `models.py`; never leak datetimes or `Money` objects.
5. **All public callables need Google-style docstrings** with `Args`, `Returns`
   and `Raises` where applicable, plus a short runnable example for anything a
   newcomer would call first. Doctest examples that need the network must be
   marked `# doctest: +SKIP`.
6. **Errors:** raise from `exceptions.py` only. `FetchError` carries `url` and
   `status_code`. Never swallow exceptions (the old `logger.Logger` decorator
   that did so has been removed on purpose).
7. **Logging:** use `logger.get_logger()`; never `print()` in library code, never
   configure handlers outside `logger.configure_logging()`.
8. **Compatibility:** `humblebundle.get.*`, the module-level helpers and
   `Bundle.stepin()` are part of the public contract. Deprecate before removing.
9. **Python floor is 3.10** (`pyproject.toml`). Keep annotations PEP 604 style
   (`str | None`) with `from __future__ import annotations`.
10. **Store search is a POST, not a GET.** It goes through
    `HttpClient.post_text()` (multipart, written with `http.client` because
    Cloudflare rejects `requests`/`urllib3` on that endpoint) and needs the
    Next.js server-action id from `_parser.search_action_from_script()`. Never
    "fix" this by switching the search call back to `requests`; check the live
    site first and keep the id cache/override (`store_search_action=`).
11. **Age gates are answered with a cookie**
    (`HttpClient.set_cookie("age_gate_verified_birthdate", ...)`), then the page
    is re-fetched. Tests must cover both the unlocked page and the
    `AgeVerificationError` path.
12. **Authentication is Ory (Kratos), not the old `/login` endpoint.** The
    sign-in host is `auth.humblebundle.com`, and the `browser` flow is the one
    that matters: the `api` flow sets no session cookie, so its token only works
    as an `X-Session-Token`, never as a cookie. The browser flow is still fully
    headless — `_ory.start_browser_flow()` gets the flow, `flow_csrf_token()`
    scrapes the CSRF value off the rendered page (the `csrf_token_<hash>` cookie
    holds a *different* string). Never reintroduce a `client.login()`; the
    endpoints it used are gone. Add a new `Authenticator` instead and hand it to
    `SessionManager` — the client, the CLI and the stores must not learn a new
    auth mechanism.
13. **Secrets never render.** Passwords, cookie values, session tokens and
    redeemable keys go in `Secret`; `repr`/`str`/`format` print `***` and
    `to_dict()` redacts unless `include_secrets=True` is passed explicitly.
    Never log a revealed secret, never put one in an exception message, and never
    accept one as a CLI argument (use `--*-stdin` or `getpass`).
14. **Errors on the auth path must not leak account existence.** Report every
    rejected credential as the same generic `InvalidCredentialsError`, because
    Kratos asks for the identifier before the password and answers differently
    for a known and an unknown account. `ProviderSignInRequiredError` is the one
    deliberate exception (it reveals that the account has no password); its
    docstring explains why.
15. **Third-party sign-in is not implemented, and there is no browser in this
    package.** There is no `SocialAuthenticator`, no provider discovery and no
    Playwright dependency — they were removed deliberately, because Ory binds
    the OIDC round-trip to continuity cookies it sets only on its `browser` flow
    (a provider URL from a scripted `api` flow fails with
    `no resumable session found`). Sign-in is `KratosAuthenticator` (password +
    optional `totp=callable`) or `CookieAuthenticator` (a cookie the user copies
    out of their own browser). Do not reintroduce a provider flow or a browser
    automation dependency without an explicit request.
16. **`AuthMethod.OIDC` and `AuthSession.provider` stay as metadata only.**
    `CookieAuthenticator.authenticate(method=, provider=)` accepts overrides so a
    cookie session can record that it came from a third-party sign-in; nothing
    produces them automatically.
17. **`totp=callable` covers every code-based second factor** (`totp`,
    `lookup_secret`, `code`) via `_ory.CODE_SECOND_FACTORS`. Add a new group
    there, not a new authenticator. WebAuthn is intentionally unsupported and
    must keep directing the user to a cookie.
18. **Never hard-code the session cookie name as `ory_kratos_session`.** Ory
    Network names it `ory_session_<project-slug>` — on this deployment
    `ory_session_stoiccohens510ht9xek` — and the name is part of what is
    validated: a valid token under the wrong name answers `401`. Use
    `_ory.is_session_cookie()` for recognition and
    `_ory.SESSION_COOKIE_NAMES` for the bare-token probe. If a new name appears,
    put it first in that tuple rather than adding a branch.
19. **Signing in is optional for every command.** `_client_auth()` returns `None`
    when no sign-in option was given, and `HumbleBundleClient(auth=None)` reads
    the public pages — never make a catalogue command require credentials.
20. **The CLI's session story is "one process, one session, no disk".** The
    sign-in options (`--email`, `--password-stdin`, `--totp-stdin`,
    `--cookie-stdin`, `--keep-alive`) live on the root parser *and* on every
    data sub-parser, always with `default=argparse.SUPPRESS`: without SUPPRESS a
    sub-parser's absent flag overwrites the value the root parser already
    captured. `humblebundle session` is the only place a session outlives one
    command; do not add a cookie cache file to make `auth login` "remember" a
    session between invocations.
21. **The session prompt exposes the whole CLI, not a subset.** `_run_session()`
    routes `auth` through `_session_auth()` (which uses the session's *own*
    manager, never a second one), handles `schema`/`version` locally, and gives
    every data command the shared client through the same `_dispatch()` the
    shell uses. When adding a command, add it to `_HANDLERS` and the prompt gets
    it for free — do not reintroduce a narrow allowlist that silently hides
    features from the prompt.
22. **Nothing typed at the prompt may end the session.** The loop catches
    `KeyboardInterrupt` (cancel that command, keep prompting), `HumbleBundleError`
    and a bare `Exception`; only `quit`/`exit`, a successful `logout`, ctrl-c at
    the prompt, or end of input stop it. `SessionManager.ensure_valid(force=True)`
    restores the previous session when re-authentication fails, so a mistyped
    one-time code never signs anyone out — keep that behaviour.
23. **A listing must name its product in a form the next command accepts.**
    Bundles carry a key (`survivalfittest_bundle`) that is NOT their slug
    (`survival-fittest`), so tables print a `SLUG` column when it differs from
    the key, a `tip:` line spells out the follow-up command, and
    `client.bundle()` / `client.items()` fall back to a feed lookup by key or
    title before failing. Do not add a command whose argument cannot be obtained
    from the output of another command.
24. **Account reads are read-only, always.** The library, wallet, order and
    download code may `GET` pages and `POST` the site's own read actions
    (`filterUserLibrary`, `getSignedUrlsForEntitlements`,
    `walletNavBalanceAction`). It must never add to a cart, check out, claim a
    key, redeem a key or accept a purchase — those are irreversible and outside
    this package's contract. Add action ids through the `actions=` mapping
    (overridable per client), never as a hard-coded literal at a call site.25. **Every account method raises `AuthenticationError` when there is no
    session** (`_require_session()`), before any page parse. A signed-out client
    must say "sign in first", never `PageDataError`; the CLI relies on that to
    print its session banner instead of a parse failure.
26. **Download groups are two levels deep on the item page.** The entitlement
    publishes a subproduct (`id: "No Content"`) whose `downloads[]` hold the
    real groups, and each group's `downloadStruct[]` holds the files. The
    listing, by contrast, publishes the subproduct with `downloads: $undefined`.
    Flattening lives in `LibraryDownload.groups_from_entitlement()` /
    `signed_urls()` — do not re-walk the raw payload anywhere else, and do not
    "simplify" it back to one level (that silently drops every file).
27. **The item page signs its own URLs.**
    `subproduct.signedUrls.signedUrls{<machine>{<groupKey>{<filename>: url,
    <filename>.torrent: url}}}` plus `expiresAt`, so `library_item()` already
    returns fetchable `DownloadFile.url`s and `download_manifest()` does no I/O
    beyond re-signing what is missing. Keep that separation: a read method
    returns URLs, and **only `humblebundle/download.py` writes bytes**. The CLI
    calls that module rather than streaming itself, so `Downloader` is the one
    place where atomic writes, checksums and retries live.
28. **Orders are keyed by UUID, not by order number.**
    `/home/purchases/<orderNumber>` renders an empty page while
    `/home/purchases/<uuid>` carries the full view, so `order()` prefers the
    listing rows (which already include `lineItems`) and only loads the UUID
    page when items are missing. Line prices in the listing are net:
    `item.total_price + donations + tax_total == total`.
29. **Keys are `Secret`s, not strings.** `LibraryKey.key` is wrapped, `reveal()`
    is the only way out, `to_dict()` redacts, and the CLI prints `***` unless
    `--reveal` is passed. Never add a code path that formats a key into a log
    line, a table without the mask, or `argv`.
30. **The wishlist is off site-wide.** Every entry point 4xxes, so
    `client.wishlist()` raises `WishlistUnavailableError` and is not retried, not
    worked around with a guessed endpoint, and not hidden from the CLI. If the
    site ever brings it back, actually check it live before removing the raise.
31. **The CLI grammar is `NOUN VERB [ARGS]`, and it is the whole grammar.**
    POSIX/GNU-style, the shape `gh`, `kubectl` and `docker` use: five nouns with
    verbs (`bundles list|show|items`, `choices list|show`, `store list|search|show`,
    `library list|show|download`, `orders list|show`, `auth login|status|logout`)
    plus the single-action `account`, `wallet`, `wishlist` (no verb) and the
    utilities `session` and `schema`. `list` always lists, `show` always opens
    the record it was given, and **the record is always positional** —
    `store show hades`, never `store --item hades`. A new capability is a new
    *verb* on an existing noun (or a new noun), not a flag that changes what a
    verb means; inventing `--item`/`--items` to avoid a positional is exactly
    the over-engineering this grammar replaced.
32. **Each verb owns its own options, and argparse is the validator.** Verbs get
    their own sub-parser, so a flag cannot be given to a command it does not
    apply to: `library show ITEM --hide-expired` is a usage error, not a
    silently ignored flag, and `library download` with no `ITEM` exits `2`
    before any request. Never reintroduce post-parse validation loops, shared
    `frozensets` of "which command accepts which flag", or hand-written "add
    --item NAME" errors — those existed because one parser had to serve several
    meanings. The verbs are dispatched through `_HANDLERS[(noun, verb)]`, and
    `_VERB_NOUNS` is what tells `main()` that a bare noun means "print my
    verbs" rather than "run me".
33. **No deprecated spellings, no aliases.** Before 3.0 the CLI had `bundle`,
    `items`, `store-product`, `store-search`, `library-item`, `download` and
    `order` as hidden aliases. They are gone, and new ones must not be added:
    the package is young enough that a clean break is cheaper than a compatibility
    layer nobody tests. Never document a spelling that is not in `--help`.
34. **Exit codes name the kind of failure.** `EXIT_OK`=0, `EXIT_ERROR`=1,
    `EXIT_USAGE`=2 (argparse), `EXIT_AUTH`=3, `EXIT_NOT_FOUND`=4,
    `EXIT_NETWORK`=5, mapped by `_exit_code()`. Anything that wraps or re-raises
    an exception must keep its class (see `_with_tip()`) — collapsing a
    `BundleNotFoundError` or a 404 into a plain `HumbleBundleError` silently
    changes the exit code a script branches on. A new error class needs a
    decision here, not a default.
35. **The output contract is `-o table|json|jsonl|tsv`.** `table` is for people,
    `json` keeps the envelope, and `jsonl`/`tsv` describe the **records** only,
    one line each. `--raw` is a JSON modifier (it implies `-o json`), `-q` drops
    every non-data line (counts, `tip:` hints, download progress), and colour is
    decided once in `_configure()` with `NO_COLOR` (https://no-color.org)
    beating `auto` but not `--color always`. `-o` is the output format
    everywhere, so a download destination is `-t/--to` — one letter must not
    mean two things.
36. **Library filters say what they filter.** `--kind all|purchase|bundle` keys
    off `LibraryItem.is_bundle` (the entry's `content_type`), and `all` is the
    default because a filter nobody asked for is a bug. `--from-bundle BUNDLE`
    keys off each entry's `subtitle`, which is the only field that records which
    bundle an item came from — `bundlesCount` on the listing is `0` for most
    accounts, so do not build membership on it. Walking the listing to find
    members goes through `client.library(page=...)`, never `Library.next_page()`:
    a page built by a fake or by a bare model has no client to continue with.

Symptoms: `PageDataError` / `BundleNotFoundError` / `StoreProductNotFoundError`
in production, a 403 on store search, or fixtures no longer resembling real
HTML. Then:

1. Add a *fixture-first* test that reproduces the new payload in
   `tests/conftest.py` style (synthetic HTML with `self.__next_f.push`).
2. Fix `_rsc.py` if the flight framing changed, or `_parser.py` if only the
   location/shape of the block changed — prefer `_parser.py`.
3. Update `models.py` field mapping in the relevant `from_*` classmethod, keeping
   field names stable (add new fields, deprecate old ones).
4. Update `llms.txt` field tables and `CHANGELOG.md`.

## Commands

```bash
python -m pytest                 # hermetic suite
python -m pytest --cov=humblebundle
python -m ruff check .
python -m ruff format --check .
python -m mypy
```

Release helpers: `python build_release.py` then `pwsh ./publish.ps1` (builds
sdist/wheel and uploads via twine). `publish.ps1` picks the interpreter itself:
`-Python` / `HB_PYTHON` win when set, otherwise every candidate (`python` on PATH,
`py` launcher installs, per-user installs, Microsoft Store alias) is probed for
setuptools + wheel + twine and the first working one wins. That matters here —
`python` on PATH is Python 3.13 with no setuptools, while the Store Python 3.10
has setuptools 65, wheel and twine, which is what the normalization step in
`build_release.py` needs. `BUILD_PY` (Python) overrides the interpreter used by
`build_release.py` itself. Version lives in `humblebundle/__init__.py::__version__`
and is read by `pyproject.toml` (`dynamic = ["version"]`).

One-shot release: **Ctrl+Shift+B** runs `./deploy.ps1` (`.vscode/tasks.json`).
It asks for a commit message, commits everything, then asks whether to push the
branch to `origin` (answer `n` to keep the commit local), then offers to build
and upload to PyPI — enter the API token at the secure prompt, or answer `n` at
the question to skip the upload. Flags: `-Test` (TestPyPI), `-Push` (push
without asking), `-SkipPush` (never push, no prompt), `-SkipPublish`,
`-Message`, `-Python <path>`. Bump `__version__` first; PyPI rejects a version
that already exists.

The token prompt **is** paste-friendly (Ctrl+V / right-click); the characters are
simply not echoed. `publish.ps1` strips stray whitespace, newlines and zero-width
characters from the paste, verifies the `pypi-` prefix and length, and refuses a
TestPyPI token when uploading to PyPI. A 401/403 from PyPI means a truncated
paste, a mismatched scope (the project on PyPI is `humblebundle.py`), or a
revoked token — the script explains this and offers a retry. Set
`$env:HB_PYPI_TOKEN` to skip the prompt.

## Definition of done

- New behaviour has a test that fails without the change.
- `pytest`, `ruff` and `mypy` are clean.
- `README.md` / `llms.txt` / `CHANGELOG.md` updated if the public surface moved.
- `humblebundle schema` output still describes every model field.
