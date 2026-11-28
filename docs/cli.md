# CLI reference

Installing the package creates `humblebundle`; `python -m humblebundle` behaves
identically. Every command writes results to stdout and errors to stderr.

```
usage: humblebundle [-h] [--version] [-o FORMAT] [--json] [--fields LIST]
                    [--limit N] [--raw] [-q] [--color {auto,always,never}]
                    [--no-color] [--email ADDRESS] [--password-stdin]
                    [--totp-stdin] [--cookie-stdin] [--keep-alive] [-v]
                    [--timeout SECONDS]
                    NOUN ...
```

## The grammar

```
humblebundle NOUN VERB [ARGS]
```

That is the shape `gh`, `kubectl` and `docker` use, and it is the shape this CLI
uses too:

1. **NOUN** is the thing you are asking about — `bundles`, `choices`, `store`,
   `library`, `orders`, `auth`, plus the single-action `account`, `wallet` and
   `wishlist`.
2. **VERB** is what you want to do with it — `list`, `show`, `items`, `search`,
   `download`, `login`.
3. **ARGS** is the record it acts on, always **positional**:
   `humblebundle store show hades`.

Learn the pattern once and it holds everywhere: `bundles show`, `store show`
and `orders show` all mean "open the record I just named", and `list` always
means "show me all of them". A noun with a single action takes no verb at all.

The three questions the parser answers for you:

```bash
humblebundle                     # which nouns are there?
humblebundle library             # which verbs does 'library' have?
humblebundle library download --help   # what does this one command take?
```

## Global options

| Option | Meaning |
| --- | --- |
| `--version` | print the library version and exit `0` |
| `-v`, `--verbose` | log to stderr; repeat for `DEBUG` |
| `--timeout SECONDS` | HTTP timeout (default `30`) |

## Sign-in options (all data commands)

Every data command works signed out against the public pages. Adding one of
these options signs in for that command, so the same command can also read the
pages that need an account.

| Option | Meaning |
| --- | --- |
| `--email ADDRESS` | sign in with this account |
| `--password-stdin` | read the password from stdin instead of prompting |
| `--totp-stdin` | read the second factor (TOTP or e-mailed code) from stdin |
| `--cookie-stdin` | use a session cookie you already have instead of signing in |
| `--keep-alive` | renew the session in the background while the command runs |

Every option in this document is accepted before or after the noun and verb,
because the options are inherited by each level rather than declared per
command:

```bash
humblebundle bundles list games                          # signed out
humblebundle --email me@example.com bundles list games   # signed in
humblebundle bundles list games --email me@example.com   # the same command
```

Nothing is written to disk either way. For several commands against one
sign-in, use [`session`](#session).

## Output options (all data commands)

| Option | Meaning |
| --- | --- |
| `-o`, `--output FORMAT` | `table` (default), `json`, `jsonl` or `tsv` |
| `--json` | shorthand for `-o json` |
| `--fields a,b,...` | keep only these fields |
| `--limit N` | print at most `N` records |
| `--raw` | include the untouched source payload (implies JSON) |
| `-q`, `--quiet` | data only: no counts, no tips, no progress |
| `--color {auto,always,never}` | colourise the human-readable output (default `auto`) |
| `--no-color` | never colourise the output |

Pick the format that matches the consumer:

| Format | Use it for |
| --- | --- |
| `table` | reading. Aligned columns, a count and a `tip:` line naming the next command |
| `json` | one call that needs the whole payload, including page metadata |
| `jsonl` | streaming: one object per line, ready for `jq -c`, `while read` or a model's context |
| `tsv` | spreadsheets, `cut`, `awk`: a header row, then one tab-separated row per record |

```bash
humblebundle library list -o jsonl | jq -c '{key, title}'
humblebundle bundles list -o tsv --fields key,title | column -t -s $'\t'
humblebundle store show hades --fields title,price -o tsv
```

`--raw` is a JSON modifier rather than a format of its own, so it implies
`-o json` instead of fighting with it. `-q` removes everything that is not
data — the trailing count, the `tip:` line and download progress — which is
what you want when the output is going somewhere other than a screen.

In `tsv` every value is a single cell: a price is written `19.99 USD`, exactly
as the table prints it, and anything genuinely structured (a list, a nested
object) is compacted to one line of JSON so a stray tab or newline cannot shift
the columns.

`auto` colour means "on when stdout is a terminal". `NO_COLOR` in the
environment (https://no-color.org) switches colour off even on a terminal;
`--color always` overrides it, because the more specific request wins.

## Commands at a glance

| You want | Command |
| --- | --- |
| the bundles on sale | `bundles list [CATEGORY ...]` |
| what one bundle contains | `bundles items BUNDLE` |
| one item inside that bundle | `bundles items BUNDLE NAME` |
| one bundle's own record | `bundles show BUNDLE` |
| this month's Choice games | `choices list` |
| one of this month's games | `choices show NAME` |
| a store page | `store list [PATH]` |
| a store search | `store search [QUERY]` |
| one store product | `store show PRODUCT` |
| what you own | `library list` |
| what a bundle gave you | `library list --from-bundle BUNDLE` |
| one item's keys and files | `library show ITEM [--reveal]` |
| one item's files on disk | `library download ITEM --to DIR` |
| your order history | `orders list` |
| one order's receipt | `orders show ORDER` |
| your profile or credit | `account`, `wallet` |
| sign in, inspect, sign out | `auth login`, `auth status`, `auth logout` |

Every noun has exactly one obvious spelling. Names are always positional
(`store show hades`, never `store --item hades`), and a name that does not
exist is reported with a pointer to the command that lists the real ones rather
than a bare `404`.

### `bundles list [CATEGORY ...]`

List the live bundle feeds. Categories: `games` (default), `books`, `software`,
`bundles`, `all`.

```bash
humblebundle bundles list
humblebundle bundles list books
humblebundle bundles list games books --limit 10
humblebundle bundles list books -o json --fields key,title,price,end_date
```

The positional arguments are **feed categories only**, so a bundle name is
rejected here by name (`invalid choice: 'survival-fittest'`, exit `2`) — argparse
knows the vocabulary and says so before any request is made. The name belongs to
`bundles show` (its own record) or `bundles items` (its contents), which is
exactly what the `tip:` line at the end of a listing suggests.

The table shows a `SLUG` column next to `KEY` whenever the two differ:

```console
$ humblebundle bundles list games --limit 2
KEY                                   TITLE                                              SLUG                PRICE      END_DATE
------------------------------------  -------------------------------------------------  ------------------  ---------  ----------
survivalfittest_bundle                Humble 15th Anniversary - Survival of the Fittest  survival-fittest    15.00 USD  2026-12-08
deckthehallswithdeckbuilders_bundle   Deck the Halls with Deckbuilders                   deck-the-halls-...  15.00 USD  2026-12-12

2 products
tip: bundles items survival-fittest shows what is inside it
```

Every name in this document may be a slug, the bundle's `KEY`, its title, a path
(`books/some-bundle`) or a full URL, so either column can be pasted straight
into the next command.

### `bundles items BUNDLE [NAME]`

List what is inside one bundle, or narrow it to a single item.

```bash
humblebundle bundles items survival-fittest                 # what is inside
humblebundle bundles items survival-fittest "Some Game"     # one item of it
humblebundle bundles items survival-fittest -o json --fields title,msrp
```

`NAME` matches case-insensitively against the key, the title and the slug, and
falls back to a substring match. A name that matches more than one item is an
error listing the candidates, because asking for one item should never quietly
return three.

### `bundles show BUNDLE`

Open one bundle's own record — its tiers, and everything the feed page carries
that a listing has no room for.

```bash
humblebundle bundles show survival-fittest
humblebundle bundles show survival-fittest -o json
```

### `choices list` and `choices show NAME`

Show this month's Humble Choice, or open one of its games.

```bash
humblebundle choices list
humblebundle choices show "Some Game"
humblebundle choices list -o json --fields title,price,developers
```

Humble publishes only the current month and serves no per-month pages, so there
is no `--month`/`--year` to ask for and the command does not pretend otherwise.
`choices show` takes a title, a game id or part of a title, and exits `4` with
the list of candidates when the name is ambiguous.

### `store list [PATH] [-s NAME]`

Browse one store page. `PATH` defaults to `store` and may also be a promotion or
category path (`store/page/summer-sale`) or a full URL.

| Option | Meaning |
| --- | --- |
| `-s`, `--section NAME` | keep a single section of the page, by key or title |

```bash
humblebundle store list
humblebundle store list store/page/summer-sale --limit 10
humblebundle store list --section featured-deals --fields key,title,price,discount_percent
```

An unknown section exits `4` with the list of available keys.

### `store search [QUERY] [OPTIONS]`

Search the store.

| Option | Meaning |
| --- | --- |
| `QUERY` | search text; omit it, or pass `''`, to browse everything |
| `--page N` | page number (default `1`) |
| `--per-page N` | results per page, `1`–`100` (default `25`) |
| `--sort ORDER` | `relevance` (default), `top-discounts`, `alphabetical`, `newest` |
| `--genre NAME` | restrict to a genre (repeatable) |
| `--platform NAME` | restrict to a platform (repeatable) |
| `--delivery NAME` | restrict to a delivery method (repeatable) |

```bash
humblebundle store search witcher
humblebundle store search witcher --sort top-discounts --genre rpg --per-page 50
humblebundle store search '' --platform windows -o json --fields title,price
```

Because browsing and searching are separate verbs, an option can never be
silently ignored for being in the wrong place: `--sort` on `store list` is a
usage error, not a flag that quietly does nothing.

### `store show PRODUCT [--birthdate DATE]`

Open one product: description, developers, genres, media, editions,
distributions, reviews and system requirements.

```bash
humblebundle store show cult-of-the-lamb
humblebundle store show cyberpunk-2077 -o json --fields title,price,developers,genres
humblebundle store show monster-hunter-wilds --birthdate 1990-01-01
```

Age-gated products are unlocked automatically with the client's default
birthdate; `--birthdate` overrides it for this call.

### `schema`

Print a JSON description of every model and field — intended for AI agents and
for code generation.

```bash
humblebundle schema
humblebundle schema --indent 0 > models.json
```

## Account commands

These read your own account, so they need a signed-in session (see
[`auth`](#auth)). Without one they exit `1` and say how to sign in — they never
report a parse error for a missing session.

### `account`

Show the profile behind the session, with the wallet balance attached.

```bash
humblebundle account
humblebundle account --json --fields email,country,email_verified
```

### `wallet`

Show the store credit balance.

```bash
humblebundle wallet
humblebundle wallet --json
```

### `library list [OPTIONS]`

List what you own, filtered and paged.

| Option | Meaning |
| --- | --- |
| `--query TEXT` | filter by title, server-side |
| `--sort ORDER` | `mostRecent` (default), `aToZ`, `zToA` — or the short forms `newest`, `a-z`, `z-a` |
| `--page N` | page number (default `1`) |
| `--per-page N` | items per page, `1`–`500` (default `100`) |
| `--hide-revealed` | hide items whose keys are already revealed |
| `--hide-expired` | hide items whose keys have expired |
| `--kind KIND` | `both` (default), `purchased` / `purchase`, or `bundle` / `bundles` |
| `--from-bundle BUNDLE` | only the items that came from this bundle |

A bundle purchase lists the products it contains as ordinary entries, each
naming the bundle in its `subtitle`, and a bundle you bought as a whole also
appears as an entry of its own. `--kind` chooses between those two kinds of
entry; `both` is the default, because a filter you did not ask for is a bug.
`all` and `none` are accepted as spellings of `both`, so `--kind none` is a way
to say "stop filtering" in a script that always passes the flag.

The two kinds come from two different places on the site: purchases are a
paginated, searchable server action, while the Bundles tab is rendered into the
library page and is neither paginated nor searchable. So `--kind bundle` returns
every bundle in one go (`--page` and `--query` still apply, but the site has only
one page of bundles and its own copy is matched by title locally), and the
default listing adds the bundles to page 1.

`--from-bundle BUNDLE` takes the bundle's name (or part of it), its key, or a
title the listing prints. It tries the site's own search first and then walks
the listing, comparing each entry's `subtitle` — which is what actually records
"this came from that bundle". An unknown name exits `4` with the bundle names
the listing knows about and a pointer to `library list --kind bundle`.

```bash
humblebundle library list
humblebundle library list --query soundtrack --sort aToZ
humblebundle library list --per-page 500 -o json --fields key,title,content_type

humblebundle library list --kind purchase --limit 20
humblebundle library list --kind bundle
humblebundle library list --from-bundle "Humble LEGO Built To Bundle"
```

### `library show ITEM [--reveal]`

Open one item: its keys, its download groups and its files. `ITEM` may be an id,
the item's library URL or the title `library list` prints.

| Option | Meaning |
| --- | --- |
| `--reveal` | print key material instead of `***` |
| `--platform NAME` | only this platform's download group (`windows`, `audio`, …) |

```bash
humblebundle library show 01234567-0000-4000-8000-000000000000
humblebundle library show "Project Winter Soundtrack" --platform audio
humblebundle library show 01234567-0000-4000-8000-000000000000 --reveal
```

Keys are masked by default and stay masked in `-o json`, whatever `--reveal`
says: `--reveal` only affects the human-readable output.

### `library download ITEM [--to DIR]`

List one item's signed download links, or save its files.

| Option | Meaning |
| --- | --- |
| `-t`, `--to DIR` | save the files here (omit it to only list the links) |
| `--platform NAME` | only this platform's files (`windows`, `audio`, …) |
| `--download-key KEY` | only this download group |
| `--file NAME` | only this file or format (repeatable, e.g. `--file ZIP`) |
| `--torrent` | save the `.torrent` files instead of the archives |
| `--overwrite` | replace files that are already in `DIR` |

```bash
humblebundle library download 01234567-0000-4000-8000-000000000000
humblebundle library download "Project Winter Soundtrack" --to ./music --file flac
humblebundle library download 01234567-0000-4000-8000-000000000000 --to ./music --overwrite
humblebundle library download 01234567-0000-4000-8000-000000000000 --torrent --to ./torrents
```

`--to` is the download destination, deliberately not spelled `-o`: `-o` is the
output format everywhere in this CLI, and one letter should not mean two things.

Without `--to` nothing is written: the output is the file names, sizes and the
signed URLs, which is what you want when you are going to fetch them yourself.
With `--to` the files are streamed to disk in 64 KiB chunks, so a 40 GB preload
never lands in memory; a name that would write outside `DIR` is refused, and the
summary reports how much was written and how many files were already there.

### `orders list [--sort ORDER] [--page N]` and `orders show ORDER`

List your order history, or open one order.

| Option | Meaning |
| --- | --- |
| `--sort ORDER` | `newest` (default), `oldest`, `total`, `status`, `number` |
| `--page N` | page number (default `1`) |

The site returns the history newest-first and accepts no sort parameter, so the
other orders are applied to the page locally.

`orders show ORDER` takes the order number the listing prints (with or without
the leading `#`) or the order's UUID, and adds the order's items, subtotal, tax
breakdown, charity and gratuity splits, payment state and date.

```bash
humblebundle orders list
humblebundle orders list --sort total -o json
humblebundle orders list --page 2

humblebundle orders show TEST000000000000
humblebundle orders show "#TEST000000000000" -o json
```

### `wishlist`

Reports that the Humble Store wishlist is switched off site-wide, and exits `1`
with `WishlistUnavailableError`. humblebundle.com replaced `/store/wishlist` with
a "Wishlist Will Be Back ASAP" placeholder and publishes no wishlist data, so
there is nothing to read.

### `auth`

Sign in for account pages and inspect the session. The auth commands never
accept a password or cookie on the command line (`argv` is visible to other
processes): use the `--*-stdin` flags or the interactive prompt.

```bash
humblebundle auth status --cookie-stdin
humblebundle auth login --email me@example.com --password-stdin
humblebundle auth login --email me@example.com --totp-stdin
humblebundle auth login --cookie-stdin --export -o json
humblebundle auth logout --cookie-stdin
```

* `status` — validate a session and report it. Sources the session from
  `--cookie-stdin`, or signs in again with `--email`/`--password-stdin`.
* `login` — establish a session. Use `--email`/`--password-stdin` for the
  password flow (wrong credentials raise `InvalidCredentialsError`, a missing
  one-time code raises `SecondFactorRequiredError`), or `--cookie-stdin` to use
  a cookie you already have.
* `logout` — revoke the session server-side.

`--totp-stdin` supplies whichever second factor the account asks for: a TOTP
code, a backup code, or an e-mailed code. A security key (WebAuthn) cannot be
driven from the shell; use `--cookie-stdin` for those accounts.

#### `--keep-alive` is the "just stay signed in" flag

A session has a lifespan the server owns, so a command that runs for a long time
can lose it. `--keep-alive` makes that the CLI's problem instead of yours:

```console
$ humblebundle auth login --email me@example.com --password-stdin --keep-alive
password  : ****
keeping the session alive until ctrl-c
email     : me@example.com
identity  : 8f14e45f-ceea-467a-9c1c-1b0a1a1f0a11
expires   : 2026-11-25T18:04:11Z
assurance : aal2
method    : password
cookies   : ory_session_...
staying signed in; press ctrl-c to stop
     valid  expires 2026-11-25T18:04:11Z
```

While the process runs, the session is re-established in the background just
before it expires, so a long import or a bot does not fail halfway through. It
works for a pasted cookie too. Library code gets the same behaviour from
`SessionManager(..., keep_alive=True)`.

Pressing ctrl-c ends the session — and that is the whole "storage" story: the
session lives in memory for the life of the process and nothing is written to
disk, so the next run of the command signs in again. To run several commands
against one sign-in, use [`session`](#session).

When Ory's session-extension endpoint (`PATCH /self-service/session`) is
unavailable, a background extension attempt is made once and then remembered as
unsupported; a lapsed session is renewed by signing in again.

Every auth command accepts `-o json`. `login --export` additionally prints a
`Cookie:` header (a **secret** — keep it out of logs and shell history). A failed
auth command exits `3` with a message on stderr, and `2` for argparse misuse;
a plain parse of the page data is not part of the flow.

The correct way to get `--cookie-stdin`'s value: sign in to humblebundle.com in
your browser, open DevTools → Application → Cookies → `https://auth.humblebundle.com`,
and copy the cookie whose name starts with `ory_session_`. Ory names it after its
project slug, so the name is **not** `ory_kratos_session`:

```console
$ # Ory Network: ory_session_<project-slug>
```

Paste the whole `name=value` line when you can — the name is part of what the
site validates, and a bare value makes the library probe its known names. That
value is what `login --export` writes, so you only need to do this once per
browser session.

```bash
# In your shell, export once:
read -rs secret   # paste the ory_session_...=... line, Enter
printf '%s\n' "$secret" | humblebundle auth status --cookie-stdin
```

### `session`

Sign in once, then run commands against that session until you quit. This is the
one-process answer to "stay signed in and keep asking for things" — the session
is held in memory, and nothing is written to disk.

```console
$ humblebundle session --email me@example.com --password-stdin
email     : me@example.com
identity  : 8f14e45f-ceea-467a-9c1c-1b0a1a1f0a11
expires   : 2026-11-25T18:04:11Z
assurance : aal2
method    : password
cookies   : ory_session_<project-slug>
every command works here except 'session' itself, and none needs sign-in flags
  a noun, then a verb: bundles, choices, store, library, orders, auth
  bundles list [games|books|...]                 (lists SLUG and KEY)
  bundles items survival-fittest [NAME]         (what is inside it)
  bundles show survival-fittest                 (one bundle's record)
  choices list | choices show NAME              (this month, or one game)
  store list [PATH] [--section X]               (a store page)
  store search QUERY [--sort ORDER] [--page 2]  (a store search)
  store show hades                              (one product's detail)
  library list [--query X] [--kind purchase]    (your purchases and bundles)
  library list --from-bundle BUNDLE             (what a bundle gave you)
  library show ITEM [--reveal]                  (its keys and files)
  library download ITEM --to DIR                (saves the files)
  orders list | orders show TEST000000000000    (history, or one order)
  account | wallet                              (profile and store credit)
  -o json|jsonl|tsv --fields a,b --limit N --raw work on all of them
  status [--json]   report the session
  login | renew     sign in again (asks for a fresh one-time code)
  logout            revoke the session server-side and leave
  schema | version | help | quit
humblebundle> bundles list games --limit 2
...
humblebundle> library list --from-bundle "Humble LEGO Built To Bundle" -o json
...
humblebundle> quit
```

**Everything the CLI can do is available at the prompt.** The only exceptions are
`session` itself (already inside one) and the sign-in flags on data commands
(`--email`, `--cookie-stdin`, …), which are unnecessary: the whole point is that
the session is already established.

| At the prompt | Same as | Notes |
| --- | --- | --- |
| `bundles`, `choices`, `store`, `library`, `orders`, `account`, `wallet`, `wishlist` | the top-level commands | run against the one session; the same nouns and verbs as the shell |
| `status [--json]` | `auth status` | re-validates, so it proves the session still works |
| `login`, `relogin`, `renew`, `signin` | `auth login` | re-runs the authenticator: use it when the session expired. Asks for a fresh one-time code; `--export` prints the `Cookie:` header |
| `logout`, `signout` | `auth logout` | revokes server-side, then leaves the prompt (there is no session left) |
| `schema [--indent N]` | `schema` | local, no network |
| `version` | `--version` | local |
| `help`, `?` | — | repeat the command list |
| `quit`, `exit`, ctrl-c, end-of-input | — | close the session |

* The session is established once, at start-up: if sign-in fails, the command
  exits `3` and runs nothing.
* Each data command reuses the same session, so the site is asked once rather
  than once per command.
* `-o json|jsonl|tsv`, `--fields`, `--limit`, `--raw` and `-v` all work as usual
  inside the prompt.
* The prompt accepts shell-style quoting, so `store search "cult of the lamb"`
  works as you would expect.
* A failed command (or a refused re-authentication) reports on stderr and
  returns to the prompt instead of ending the session. A successful `logout` is
  the one thing that ends it, because the session no longer exists.
* **Nothing a command does costs you the session.** A failed request, a wrong
  bundle name, an expired session or even a bug in one command is reported and
  the prompt stays. ctrl-c *at the prompt* leaves; ctrl-c *during a command*
  cancels only that command. A mistyped one-time code during `login` leaves the
  existing session exactly as it was.
* If the session really did expire, the message says so and points at `login`,
  which re-authenticates in place with the credentials you started with.
* Closing the prompt stops the background keep-alive thread and revokes nothing,
  so the site's session expires on its own.

Sign in with `--email`/`--password-stdin` (the password is read once and never
stored) or with `--cookie-stdin` when the account uses a security key. The
session always runs with keep-alive on, so it is renewed in the background just
before it expires.

## Output shapes

Table output uses `KEY`, `TITLE`, and whichever of `PRICE`, `MSRP`, `BASE_PRICE`,
`DISCOUNT_PERCENT`, `END_DATE`, `DEVELOPERS` have values, and ends with a product
count. `BASE_PRICE` only appears when at least one product is on sale and
`DISCOUNT_PERCENT` only when some discount is greater than zero; within those
columns a product that has no base price gets a blank cell rather than a
misleading `0`.

`--limit` applies after `--section`, so
`store list --section featured-deals --limit 5` returns five products.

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

`choices list -o json` returns the `HumbleChoice` object:

```json
{
  "month": "November",
  "year": 2026,
  "url": "https://www.humblebundle.com/membership",
  "games": { "game-id": { "title": "Game" } }
}
```

`store list -o json` returns the `Store` object and `store search -o json` the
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

With `--fields`, both shapes project the product records (including each
section's `products` list) and leave the metadata intact.

`show` on any catalogue command returns **one record**, unkeyed, so
`store show hades -o json` is the product object itself rather than a map. That
is the shape to feed to a model or a script: `--limit` has nothing to trim and
`--fields` projects the single record.

In the **table** format a record is a labelled list of `field  value` lines, one
per line, with details such as a library item's keys and files underneath it.
Long values are collapsed to a single line and shortened with `…` — a marketing
description arrives as HTML and would otherwise bury everything else — so
`--fields` is the way to read one in full.

`-o jsonl` and `-o tsv` describe the **records**, not the envelope, so they drop
that metadata and emit one line per record. For a single record both are still
one line (plus a header, for `tsv`), which is what makes them safe to append to
or concatenate.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | success (also for `--help`, `--version`, and no command) |
| `1` | the library raised something that fits no other code; message on stderr |
| `2` | invalid usage (argparse): unknown verb, unknown flag, missing argument |
| `3` | sign-in failed, or the session is not usable (`AuthenticationError`) |
| `4` | the record does not exist (`...NotFoundError`, an ambiguous name, a 404) |
| `5` | the request failed (`FetchError`: connection, timeout, HTTP 5xx) |

Scripts can branch on these without parsing text:

```bash
if ! humblebundle library show "$ITEM" -o json > item.json; then
  case $? in
    3) echo "sign in again" ;;
    4) echo "no such item" ;;
    5) echo "the site is unreachable" ;;
  esac
fi
```

(An auth failure is still a nonzero exit code rather than a JSON body: the exit
status is the signal, and `-o json` describes success.)

## Scripting tips

* `-o json` output is stable and safe to pipe into `jq` or an LLM tool call.
* `-o jsonl` streams: one object per line, so `jq -c` and `while read` work
  without buffering the whole page.
* `-o tsv --fields key,title` is what a spreadsheet wants.
* Use `--fields` to cut payload size (for example when feeding data to a model).
* Use `--limit` to keep request volume and output small.
* Use `-q` when the output is data rather than something a person reads: it
  drops the count, the `tip:` line and download progress.
* Prefer the Python API when you need many calls — the CLI creates a fresh client
  per invocation, and [`session`](#session) is the one-process middle ground.
