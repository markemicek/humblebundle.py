# Scope: authentication + user library

Status: **draft for approval**
Target: `humblebundle.py` 2.0 (breaking changes are acceptable; no deprecation shims)

---

## 1. Decisions already made

| # | Decision | Choice |
|---|---|---|
| Q1 | Session persistence | **Process-lifetime only.** Ship `MemorySessionStore`. Persistence is the caller's job via an injected `SessionStore`. No `keyring`, no file store, no new runtime dependency. |
| Q2 | How users authenticate | **Password (Kratos) is the default; session-cookie import is the "more secure" alternative.** OAuth device-code and PKCE are *not available* (evidence in §3.3) and are out of scope. |
| Q4 | Third-party (Google) sign-in | **Out of scope, not implemented.** A provider sign-in needs a human at a real browser and Ory binds the round-trip to its `browser` flow (see §3.3), so there is no `SocialAuthenticator` in the package. Sign in with a browser yourself and hand the session cookie to `CookieAuthenticator` / `humblebundle auth login --cookie-stdin`. |
| Q3 | Layout | Private package `humblebundle/_auth/`, public names re-exported from `humblebundle/__init__.py`. Matches the existing `_http` / `_rsc` / `_parser` / `_values` convention. |

> **Update (implementation):** wherever this draft says the session cookie is
> `ory_kratos_session`, read `ory_session_<project-slug>` — the live deployment
> uses `ory_session_stoiccohens510ht9xek`, and the name is load-bearing (a valid
> token under the wrong name is refused with `401`). See
> [architecture](architecture.md#authentication).

Non-goals: permanent credential storage, refresh tokens, OAuth client registration, checkout, key redemption, gifting.

---

## 2. What "library" means

The user's purchased content at `/home/library`, in the site's three tabs:

| Tab | Id | Source prop | Notes |
|---|---|---|---|
| Purchased | `purchased` | *unconfirmed* | Default tab; individual keys/downloads |
| Bundles | `bundles` | `bundleItems` | Only present when non-empty |
| Vault | `vault` | `vaultItems` | Only when `vaultTabVisible` |

Each row is either a single item (`itemType: "content-entitlement"`) or a container of items (`itemType: "entitlement-group"`, linked at `/home/library/group/:id`).

---

## 3. Constraints discovered from the live site

### 3.1 Hub of auth has moved

Legacy endpoints used by the current `client.login()` are dead — `POST /login`, `/library`, `/api/v1/user/order` all return **404**. Authentication now lives on a separate Ory (Kratos/Hydra) deployment at `https://auth.humblebundle.com`.

### 3.2 There is no library JSON API

`/api/library`, `/api/user/orders`, `/api/entitlements`, `/api/v1/library`, … all 404. `api.humblebundle.com` does not resolve. `/api/auth/session-status` is the only auth probe (`{"status":"anonymous"}`). Library data is **server-rendered** into the Next.js RSC flight payload of `/home/library`, so parsing reuses the existing `_rsc` + `_parser` machinery.

### 3.3 No third-party OAuth client exists

Discovery advertises `device_code`, `authorization_code`, and PKCE `S256`, but every invented client is rejected:

```
POST /oauth2/device/auth  (no client_id)   -> 400 invalid_request  "Client credentials missing"
POST /oauth2/device/auth  (bogus id)       -> 401 invalid_client
GET  /oauth2/auth         (bogus id)       -> 302 /ui/error?error=invalid_client
```

So device-code and loopback-PKCE login require a **registered client_id** that Humble Bundle has not published. They are designed-for but not built: `Authenticator` is a Protocol, so they can be added later without touching anything else. We will **not** borrow the first-party client id from their JavaScript.

### 3.4 Data contract (recovered from the site's own mock schemas)

`UserLibraryItem` — the row model:

| Field | Type / values |
|---|---|
| `id` | order id |
| `title` | string |
| `itemType` | `content-entitlement` \| `entitlement-group` |
| `type` | `bundle` \| `storefront` \| `subscriptioncontent` |
| `deliveryMethods` | `steam`, `epic`, `origin`, … |
| `choiceDate` | ISO-8601, for `subscriptioncontent` |
| `preOrder` | bool |
| `releaseDate` | ISO-8601 |
| `entitlements` | `{ keys: [Entitlement], downloads: [Entitlement] }` |
| `productEntitlementId` | used for gifted entries |

`Entitlement` — a key or a download slot:

| Field | Type / values |
|---|---|
| `id`, `title` | string |
| `type` | `steam` \| `epic` \| `origin` |
| `redemptionData.keyFormatted` | **secret redeemable key** |
| `redeemable`, `expired`, `preOrdered`, `notGiftable`, `outOfStock` | bool |
| `redeemedAt` | ISO-8601 \| null |
| `giftStatus` | e.g. `gifted` |
| `unavailableBefore` / `unavailableAfter` | ISO-8601 \| null |
| `instructionsHtml`, `customDisclaimer`, `customCtaLabel`, `customCtaUrl`, `keyIntegrationId` | string \| null |
| `downloads` | `[{ id, key, desktopAppOnly, downloadIdentifier, downloadVersionNumber, platform, notes, createdAt, updatedAt, downloadStruct: [file…] }]` |

`downloadStruct` file entry: `name` (`pdf`/`epub`/`mobi`/`mp3`), `arch` (`x86`/`x64`/`arm64`), `size`, `small`, `md5`, `sha1`, `timestamp`, `uploadedAt`, `url: { web, bittorrent }`, `hdStreamUrl`, `sdStreamUrl`.

`platform` values: `android, asmjs, audio, comedy, ebook, image, ios, linux, mac, other, unitywasm, video, windows`.

Library query state (the site's own form schema):

| Key | Values | Default |
|---|---|---|
| `sort` | `mostRecent` \| `aToZ` \| `zToA` | `mostRecent` |
| `query` | string | `""` |
| `showRedeemed` | bool | `true` |
| `hideRevealed` | bool | `false` |
| `hideExpired` | bool | `false` |
| `platform` | array of platform keys | `[]` |
| `productType` | `game` \| `software` \| `book` | `[]` |
| `dateExpires` | ISO-8601 | — |
| `page` | int ≥ 1 | `1` |

Page props also include `hasActiveSubscription`, `subscription`, `subscriptionEntitlement`, `currentChoiceProductInfo`, `paymentMethods`, `membershipState`, `payEarlyCreditsRemaining`, `purchaseProcessing`, `vaultTabVisible`, `vaultItems`, `bundleItems`, `products`, `showRedeemed`.

---

## 4. Architecture

```mermaid
classDiagram
    class HumbleBundleClient {
        +auth SessionManager?
        +library(...) Library
        +library_item(id) LibraryItem
    }
    class SessionManager {
        +session() requests.Session
        +ensure_valid(force) None
        +invalidate() None
        +logout() None
        +status() AuthStatus
    }
    class Authenticator {
        <<Protocol>>
        +authenticate() AuthSession
    }
    class SessionStore {
        <<Protocol>>
        +load(key) AuthSession?
        +save(session) None
        +delete(key) None
    }
    class KratosAuthenticator
    class CookieAuthenticator
    class MemorySessionStore

    HumbleBundleClient --> SessionManager
    SessionManager --> Authenticator
    SessionManager --> SessionStore
    Authenticator <|.. KratosAuthenticator
    Authenticator <|.. CookieAuthenticator
    SessionStore <|.. MemorySessionStore
```

Three seams, one façade. Nothing retains a password: `SessionManager` holds an `AuthSession` plus a `reauth` callable.

### 4.1 Files

```
humblebundle/_auth/
    __init__.py     # public exports only
    _models.py      # Secret, Credentials, AuthSession, AuthStatus, AuthMethod
    _kratos.py      # KratosAuthenticator: identifier_first -> password -> optional totp
    _cookie.py      # CookieAuthenticator: import an existing browser session
    _store.py       # SessionStore Protocol + MemorySessionStore
    _manager.py     # SessionManager: lifecycle, locking, refresh, session assembly
```

### 4.2 `Authenticator` (Protocol)

```python
class Authenticator(Protocol):
    def authenticate(self) -> AuthSession:
        """Perform the sign-in handshake and return a fresh session."""
```

`KratosAuthenticator(email, password, *, totp=None, timeout=30.0, transport=None)`

- `GET /self-service/login/api` → flow id + `ui.action` (**no CSRF token required for `type: api`**).
- `POST <action>` `{"method":"identifier_first","identifier":email,"csrf_token":""}`.
- `POST <action>` `{"method":"password","identifier":email,"password":pw,"csrf_token":""}`.
- If a `totp_code` node is returned, call the `totp` callable; raise `SecondFactorRequiredError` when it is absent.
- `GET /sessions/whoami` → `identity_id`, `traits.email`, `expires_at`, `authenticator_assurance_level`.
- Maps every failure to the exception hierarchy in §4.6 and **never re-tries a rejected password**.

`CookieAuthenticator(token_or_cookie, *, domain=".humblebundle.com")`

- Accepts the `ory_kratos_session` value (or a full `Cookie:` header) exported from a browser.
- Validates with `whoami`, then assembles an `AuthSession`.
- **This is the zero-password path** and the one guaranteed to work end-to-end, because a `humblebundle.com` cookie is by definition visible to `www`.

### 4.3 `SessionStore` (Protocol)

```python
class SessionStore(Protocol):
    def load(self, key: str) -> AuthSession | None: ...
    def save(self, session: AuthSession) -> None: ...
    def delete(self, key: str) -> None: ...
```

Shipped: `MemorySessionStore` (dict + `RLock`). A Discord bot or service implements this against Redis/Postgres/KMS and passes it in — that is the entire persistence story.

### 4.4 `SessionManager`

```python
SessionManager(
    authenticator,
    *,
    store: SessionStore = MemorySessionStore(),
    refresh_skew: float = 60.0,      # refresh this many seconds before expiry
)
```

| Member | Behaviour |
|---|---|
| `session()` | Ensure valid, then return a `requests.Session` carrying the cookies. Raises `AuthenticationError`. |
| `ensure_valid(force=False)` | Load from the store; if absent/expired/`force`, call `authenticate()` once and save. Guarded by `threading.RLock`. |
| `invalidate()` | Forget the cached session and delete it from the store. |
| `logout()` | `POST /self-service/logout/api` (best effort), then `invalidate()`. |
| `status()` | `AuthStatus(email, identity_id, expires_at, valid, method)` — never includes secrets. |

`requests.Session` is **not thread-safe**, so one manager owns one session and never shares it across accounts.

### 4.5 Client integration

```python
client = HumbleBundleClient(auth=SessionManager(KratosAuthenticator(email, pw)))
client = HumbleBundleClient(auth=SessionManager(CookieAuthenticator(token)))
client = HumbleBundleClient.authenticated(email, password)   # convenience

client.library(tab="purchased", sort="mostRecent")
```

- `HumbleBundleClient.auth` is a public attribute (may be `None`).
- Authenticated calls ask `auth.session()` and hand that session to `HttpClient`.
- On `LibraryNotAuthenticatedError` / a login redirect, the client calls `auth.invalidate()` and **retries exactly once** (no loops).
- `client.login()` and the dead `_LOGIN_*` constants are **removed** (2.0 break).
- `AsyncHumbleBundleClient` gains `async def library(...)` and `async def auth_status()` via `asyncio.to_thread`.

### 4.6 Exceptions

```
AuthenticationError                       (existing)
├─ InvalidCredentialsError                (one generic message; never reveals that the
│                                          email exists, because identifier_first enumerates)
├─ SecondFactorRequiredError              (totp / webauthn node returned)
├─ SessionExpiredError                    (whoami says inactive / past expires_at)
├─ AccountLockedError                     (Kratos lockout or 429 on the login flow)
└─ LibraryNotAuthenticatedError           (no auth configured, or the page redirected to login)
LibraryItemNotFoundError(PageDataError)   (detail page had no item block)
```

### 4.7 Secret handling

```python
@dataclass(frozen=True, slots=True)
class Secret:
    _value: str
    def reveal(self) -> str: ...
    def __repr__(self) -> str: return "Secret('***')"
    __str__ = __repr__
```

Rules:

1. Session cookies, session tokens and **redeemable game keys** are `Secret`.
2. `Product.to_dict()` **omits** `Secret` fields unless `include_secrets=True`; `library show ITEM --reveal` is the only way the CLI prints them.
3. `__repr__` redaction means a traceback or a `--json` dump cannot leak a key.
4. `Secret` is never logged, even at `DEBUG`.

---

## 5. Library feature

### 5.1 Client API

```python
def library(
    self,
    *,
    tab: LibraryTab | str = "purchased",
    query: str | None = None,
    sort: LibrarySort | str = "mostRecent",
    product_types: Iterable[str] | str | None = None,
    platforms: Iterable[str] | str | None = None,
    hide_expired: bool = False,
    hide_revealed: bool = False,
    show_redeemed: bool = True,
    page: int = 1,
) -> Library: ...

def library_item(self, entitlement_id: str) -> LibraryItem: ...
def library_group(self, group_id: str) -> LibraryGroup: ...
```

Filtering is applied **client-side** over the parsed payload (the site's filters are form state), so one fetch serves all query combinations. `page` is only meaningful if the payload turns out to be paginated — confirmed by the fixture (§7).

### 5.2 Models (`models.py`)

| Model | Kind | Key fields |
|---|---|---|
| `Library` | Mapping of item id → `LibraryItem` | `tabs`, `has_active_subscription`, `membership_state`, `url`, `raw` |
| `LibraryItem(Product)` | row | `sub_title`, `item_type`, `type`, `delivery_methods`, `choice_date`, `pre_order`, `release_date`, `product_entitlement_id`, `url`, `keys`, `downloads`, `is_group` |
| `LibraryGroup(Product)` | container | `items: ProductCollection[LibraryItem]` |
| `LibraryKey` | entitlement | `id`, `title`, `platform_type`, `redeemable`, `expired`, `pre_ordered`, `not_giftable`, `out_of_stock`, `redeemed_at`, `gift_status`, `unavailable_before`, `unavailable_after`, `instructions_html`, `custom_cta_label`, `custom_cta_url`, `key_integration_id`, `redemption_key: Secret \| None` |
| `LibraryDownload` | entitlement | `id`, `title`, `platform`, `arch`, `version_number`, `notes`, `desktop_app_only`, `identifier`, `files` |
| `LibraryFile` | file | `name`, `arch`, `size`, `md5`, `sha1`, `url`, `bittorrent_url`, `hd_stream_url`, `sd_stream_url`, `uploaded_at` |
| `LibraryTab`, `LibrarySort`, `ProductType` | `str, Enum` | with `coerce()` exactly like `Category` / `StoreSort` |

All frozen, slots, `kw_only`, mapping-like, and `to_dict()` — identical conventions to `BundleItem` / `ChoiceGame`. New models must also be registered in `describe_models()` so `humblebundle schema` lists them.

Helpers: `Library.keys()`/`downloads`/`redeemable` filters, `Library.search()`, `LibraryItem.platforms`, `LibraryItem.expires_at`.

### 5.3 Parser (`_parser.py`)

- `library_block(rows) -> Mapping` — locates the library payload (`products` / `vaultItems` / `bundleItems` / the purchased list) inside the resolved RSC rows.
- `library_item_block(rows) -> Mapping` — detail page.
- Raise `LibraryNotAuthenticatedError` when the page contains the login shell instead of data (`session-status: anonymous` corroborates it).

### 5.4 CLI

The shipped grammar is noun + verb (see [the CLI reference](cli.md)); the
library-shaped part of it is:

```
humblebundle auth status
humblebundle auth login    [--email EMAIL] [--password-stdin] [--totp-stdin]
                           [--cookie-stdin] [--keep-alive] [--export]
humblebundle auth logout

humblebundle library list  [--query TEXT] [--sort mostRecent|aToZ|zToA]
                           [--page N] [--per-page N]
                           [--hide-revealed] [--hide-expired]
                           [--kind all|purchase|bundle] [--from-bundle BUNDLE]
humblebundle library show  ITEM [--reveal] [--platform NAME]
humblebundle library download ITEM [-t|--to DIR] [--platform NAME]
                           [--download-key KEY] [--file NAME] [--torrent] [--overwrite]
```

Rules:

- **Never accept `--password` or `--cookie` on argv** (leaks via `ps` and shell history). Use `--*-stdin` or an interactive `getpass` prompt.
- CI may set `HUMBLEBUNDLE_SESSION` (a cookie value) — documented as a CI-only escape hatch.
- `--reveal` prints redeemable keys; `--json` never contains them.
- The old `--tab purchased|bundles|vault` idea became `--kind` (purchase vs
  bundle entry) plus `--from-bundle`, because the site's tabs are a view of the
  same list rather than three separate resources.
- Table output reuses the existing `_TABLE_FIELDS` machinery with a `LibraryItem` profile.

---

## 6. Threat model / security checklist

| Risk | Control |
|---|---|
| Password retained by the library | Never stored; the `KratosAuthenticator` clears its reference after the handshake; `SessionManager` only holds a `reauth` callable. |
| Password on argv / in history | `--password-stdin` + `getpass`; no `--password`. |
| Token/key leak via logs, `repr`, `--json` | `Secret` wrapper; secrets omitted from `to_dict()` by default. |
| Cookie jar deserialisation RCE | Only in-memory sessions; no `pickle`. |
| Account enumeration leaking to end users | Single generic `InvalidCredentialsError`; the identifier-first distinction is never surfaced. |
| Account lockout from retries | No automatic password retry; `AccountLockedError` honours `Retry-After`. |
| Session reuse across users | One `SessionManager` per account; no process-global session; Redis/DB stores keyed by caller-supplied id. |
| Thread races on the cookie jar | `RLock` in `SessionManager`; one session per manager. |
| Stale session | `whoami` validation + 60 s refresh skew + one retry on 401. |
| Unauthorised first-party impersonation | No use of Humble's OAuth client id. |

---

## 7. ~~The one blocking unknown~~ — resolved by live recon

**Status: done.** The four unknowns below were answered against a real
authenticated session (read-only: no purchases, no redemption). The fixture step
is therefore no longer blocking the auth layer, which is implemented; it remains
the requirement for the library parser (P4).

| Unknown | Answer from live recon |
|---|---|
| Container key for the purchased tab | The library list is *not* in the page HTML. It arrives from a Next.js **server action** (`POST /home/library`, action id `607622c6…` on this build), whose flight payload carries `results[]`, `pagination{page,totalPages,totalDocs}`, `bundlesCount`, `success`, `requestId`. |
| Server-side pagination | Yes — `_1_page`, `_1_limit`, `_1_cursor`, `_1_query`, `_1_sort`, `_1_hideRevealed`, `_1_hideExpired`, `_1_dateExpires` are all real fields. `totalDocs` reflects the account's library size; `limit=100` → 100 rows, `limit=500` → 500 rows; `query` filters server-side. |
| Does a password-login cookie reach `www`? | `/api/auth/session-status` returned `{"status":"authenticated"}`, so yes: the `ory_kratos_session` cookie scoped to `.humblebundle.com` is accepted by `www`. Both auth paths are supported; no token exchange needed. |
| `entitlement-group` payload shape | Rows expose `id, title, subTitle, itemType, type, userId, contentId, productEntitlementId, collection, entitlements{keys[],downloads[]}, deliveryMethods[], preOrder, releaseDate, choiceDate`. Key entitlements include `redemptionData.keyFormatted` — the live redeemable key. |

Two implementation notes that came out of the recon:

* The server action requires a **`0` "previous state"** multipart field
  (`[{"results":[],"pagination":{…},"success":true},"$K1"]`); without it the
  action answers HTTP 500 with a digest. The `next-router-state-tree` header is
  *not* required. The future `client.library()` should reuse the existing
  `_post_fields` + `rows_from_flight` pattern used by `store_search`.
* `redemptionData.keyFormatted` is present in list responses, so redeemable keys
  must be `Secret` and hidden unless explicitly revealed (already the rule in
  `_auth/_models.py`).

The original fixture plan, kept for the library phase:

1. Log in in a browser.
2. Open DevTools → Network → the `/home/library` server-action POST → *Save
   response* as `tests/fixtures/library.html`.
3. Redact with `tools/redact_fixture.py` (new, small): replace emails, titles,
   `redemptionData.keyFormatted`, `productEntitlementId`, download URLs and
   hashes with stable fakes.
4. Commit the redacted fixture. All parser tests then run offline.

The same is needed once for `/home/library/<id>` and `/home/library/group/<id>`.

**Legal note:** `robots.txt` (Ziff Davis) explicitly prohibits automated retrieval, data mining and dataset creation. This feature must ship with a clear README warning that it reads the user's own account at their own risk, and that the project is not affiliated with Humble Bundle. (It now does.)

---

## 8. Work breakdown

| Phase | Deliverable | Acceptance |
|---|---|---|
| **P0** | Fixtures captured and redacted (`tools/redact_fixture.py`) | Redacted HTML committed, no real keys/emails (gitleaks clean) |
| **P1** | `_auth/_models.py` + `_store.py` | `Secret` redacts; `MemorySessionStore` round-trips; TOCTOU-safe |
| **P2** | `_auth/_kratos.py` + `_manager.py` + `client(auth=)`; remove `login()` | Fake-transport tests: 2-step flow, TOTP, each error mapping, expiry, invalidate, one retry |
| **P3** | `_auth/_cookie.py` | A cookie session validates via `whoami` and reaches `/home/library` |
| **P4** | Library models + `library_block` + `client.library()` | Fixture-driven parse of all three tabs; filters; secrets hidden by default |
| **P5** | `library_item()` / `library_group()` | Fixture-driven detail parse |
| **P6** | CLI `auth *` + `library list` / `show` / `download` | `--json`, `--fields`, `--limit`, `--reveal` warning |
| **P7** | Docs: `api.md`, `cli.md`, `architecture.md`, `quickstart.md`, `README.md`, `llms.txt`, `AGENTS.md`, `CHANGELOG.md`; bump to 2.0.0 | `mypy` clean, ruff clean, coverage ≥ current, `humblebundle schema` lists new models |

Tests: `tests/test_auth.py`, `tests/test_library.py`, plus `tests/fixtures/` and `tests/conftest.py` additions. Live smoke test behind `HUMBLEBUNDLE_LIVE=1`, skipped in CI by default.

---

## 9. Open items for you

1. **Fixture**: can you capture `tests/fixtures/library.html` (redacted) — or should I add a `humblebundle auth capture` helper that does the redaction for you?
2. **Password-path depth**: if the password login's cookie does not reach `www`, do we (a) document cookie-import as the only supported path, or (b) invest in a token-exchange investigation?
3. **Keys**: should the library expose redeemable keys at all by default, or always require `--reveal` / `include_secrets=True`? (My recommendation: **always require the opt-in**.)
