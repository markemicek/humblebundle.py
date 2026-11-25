# Architecture

The library is a straight pipeline with one responsibility per module. Data flows
one way, and each stage is testable in isolation.

```mermaid
flowchart TD
    subgraph transport
        HTTP[_http.HttpClient<br/>timeout · retries · backoff<br/>GET via requests · POST via http.client]
    end
    subgraph decode
        RSC1[_rsc.extract_flight<br/>HTML → flight stream]
        RSC2[_rsc.parse_flight<br/>stream → rows]
        RSC3[_rsc.resolve<br/>$refs → plain values]
    end
    subgraph locate
        P[_parser<br/>feedItems · tiers.bundleItems<br/>subscriptionProducts · storeLayout<br/>products · pagination]
    end
    subgraph model
        M[models<br/>Bundle · BundleItem · ChoiceGame<br/>Tier · Money · HumbleChoice<br/>Store · StoreProduct · StoreSearch]
        C[ProductCollection]
    end
    API[client.HumbleBundleClient]
    CLI[cli]

    API --> HTTP --> RSC1 --> RSC2 --> RSC3 --> P --> M --> C
    CLI --> API
```

## Modules

| Module | Responsibility | Knows about |
| --- | --- | --- |
| `_http.py` | Transport: headers, timeout, retries, `Retry-After`, error translation, cookies | `requests`, `http.client`, `FetchError` |
| `_rsc.py` | Next.js React Server Components payload: extract, split, resolve references | Nothing Humble-specific |
| `_parser.py` | Find the block we need inside resolved rows | Block shapes (`feedItems`, `tiers`, `subscriptionProducts`, `storeLayout`, `products`, `pagination`, `entitlements`/`downloads`, `cart`/`lineItems`) |
| `_values.py` | Normalise URLs, ISO-8601 timestamps, `[{name}]` lists, media carousels | Nothing |
| `_auth/_ory.py` | The Ory requests: start flow, submit step, `whoami`, revoke | Ory's JSON shapes |
| `_auth/_kratos.py` | Password sign-in (identifier → password → optional 2FA code) | `_ory`, `Credentials`, exceptions |
| `_auth/_refresh.py` | Best-effort HTTP session extension (`PATCH /self-service/session`), used by the keep-alive thread | `_ory`, `_models` |
| `_auth/_cookie.py` | Sign in with a cookie exported from a browser | `_ory`, `AuthSession` |
| `_auth/_store.py` | Where a session lives (`SessionStore`, `MemorySessionStore`) | `AuthSession` only |
| `_auth/_manager.py` | Session lifecycle: cache, store, renew, revoke, keep alive | An authenticator + a store |
| `_auth/_models.py` | `Secret`, `AuthSession`, `AuthStatus`, `Cookie`, `Credentials`, `AuthMethod` — no I/O | Nothing |
| `models.py` | Frozen value objects and their `from_*` constructors (`Bundle`, `Store*`, `Library*`, `Download*`, `Order*`, `Wallet`, `Account`) | `_values` |
| `download.py` | The only writer of bytes: atomic `.part` files, checksum verification, per-file failure recording | `_http`, `models`, `exceptions` |
| `client.py` | Public API: orchestrate transport → parser → models | Everything above |
| `get.py` | Module-level helpers on a per-thread default client | `client` |
| `cli.py` | Argument parsing, table/JSON rendering | `client`, `_auth`, `models` |
| `logger.py` | `configure_logging`, `silence`, `get_logger` | Standard `logging` |
| `exceptions.py` | Error hierarchy | Nothing |

## Why the RSC layer exists

humblebundle.com is a Next.js App Router application. Page data arrives inside
the React Server Components "flight" stream:

```html
<script>self.__next_f.push([1,"1:{\"feedItems\":[{\"value\":\"$2\"}]}\n2:{...}"])</script>
```

`_rsc` reconstructs the stream, splits it into rows (including `T<hex>,`
length-prefixed text rows), and resolves `"$<row-id>"` and `"$<row-id>:<path>"`
references, including the `$` tuple encoding of React elements
(`["$", type, key, props]`). The result is plain dictionaries and lists.

This layer has no knowledge of Humble Bundle. If the site switches frameworks
again, `_rsc` is the only file that needs rewriting.

## Why parsing is separate from modelling

`_parser` answers "where is the data?", `models` answers "what does it mean?".
Keeping them apart means:

* a payload reshuffle is usually a one-line change in `_parser`;
* a new field is a one-line change in a `from_*` constructor plus a dataclass
  field;
* fixtures for tests can be tiny — only the searched-for block needs to exist.

## Why frozen dataclasses

* Results are values: safe to cache, share across threads, compare and hash-free
  (models are unhashable only because they expose mutable-looking `raw`).
* `__slots__` prevents accidental attributes and keeps instances small.
* `metadata={"doc": ...}` doubles as the machine-readable schema exposed by
  `describe_models()` / `humblebundle schema`.

`Bundle` holds a private `_client` reference so `bundle.items()` can reuse the
parsed tiers. It is excluded from `keys()`, `to_dict()` and `repr()`.
`StoreSearch` holds the same reference so `next_page()` can fetch the next page
with the same filters and transport.

## Why store search does not use `requests`

Store pages are ordinary GETs — they are Next.js pages like every other page, so
they flow through `_http`, `_rsc`, `_parser` and `models` unchanged.

Search is different. The site answers it through a Next.js *server action*: a
multipart POST to `/search` carrying a build-specific action id and ordered
fields (`_1_query`, `_1_page`, `_1_hitsPerPage`, optional `_1_filters` and
`_1_sort`, then the React `0` state field). Cloudflare returns `403` for that
endpoint when the request comes from `requests`/`urllib3`, and `200` for the
same bytes sent over `http.client`. `HttpClient.post_text()` therefore builds
the multipart body itself and writes it with `http.client`, while `get_text()`
keeps using the pooled `requests.Session` (cookies, retries, `Retry-After`).

The action id changes when Humble ships a new build. `_parser.script_paths()`
lists the JavaScript chunks, `search_action_from_script()` pulls the id next to
`searchProducts`, and the client caches it — `store_search_action=` overrides it
when discovery fails.

Age gating is handled in the client rather than in the parser: `_parser.is_age_gate()`
recognises the birthday form, `HttpClient.set_cookie()` records
`age_gate_verified_birthdate`, and the page is fetched again.

## Why authentication is a separate package

Humble Bundle moved sign-in to an Ory (Kratos) deployment at
`auth.humblebundle.com`, which means three questions are now independent:

1. *how* do I prove who I am (password? cookie? something else later?)
2. *where* does the resulting session live (process memory? Redis? a pool?)
3. *when* do I need to get a new one

`_auth` answers them with three swappable pieces and one coordinator, so neither
the client nor a Discord bot ever sees a password:

```mermaid
classDiagram
    class Authenticator {
        <<Protocol>>
        +authenticate() AuthSession
    }
    class KratosAuthenticator
    class CookieAuthenticator
    class SessionStore {
        <<Protocol>>
        +load(key) AuthSession
        +save(session, key)
        +delete(key)
    }
    class MemorySessionStore
    class SessionManager {
        +ensure_valid(force) AuthSession
        +apply(session)
        +invalidate()
        +logout() bool
        +status() AuthStatus
    }
    class HumbleBundleClient
    Authenticator <|.. KratosAuthenticator
    Authenticator <|.. CookieAuthenticator
    SessionStore <|.. MemorySessionStore
    SessionManager o-- Authenticator
    SessionManager o-- SessionStore
    HumbleBundleClient o-- SessionManager
```

`_ory.py` holds the raw requests (`GET /self-service/login/browser`,
`POST <ui.action>`, `GET /sessions/whoami`, `POST /self-service/logout/api`)
and nothing else, exactly as `_http.py` holds the page transport and nothing
else. The authenticators are policy on top of it; the manager is timing on top
of them.

Sign-in runs against the **browser** flow, not the `api` flow. The two differ in
how they end: `api` returns a session token and sets no cookie, while `browser`
ends by setting the session cookie that the site's own pages read. Since the
client talks to those pages, only the second is useful to it.

The flow also has two stages rather than one. The deployment requires a strong
session: the password alone leaves a session the account pages refuse, so
sign-in continues into a second-factor challenge, and the library asks for a
code only when the site actually requests one. Concretely:

1. **Start the flow.** `GET /self-service/login/browser` answers with a flow id
   and the action URL to post to.
2. **Read the CSRF token.** The browser flow validates a CSRF token that has to
   be scraped from the rendered page. The flow JSON leaves the node empty, and
   the `csrf_token_<hash>` cookie holds a *different* string, so echoing the
   cookie is rejected.
3. **Post the identifier,** then **post the password,** each carrying that
   token. If the flow has no password node, the account has no password
   (`ProviderSignInRequiredError`) or needs a factor first
   (`SecondFactorRequiredError`).
4. **Complete the second factor** when the flow asks for one. A one-time code
   goes through the same `totp=callable`, whichever field the account uses
   (`totp_code`, `lookup_secret` or `code`). When the site instead answers with
   a step-up requirement, `_step_up()` starts a new flow at the stronger
   assurance level, which is also what makes the site send the code.
5. **Finish** by collecting the cookies from the session into an `AuthSession`.

One detail shapes the code more than the steps do: **the status code alone
cannot decide the outcome.** Kratos answers HTTP `400` both for a rejected
credential and for a step that merely advanced the flow, so `_step()` treats a
reply as a failure only when the site explained why, or when the reply leaves
nothing to continue with. Ory also asks for the identifier before the password
and answers differently for a known and an unknown account, so every rejection
is collapsed into one generic `InvalidCredentialsError`.

The deployment publishes no third-party OAuth client: unregistered `client_id`
values are refused, and borrowing Humble's first-party id would be
impersonation. `AuthMethod.DEVICE` therefore exists only as a placeholder for a
flow the site may add later.

Third-party sign-in is **not** implemented. Ory binds its OIDC round-trip to
continuity cookies that it sets only on its browser flow, so a provider sign-in
cannot be reproduced by a script. The supported approach is to sign in with a
browser, copy the session cookie, and hand it to `CookieAuthenticator` (the
CLI's `--cookie-stdin`). A password or cookie session is the whole supported
surface, which is why the package depends on `requests` alone.

## Why keep-alive does not just refresh the cookie

Ory defines a session extension route, `PATCH /self-service/session`, and
`_refresh.py` tries it: it reads the `csrf_token` out of the rendered sign-in
page (the `csrf_token_<hash>` cookie holds a *different* string, so echoing the
cookie is rejected with a CSRF 403) and posts it back. When the deployment does
not serve that route, the refusal is memoised so it is attempted once per
process. The module remains because a deployment that does expose the route can
then extend sessions with no browser involved.

The mechanism that keeps a session alive in practice is re-authenticating:
`SessionManager(keep_alive=True)` signs in again just before expiry, so a process
that runs for days never loses the session mid-request. There is no browser in
the loop.

`_ory.CODE_SECOND_FACTORS` is the only place that knows which field each
code-based factor expects. `webauthn` is absent on purpose: a security key needs
the registered authenticator, so it maps to `SecondFactorRequiredError` with the
cookie advice rather than pretending to be scriptable.

Cookie naming is deployment-specific and *load-bearing*. Ory Network derives the
name from the project slug (`ory_session_<slug>`) while self-hosted Ory uses
`ory_kratos_session`, and a valid token presented under the wrong name answers
`401` rather than being ignored — so `_cookie.py` cannot pick a name and hope.
`_ory.is_session_cookie()` recognises either spelling,
`_ory.SESSION_COOKIE_NAMES` lists the candidates a bare token is probed
against, and `whoami(token=...)` uses Ory's `X-Session-Token` header as the
fallback probe: it is name-agnostic, so a token that only works there means the
name is stale rather than the session expired, and the caller gets that
distinction instead of a misleading "expired" message.

Secrets live in `Secret`, which redacts `repr`, `str` and `format` and compares
in constant time. `AuthSession.cookies` are `Cookie` objects, so a session can be
serialised for a store without spilling the cookie value (`to_dict()` redacts
unless `include_secrets=True`).

## Why the account layer reads pages the same way the public one does

Wallet, library, item, order and order-history data all come from the same
Next.js flight payloads as the public pages, so `_parser.py` gained block
locators (`library_rows`, `library_item_block`, `wallet_block`,
`order_rows`, `signed_urls_block`, `account_identity`) and `models.py` gained
`from_payload` constructors — no new transport, no new dependency, no scraping of
rendered HTML.

Two shapes needed work beyond a field map:

**The library listing filters through a server action, not a URL.** Paging,
searching and sorting are a POST to the action the page publishes
(`filterUserLibrary`), so `library()` posts `[[...]]` arguments and parses the
returned flight rows exactly like a page. The action id changes with every
deployment, so it is discovered from the page's JavaScript chunks, cached per
client, and overridable through `actions=` — the same strategy as store search.

**Downloads are nested one level deeper than they look.** On the item page an
entitlement publishes a *subproduct* whose own `downloads[]` hold the real
groups, and each group's `downloadStruct[]` holds the files. The library
listing publishes the same subproduct with `downloads: $undefined`, so a naive
one-level read produces items that look file-less. `LibraryDownload` therefore
carries `groups_from_entitlement()` and `signed_urls()`, and every consumer —
`LibraryItem`, `download_manifest()` and the CLI — goes through them so the
flattening happens once.

**Three different ids name one item.** A listing row's `id` is the *library item
id* (also the id in `/home/library/content/<id>` and the id of its entitlement),
while the detail page's `userLibraryItem.id` is the *product id* — fetching
`/home/library/content/<product id>` finds nothing. `library_item()` therefore
keeps the id its page was fetched with, and signing uses the owning
`entitlements.downloads[].id` (`LibraryDownload.entitlement_id`), which is
exactly what the site's own download button posts.

## Why reading and writing downloads are separate

`download_manifest()` returns URLs; it never touches the CDN. Three reasons:

* **The URLs are signed and expiring** (`DownloadManifest.expires_at`), so a
  read that "helpfully" fetched them would produce files whose provenance is
  unclear and a cache that goes stale.
* **The formats are wildly different** — Windows/macOS/Linux archives, DRM-free
  audio in three codecs, ebooks in PDF/EPUB/MOBI, comics, `.torrent` files and
  third-party redemption links. A manifest that picked a policy would be wrong
  for most callers.
* **Resume, checksums and destinations are the caller's business.** Every file
  carries `size_bytes`, `md5`, `sha1`, `arch` and `uploaded_at`, which is
  everything needed to write a correct downloader.

What is *not* a caller's business is the byte plumbing, so `download.py` owns
it: `HumbleBundleClient.download()` is `download_manifest()` plus
`Downloader.save()`, and the CLI calls the same module. One implementation means
one set of semantics for the things that are easy to get wrong:

* write into `name.part`, then `os.replace` — an interrupted transfer cannot
  leave a truncated file under the real name;
* hash while streaming and compare with the published `sha1`/`md5` before the
  rename, deleting the partial file on a mismatch;
* record a failure per file on the `DownloadReport` rather than raising, so one
  bad link does not lose the item;
* refuse a file name that would escape the destination, and never invent one.

Library code still never prints: progress is a `progress=` callback receiving
`DownloadProgress` events, and the CLI passes a printer. Streaming itself lives
in `_http.HttpClient.iter_bytes()` (with `iter_session_bytes()` for a bare
session), so the download path gets the same retry, backoff and `Retry-After`
handling as every other request.

Keys get the same treatment from the other side: `LibraryKey.key` is a `Secret`,
`reveal()` is the only way out, `to_dict()` redacts, and the CLI masks it unless
`--reveal` is passed. A redeemed key is not a secret a caller should have to
remember to protect.

## Why orders are located by UUID

`/home/purchases/<orderNumber>` renders an empty page while
`/home/purchases/<uuid>` carries the full view, and the listing rows already
include `lineItems`. So `order()` prefers the listing, falls back to the UUID
page only when the rows are truncated, and accepts either identifier. The
listing's line prices are net of the charity and gratuity split, which is why
`Order` reports `subtotal`, `donations` and `tax_total` separately: they
reconcile (`lines + donations + tax == total`) even though the detail page's
`totalPrice` per line silently folds the extra lines in.

Some orders publish a `taxPortions` list whose amounts are all zero while
`totalTax` is non-zero; `_tax_lines()` reports a single `("Tax", totalTax)` line
in that case rather than a breakdown that does not add up.

## Error policy

| Situation | Exception |
| --- | --- |
| Connection error/timeout after retries | `FetchError` (no status code) |
| HTTP 4xx/5xx (except 429 after retries) | `FetchError(status_code=...)` |
| HTTP 429 after retries | `RateLimitError` |
| HTML without an RSC payload | `PageDataError` |
| Payload without the expected block | `PageDataError` (bundle page: `BundleNotFoundError`, store page: `StoreProductNotFoundError`) |
| Age gate that could not be answered | `AgeVerificationError` |
| Wrong e-mail/password (generic message, no account enumeration) | `InvalidCredentialsError` |
| The account has no password (third-party sign-up only) | `ProviderSignInRequiredError` |
| Account has a second factor and no `totp` was supplied | `SecondFactorRequiredError` |
| Sign-in throttled or account locked | `AccountLockedError` |
| Session rejected, and rejected again after renewal | `SessionExpiredError` |
| Any other sign-in rejection | `AuthenticationError` |
| A file that cannot be written, or an unusable destination | `DownloadError` |
| A file that does not match its published checksum | `ChecksumMismatchError` |
| An account method used with no session | `AuthenticationError` (raised before any fetch) |
| No owned item matched a name | `LibraryItemNotFoundError` (message lists the candidates) |
| No order on the account has that number or id | `OrderNotFoundError` |
| The wishlist is requested | `WishlistUnavailableError` (feature off site-wide) |

Errors are never swallowed: a failure raises, and a page that cannot be parsed
raises `PageDataError` rather than returning `None`.

## Testing strategy

* `tests/test_rsc.py` — reference resolution, text rows, cycles, depth guards.
* `tests/test_client.py` — the full pipeline against synthetic pages injected via
  `HumbleBundleClient(source=FakeSource(...))`.
* `tests/test_http.py` — retry/backoff/status behaviour with a fake session and an
  injected `sleep` (no real delays, no sockets).
* `tests/test_models.py`, `tests/test_cli.py`, `tests/test_get.py`,
  `tests/test_values_logging.py` — models, argument handling, output formats,
  helper wiring and logging.
* `tests/test_store.py` — store landing/sections, product detail, price/SKU
  matching, age gate, search action discovery, paging and filters, against
  synthetic pages plus a fake transport with `post_text`/`set_cookie`.
* `tests/test_auth.py` — the whole sign-in handshake against `FakeTransport`,
  which replays a scripted Ory flow (identifier → password → optional TOTP →
  `whoami`) and records the bodies posted at each step. Also covers `Secret`
  redaction, `Credentials` validation, store round-trips, manager caching and
  renewal, and the client's 401-invalidate-retry path.

No test touches the network; CI therefore cannot be flaky because of the site.
