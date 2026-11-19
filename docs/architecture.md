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
| `_parser.py` | Find the block we need inside resolved rows | Block shapes (`feedItems`, `tiers`, `subscriptionProducts`, `storeLayout`, `products`, `pagination`) |
| `_values.py` | Normalise URLs, ISO-8601 timestamps, `[{name}]` lists, media carousels | Nothing |
| `models.py` | Frozen value objects and their `from_*` constructors | `_values` |
| `client.py` | Public API: orchestrate transport → parser → models | Everything above |
| `get.py` | Module-level helpers on a per-thread default client | `client` |
| `cli.py` | Argument parsing, table/JSON rendering | `client`, `models` |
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

## Error policy

| Situation | Exception |
| --- | --- |
| Connection error/timeout after retries | `FetchError` (no status code) |
| HTTP 4xx/5xx (except 429 after retries) | `FetchError(status_code=...)` |
| HTTP 429 after retries | `RateLimitError` |
| HTML without an RSC payload | `PageDataError` |
| Payload without the expected block | `PageDataError` (bundle page: `BundleNotFoundError`, store page: `StoreProductNotFoundError`) |
| Age gate that could not be answered | `AgeVerificationError` |
| Login rejected / captcha / 2FA needed | `AuthenticationError` |

Errors are never swallowed. The pre-1.0 `logger.Logger` decorator that caught
every exception and returned `None` has been removed.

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

No test touches the network; CI therefore cannot be flaky because of the site.
