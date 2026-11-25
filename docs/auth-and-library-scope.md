# Authentication and library design

How the account surface is put together and why. Implementation lives in
`humblebundle/_auth/` and `humblebundle/models.py`; the mechanical detail is in
[architecture.md](architecture.md). This page records the decisions.

## Goals

- Read an account's own pages (wallet, library, keys, downloads, orders) with a
  session the caller supplies.
- Read public pages with no session at all, using the same client.
- Never write a secret to disk, a log line or an exception message.
- Change nothing on the site: no cart, no checkout, no redemption, no purchase.

Non-goals: permanent credential storage, refresh tokens, OAuth client
registration, checkout, key redemption, gifting.

## Decisions

### Session persistence: process lifetime only

`MemorySessionStore` ships and is the default. A `SessionStore` is a three-method
Protocol (`load`, `save`, `delete`), so a service can put sessions in Redis,
Postgres or a KMS without the library guessing. No `keyring`, no file store, no
new runtime dependency.

### Sign-in: password or cookie

Two authenticators, both headless:

| Method | Authenticator | Notes |
| --- | --- | --- |
| e-mail + password | `KratosAuthenticator` | Ory Kratos; the deployment's second factor is part of the same handshake |
| …plus a one-time code | `KratosAuthenticator(totp=...)` | the callable covers TOTP, a backup code and an e-mailed/SMS code |
| a session cookie from a browser | `CookieAuthenticator` | no password ever reaches the process |

A third-party (Google) button exists on the site and is **not** implemented: Ory
binds its OIDC round-trip to cookies it sets only on its browser flow, so the
flow cannot be reproduced by a script. Sign in with a browser and hand the cookie
to `CookieAuthenticator` / `humblebundle auth login --cookie-stdin`.

The deployment publishes no OAuth client, so device-code and PKCE login are
unavailable. `AuthMethod.DEVICE` exists as a placeholder only; the first-party
client id is never borrowed.

### Layout: a private subpackage

`humblebundle/_auth/` holds the implementation and `humblebundle/__init__.py`
re-exports the public names, matching the existing `_http` / `_rsc` / `_parser` /
`_values` convention.

## The three seams

- `Authenticator` — *how* to prove identity; returns an `AuthSession`.
- `SessionStore` — *where* a session lives.
- `SessionManager` — *when* to renew. It reuses a session until it is within
  `refresh_skew` of expiring, then signs in again.

`SessionManager(..., keep_alive=True)` runs that in a daemon thread for a process
that outlives one request. `logout()` stops the thread before revoking, so a
revoked session cannot be signed back in.

## The session cookie

Ory Network names the cookie `ory_session_<project-slug>`; self-hosted Ory uses
`ory_kratos_session`. The name is load-bearing: a valid token presented under the
wrong name is refused with `401`. So a pasted `name=value` is used verbatim, a
bare token is tried against `_ory.SESSION_COOKIE_NAMES`, and `cookie_name=` pins
a name if a deployment introduces another.

## What "library" means

The user's purchased content at `/home/library`, in up to three tabs:

| Tab | Id | Notes |
| --- | --- | --- |
| Purchased | `purchased` | the default; individual keys and downloads |
| Bundles | `bundles` | only present when non-empty |
| Vault | `vault` | only when the account has one |

A row is either one item (`itemType: "content-entitlement"`) or a container of
items (`itemType: "entitlement-group"`).

### The listing comes from a server action

The list is not in the page HTML. It arrives from a Next.js server action whose
id rotates with each deployment, so it is discovered from the page's JavaScript
chunks, cached per client, and overridable through `actions=`. The action takes
the site's own filter state as ordered multipart fields, including a "previous
state" field the server requires.

### Three ids name one item

| Id | Where it comes from | Use |
| --- | --- | --- |
| library item id | a listing row's `id` | `/home/library/content/<id>`; also the entitlement id |
| product id | the detail payload's `userLibraryItem.id` | display only — it does not resolve as a route |
| `productEntitlementId` | listing rows | not needed for downloads |

`library_item()` keeps the id its page was fetched with, and signing uses the
owning `entitlements.downloads[].id` (`LibraryDownload.entitlement_id`), exactly
what the site's own download button posts.

### Downloads are nested two levels deep

An entitlement publishes a subproduct whose `downloads[]` hold the real groups,
and each group's `downloadStruct[]` holds the files. The listing publishes the
same subproduct with `downloads: $undefined`, so a one-level read produces items
that look file-less. `LibraryDownload.groups_from_entitlement()` and
`signed_urls()` do the flattening once; every consumer goes through them.

### Keys are secrets

A row's key entitlement exposes `redemptionData.keyFormatted`, the live
redeemable key. It is wrapped in `Secret`: `repr`, `str` and `format` print
`***`, `to_dict()` redacts, and the CLI masks it unless `--reveal` is passed.

## Read-only by contract

The account layer may `GET` pages and `POST` the site's own read actions
(library filter, signed URLs, wallet balance). It never adds to a cart, checks
out, claims a key, redeems a key or accepts a purchase. Those are irreversible
and outside the package's contract.

## Security checklist

| Risk | Control |
| --- | --- |
| Password retained by the library | used for one handshake, then dropped |
| Password on argv or in history | `--password-stdin` / `getpass`; no `--password` |
| Token or key leaking through logs, `repr` or `--json` | `Secret`; redacted `to_dict()` |
| Cookie jar deserialisation | in-memory sessions only; no `pickle` |
| Account enumeration | one generic `InvalidCredentialsError` |
| Account lockout from retries | no automatic password retry; `Retry-After` honoured |
| Session reuse across users | one `SessionManager` per account |
| Thread races on the cookie jar | `RLock`; one session per manager |
| Stale session | `whoami` validation, refresh skew, one retry on `401` |

## Fair use

`robots.txt` disallows automated retrieval under `/auth/`, `/api/`, `/home` and
`/user`, so authenticated use goes against that policy. The README states this,
that the project is not affiliated with Humble Bundle, and that account reads are
limited to the caller's own data. Keep request volume low and reuse one client.
