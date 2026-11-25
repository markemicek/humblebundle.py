"""Command line interface for :mod:`humblebundle`.

The CLI follows the grammar every widely used tool settles on: a **noun**, then
an optional **verb**, then the record it acts on. ``humblebundle bundles list``,
``humblebundle store show hades``, ``humblebundle library download ITEM --to
DIR``. Learning the grammar for one noun teaches it for all of them.

Output is for humans by default and for programs on request: ``-o json`` for a
stable payload, ``-o jsonl`` for one object per line, ``-o tsv`` for columns,
plus ``--fields`` to project and ``-q`` to drop counts and hints. ``NO_COLOR``
and ``--no-color`` are honoured. Exit codes distinguish usage (2), auth (3), not
found (4) and network (5) failures so scripts can branch without parsing text.

Examples:
    ``humblebundle bundles list games``
    ``humblebundle bundles items survival-fittest``
    ``humblebundle bundles show survival-fittest -o json``
    ``humblebundle choices show "Some Game"``
    ``humblebundle store list``
    ``humblebundle store list store/page/summer-sale --section featured-deals``
    ``humblebundle store show cult-of-the-lamb --json``
    ``humblebundle store search witcher --sort top-discounts --genre rpg``
    ``humblebundle library list --kind bundle``
    ``humblebundle library list --from-bundle "Humble LEGO Built To Bundle"``
    ``humblebundle library show ITEM --reveal``
    ``humblebundle library download ITEM --to ./music``
    ``humblebundle orders show TEST000000000000``
    ``humblebundle auth login --email me@example.com --password-stdin``
    ``humblebundle auth login --cookie-stdin --export``
    ``humblebundle auth status --cookie-stdin -o json``
    ``humblebundle session --email me@example.com``
    ``humblebundle schema``
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
import shlex
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from . import __version__
from ._auth import (
    CookieAuthenticator,
    KratosAuthenticator,
    SessionManager,
)
from .client import HumbleBundleClient
from .exceptions import (
    AuthenticationError,
    BundleNotFoundError,
    FetchError,
    HumbleBundleError,
    LibraryItemNotFoundError,
    OrderNotFoundError,
    PageDataError,
    StoreProductNotFoundError,
)
from .logger import configure_logging
from .models import (
    Account,
    Bundle,
    Category,
    DownloadFile,
    DownloadManifest,
    HumbleChoice,
    Library,
    LibraryItem,
    LibrarySort,
    Money,
    Order,
    OrderHistory,
    OrderSort,
    Product,
    ProductCollection,
    Store,
    StoreProduct,
    StoreSearch,
    Wallet,
    describe_models,
)
from .models import StoreSort as _StoreSort

__all__ = ["build_parser", "main"]

#: The feed categories ``bundles`` accepts as positional arguments.
_CATEGORY_CHOICES = [category.value for category in Category]

_MAX_CELL_WIDTH = 60

#: Size of the chunks a download is written in.
_DOWNLOAD_CHUNK = 1 << 16

#: How often ``auth login --keep-alive`` looks at the clock, in seconds.
_STAY_INTERVAL = 2.0

#: Fields that are interesting in a table, in display order.
_TABLE_FIELDS = (
    "key",
    "title",
    "slug",
    "price",
    "msrp",
    "base_price",
    "discount_percent",
    "end_date",
    "developers",
)

#: Columns used for the account collections, which have no price or slug.
_COLLECTION_TABLE_FIELDS: dict[type, tuple[str, ...]] = {
    LibraryItem: ("key", "title", "content_type", "product_keys", "files"),
    Order: ("key", "title", "created_at", "status", "items", "total"),
}

#: Fields that hold nested models and belong under a record, not beside it.
_LISTING_FIELDS = frozenset({"product_keys", "downloads", "files", "items", "taxes", "donations"})

#: Models printed as a labelled record rather than as a one-row table.
_RECORD_TYPES = (Wallet, Account, LibraryItem, Order)

#: Extra conditions for columns that should only appear when they add meaning.
_TABLE_CONDITIONS: dict[str, Any] = {
    "base_price": lambda product: getattr(product, "on_sale", None) is True,
    "discount_percent": lambda product: (getattr(product, "discount_percent", None) or 0) > 0,
}


def _positive_int(text: str) -> int:
    """Parse a page number, rejecting the values the site cannot answer."""
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {text}")
    return value


def _library_page_size(text: str) -> int:
    """Parse ``--per-page`` for the library, which the site caps at 500."""
    value = int(text)
    if not 1 <= value <= 500:
        raise argparse.ArgumentTypeError(f"must be between 1 and 500, got {text}")
    return value


def _store_page_size(text: str) -> int:
    """Parse ``--per-page`` for a store search, which the site caps at 100."""
    value = int(text)
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError(f"must be between 1 and 100, got {text}")
    return value


def _store_sort(text: str) -> str:
    """Validate a store sort order, so a typo fails before any request."""
    try:
        return _StoreSort.coerce(text).value
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _library_sort(text: str) -> str:
    """Validate a library sort order, so a typo fails before any request."""
    try:
        return LibrarySort.coerce(text).value
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _order_sort(text: str) -> str:
    """Validate an order sort order, so a typo fails before any request."""
    try:
        return OrderSort.coerce(text).value
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


#: Output formats accepted by ``-o/--output``.
_OUTPUT_FORMATS = ("table", "json", "jsonl", "tsv")

#: Exit codes. ``2`` is argparse's own usage code, so it is never produced here.
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NOT_FOUND = 4
EXIT_NETWORK = 5

#: ANSI codes used by :func:`_style`.
_BOLD = "1"
_DIM = "2"

#: Whether ANSI styling is on. Set once, by :func:`_configure`.
_color = False

#: Whether decoration (counts, tips, progress) is suppressed.
_quiet = False


def _style(text: str, code: str) -> str:
    """Wrap ``text`` in an ANSI style, or return it untouched when colour is off."""
    if not _color or not text:
        return text
    return f"\x1b[{code}m{text}\x1b[0m"


def _add_global_options(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    """Add the options every command accepts.

    They are declared once, here, and inherited by the root parser, every noun
    and every verb, which is what makes ``-o json`` mean the same in any
    position. ``suppress`` is used for the inherited copies: without
    :data:`argparse.SUPPRESS` an absent option on a sub-parser would overwrite
    the value its parent had already parsed.

    Args:
        parser: The parser to add the options to.
        suppress: Give each option an ``argparse.SUPPRESS`` default, so an
            absent option leaves an already-parsed value alone.
    """

    def default(value: Any) -> Any:
        return argparse.SUPPRESS if suppress else value

    output = parser.add_argument_group("output")
    output.add_argument(
        "-o",
        "--output",
        choices=_OUTPUT_FORMATS,
        default=default("table"),
        metavar="FORMAT",
        help="output format: table (default), json, jsonl, tsv",
    )
    output.add_argument(
        "--json",
        action="store_const",
        const="json",
        dest="output",
        default=argparse.SUPPRESS,
        help="shorthand for '-o json'",
    )
    output.add_argument(
        "--fields",
        metavar="LIST",
        default=default(None),
        help="comma-separated fields to keep, e.g. key,title,price",
    )
    output.add_argument(
        "--limit",
        type=_positive_int,
        metavar="N",
        default=default(None),
        help="print at most N records",
    )
    output.add_argument(
        "--raw",
        action="store_true",
        default=default(False),
        help="keep the untouched source payload (implies '-o json')",
    )
    output.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        default=default(False),
        help="data only: no counts, hints or progress",
    )
    output.add_argument(
        "--color",
        choices=("auto", "always", "never"),
        default=default("auto"),
        help="colourise the human-readable output (default: auto)",
    )
    output.add_argument(
        "--no-color",
        action="store_const",
        const="never",
        dest="color",
        default=argparse.SUPPRESS,
        help="never colourise the output",
    )

    signin = parser.add_argument_group("sign-in (all optional)")
    signin.add_argument(
        "--email",
        metavar="ADDRESS",
        default=default(None),
        help="sign in with this account for this command",
    )
    signin.add_argument(
        "--password-stdin",
        action="store_true",
        default=default(False),
        help="read the password from stdin instead of prompting",
    )
    signin.add_argument(
        "--totp-stdin",
        action="store_true",
        default=default(False),
        help="read a one-time code from stdin when the account uses 2FA",
    )
    signin.add_argument(
        "--cookie-stdin",
        action="store_true",
        default=default(False),
        help="use a session cookie you already have instead of signing in",
    )
    signin.add_argument(
        "--keep-alive",
        action="store_true",
        default=default(False),
        help="re-open the session in the background just before it expires",
    )

    general = parser.add_argument_group("general")
    general.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=default(0),
        help="log to stderr; repeat for DEBUG",
    )
    general.add_argument(
        "--timeout",
        type=float,
        default=default(30.0),
        metavar="SECONDS",
        help="HTTP timeout in seconds (default: 30)",
    )


def _common_parent() -> argparse.ArgumentParser:
    """Return the parent parser carrying the global options.

    The same parent is attached to every noun, verb and action parser, which is
    what makes ``humblebundle -o json store search foo`` and
    ``humblebundle store search foo -o json`` mean the same thing.

    Returns:
        A parser with ``add_help=False`` that only contributes options.
    """
    parent = argparse.ArgumentParser(add_help=False)
    _add_global_options(parent, suppress=True)
    return parent


def _verb_parsers(noun: argparse.ArgumentParser) -> Any:
    """Add the ``VERB`` level to a noun parser.

    Args:
        noun: The noun parser to extend.

    Returns:
        The action that registers that noun's verbs.
    """
    return noun.add_subparsers(dest="verb", metavar="VERB", title="verbs")


def _add_bundles(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``bundles`` noun: list the feeds, show one, or list its contents."""
    noun = subparsers.add_parser(
        "bundles",
        help="list the live bundle feeds, open one bundle, or list its contents",
        parents=[common],
    )
    verbs = _verb_parsers(noun)

    listing = verbs.add_parser("list", help="list the live bundle feeds", parents=[common])
    listing.add_argument(
        "categories",
        nargs="*",
        choices=_CATEGORY_CHOICES,
        metavar="CATEGORY",
        help="feed to read: games (default), books, software, bundles, all",
    )

    show = verbs.add_parser("show", help="open one bundle, with its tiers", parents=[common])
    show.add_argument("bundle", metavar="BUNDLE", help="slug, key, title, path or URL")

    contents = verbs.add_parser("items", help="list what is inside one bundle", parents=[common])
    contents.add_argument("bundle", metavar="BUNDLE", help="slug, key, title, path or URL")
    contents.add_argument("item", nargs="?", metavar="NAME", help="only this one item")
    return noun


def _add_choices(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``choices`` noun: this month's Humble Choice games."""
    noun = subparsers.add_parser(
        "choices",
        help="this month's Humble Choice games",
        description=(
            "Humble publishes only the current month, so there is no month to "
            "choose: 'list' shows every game and 'show' opens one of them."
        ),
        parents=[common],
    )
    verbs = _verb_parsers(noun)
    verbs.add_parser("list", help="list this month's games", parents=[common])
    show = verbs.add_parser("show", help="open one of this month's games", parents=[common])
    show.add_argument("game", metavar="NAME", help="title, key, or part of a title")
    return noun


def _add_store(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``store`` noun: browse a page, search, or open one product."""
    noun = subparsers.add_parser(
        "store",
        help="browse the Humble Store, search it, or open one product",
        parents=[common],
    )
    verbs = _verb_parsers(noun)

    listing = verbs.add_parser("list", help="list the products of a store page", parents=[common])
    listing.add_argument(
        "path",
        nargs="?",
        default="store",
        metavar="PATH",
        help="store, store/page/<slug>, or a full URL (default: store)",
    )
    listing.add_argument(
        "-s",
        "--section",
        metavar="NAME",
        help="only this section, by key or title (e.g. featured-deals)",
    )

    search = verbs.add_parser("search", help="search the Humble Store", parents=[common])
    search.add_argument(
        "query",
        nargs="?",
        default="",
        metavar="QUERY",
        help="search text; omit it, or pass '', to browse everything",
    )
    search.add_argument(
        "--page", type=_positive_int, default=1, metavar="N", help="page number (default: 1)"
    )
    search.add_argument(
        "--per-page",
        type=_store_page_size,
        default=25,
        metavar="N",
        help="results per page, 1-100 (default: 25)",
    )
    search.add_argument(
        "--sort",
        type=_store_sort,
        metavar="ORDER",
        help="relevance (default), top-discounts, alphabetical, newest",
    )
    search.add_argument(
        "--genre",
        action="append",
        dest="genres",
        metavar="NAME",
        help="restrict to a genre (repeatable, e.g. --genre rpg)",
    )
    search.add_argument(
        "--platform",
        action="append",
        dest="platforms",
        metavar="NAME",
        help="restrict to a platform (repeatable, e.g. --platform windows)",
    )
    search.add_argument(
        "--delivery",
        action="append",
        dest="delivery_methods",
        metavar="NAME",
        help="restrict to a delivery method (repeatable, e.g. --delivery steam)",
    )

    show = verbs.add_parser("show", help="open one store product", parents=[common])
    show.add_argument("product", metavar="PRODUCT", help="slug, path or URL")
    show.add_argument(
        "--birthdate",
        metavar="YYYY-MM-DD",
        help="answer the age gate with this birthdate instead of the client default",
    )
    return noun


def _add_library(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``library`` noun: list what you own, open one item, or download it."""
    noun = subparsers.add_parser(
        "library",
        help="list what you own, open one item, or download one item",
        parents=[common],
    )
    verbs = _verb_parsers(noun)

    listing = verbs.add_parser("list", help="list what you own", parents=[common])
    listing.add_argument(
        "--query", default="", metavar="TEXT", help="only items matching this text"
    )
    listing.add_argument(
        "--sort",
        type=_library_sort,
        metavar="ORDER",
        help="mostRecent (default), aToZ, zToA",
    )
    listing.add_argument(
        "--page", type=_positive_int, default=1, metavar="N", help="page number (default: 1)"
    )
    listing.add_argument(
        "--per-page",
        type=_library_page_size,
        default=100,
        metavar="N",
        help="items per page, 1-500 (default: 100)",
    )
    listing.add_argument(
        "--hide-revealed",
        action="store_true",
        help="leave out items whose keys you have already revealed",
    )
    listing.add_argument(
        "--hide-expired",
        action="store_true",
        help="leave out expired items",
    )
    listing.add_argument(
        "--kind",
        choices=("all", "purchase", "bundle"),
        default="all",
        help="only individual purchases, or only bundle entries (default: all)",
    )
    listing.add_argument(
        "--from-bundle",
        metavar="BUNDLE",
        help="only the items that came from this bundle (name, key or part of a name)",
    )

    show = verbs.add_parser("show", help="open one item: its keys and its files", parents=[common])
    show.add_argument(
        "item", metavar="ITEM", help="item id, library URL, or the title 'list' prints"
    )
    show.add_argument("--reveal", action="store_true", help="print key material instead of ***")
    show.add_argument(
        "--platform",
        metavar="NAME",
        help="only this platform's download group (e.g. windows, audio)",
    )

    fetch = verbs.add_parser(
        "download",
        help="list one item's signed links, or save its files",
        parents=[common],
    )
    fetch.add_argument(
        "item", metavar="ITEM", help="item id, library URL, or the title 'list' prints"
    )
    fetch.add_argument(
        "-t",
        "--to",
        metavar="DIR",
        help="save the files in this directory (omit it to only list the links)",
    )
    fetch.add_argument(
        "--platform",
        metavar="NAME",
        help="only this platform's files (e.g. windows, audio)",
    )
    fetch.add_argument("--download-key", metavar="KEY", help="only this download group, by key")
    fetch.add_argument(
        "--file",
        action="append",
        dest="files",
        metavar="NAME",
        help="only this file or format, by name (repeatable, e.g. --file ZIP)",
    )
    fetch.add_argument(
        "--torrent",
        action="store_true",
        help="save the .torrent files instead of the archives",
    )
    fetch.add_argument(
        "--overwrite",
        action="store_true",
        help="replace files that are already in the destination directory",
    )
    return noun


def _add_orders(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``orders`` noun: the order history, or one receipt."""
    noun = subparsers.add_parser(
        "orders",
        help="your order history, or one order",
        parents=[common],
    )
    verbs = _verb_parsers(noun)

    listing = verbs.add_parser("list", help="list your order history", parents=[common])
    listing.add_argument(
        "--sort",
        type=_order_sort,
        metavar="ORDER",
        help="newest (default), oldest, total, status, number",
    )
    listing.add_argument(
        "--page", type=_positive_int, default=1, metavar="N", help="page number (default: 1)"
    )

    show = verbs.add_parser("show", help="open one order and its totals", parents=[common])
    show.add_argument(
        "order",
        metavar="ORDER",
        help="order number (with or without a leading #) or the order's UUID",
    )
    return noun


def _add_auth(subparsers: Any, common: argparse.ArgumentParser) -> argparse.ArgumentParser:
    """Add the ``auth`` noun: sign in, report the session, or revoke it."""
    noun = subparsers.add_parser(
        "auth",
        help="sign in with an e-mail address or a session cookie, and inspect the session",
        parents=[common],
    )
    verbs = _verb_parsers(noun)

    login = verbs.add_parser("login", help="sign in and report the session", parents=[common])
    login.add_argument(
        "--export",
        action="store_true",
        help="also print a Cookie header (a secret: keep it out of logs)",
    )

    verbs.add_parser("status", help="validate the supplied session and report it", parents=[common])
    verbs.add_parser("logout", help="revoke the supplied session server-side", parents=[common])
    return noun


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the ``humblebundle`` command.

    The grammar is ``humblebundle [OPTIONS] NOUN VERB [ARGS]``, the shape used by
    ``gh``, ``kubectl`` and ``docker``. A noun with more than one action requires
    a verb; a noun with a single action (``account``, ``wallet``, ``wishlist``)
    is used on its own.

    Returns:
        A configured :class:`argparse.ArgumentParser`.
    """
    common = _common_parent()

    parser = argparse.ArgumentParser(
        prog="humblebundle",
        description="Query humblebundle.com from the command line.",
        epilog=(
            "Run 'humblebundle NOUN' to list that noun's verbs, or "
            "'humblebundle NOUN VERB --help' for one command's options."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="print the version and exit",
    )
    _add_global_options(parser)

    nouns = parser.add_subparsers(dest="noun", metavar="NOUN", title="commands")
    parsers = {
        "bundles": _add_bundles(nouns, common),
        "choices": _add_choices(nouns, common),
        "store": _add_store(nouns, common),
        "library": _add_library(nouns, common),
        "orders": _add_orders(nouns, common),
        "auth": _add_auth(nouns, common),
    }

    for name, summary in (
        ("account", "show the signed-in account's profile and wallet balance"),
        ("wallet", "show the account's store credit"),
        ("wishlist", "show your store wishlist (unavailable on humblebundle.com)"),
    ):
        parsers[name] = nouns.add_parser(name, help=summary, parents=[common])

    parsers["session"] = nouns.add_parser(
        "session",
        help="sign in once, then run commands against that session until you quit",
        description=(
            "Sign in once and keep the session in memory, then run any command "
            "against it. Nothing is written to disk; the session lives until you "
            "type quit or press ctrl-c."
        ),
        parents=[common],
    )

    schema = nouns.add_parser(
        "schema",
        help="print a machine-readable description of the models (for AI agents)",
    )
    schema.add_argument("--indent", type=int, default=2, metavar="N", help="JSON indentation")
    parsers["schema"] = schema

    parser.set_defaults(_noun_parsers=parsers)
    return parser


def _client_auth(
    args: argparse.Namespace, *, keep_alive: bool | None = None
) -> SessionManager | None:
    """Build the session manager the sign-in options ask for, if any.

    No sign-in option means no manager, so every command still works signed out
    against the public pages.

    Args:
        args: Parsed arguments carrying the shared sign-in options.
        keep_alive: Force the keep-alive behaviour on or off. ``None`` uses
            ``--keep-alive``.

    Returns:
        A manager, or ``None`` when no credentials were supplied.
    """
    if not getattr(args, "email", None) and not getattr(args, "cookie_stdin", False):
        return None
    staying = bool(getattr(args, "keep_alive", False)) if keep_alive is None else keep_alive
    return SessionManager(_build_authenticator(args), keep_alive=staying)


def _build_client(args: argparse.Namespace) -> HumbleBundleClient:
    """Create the client used by a command (overridable in tests)."""
    return HumbleBundleClient(timeout=args.timeout, auth=_client_auth(args))


class _LookupFailure(HumbleBundleError):
    """A name matched no record, or matched more than one."""


def _dispatch(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Run the ``(noun, verb)`` a parsed command line selected.

    Args:
        args: Parsed arguments, carrying ``noun`` and (when the noun has verbs)
            ``verb``.
        client: The client to run against.

    Returns:
        Whatever the handler produced: a collection, one record, or a
        :class:`~humblebundle.DownloadManifest`.

    Raises:
        _LookupFailure: When the noun and verb pair is not a command.
    """
    handler = _HANDLERS.get((args.noun, getattr(args, "verb", None) or ""))
    if handler is None:
        raise _LookupFailure(f"unknown command {args.noun!r}")
    return handler(args, client)


def _bundles_list(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``bundles list``: the live feeds."""
    return client.bundles(args.categories or None)


def _bundles_show(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``bundles show``: one bundle, keyed like any other collection."""
    bundle = _open_bundle(client, args.bundle)
    return ProductCollection({bundle.key: bundle})


def _bundles_items(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``bundles items``: a bundle's contents, optionally narrowed to one."""
    products = _open_items(client, args.bundle)
    return _match_one(products, args.item, noun="bundle item") if args.item else products


def _choices_list(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``choices list``: this month's games."""
    return client.choices()


def _choices_show(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``choices show``: one of this month's games."""
    return _match_one(client.choices(), args.game, noun="Humble Choice game")


def _store_list(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``store list``: one store page, optionally a single section."""
    store = client.store(args.path)
    if not args.section:
        return store

    section = store.section(args.section)
    if section is None:
        known = ", ".join(item.key for item in store.sections) or "none"
        raise _LookupFailure(
            f"no section {args.section!r} on {store.url}; available sections: {known}"
        )
    return replace(
        store,
        sections=(section,),
        products=ProductCollection({product.key: product for product in section.products}),
    )


def _store_search(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``store search``: a full-text store search."""
    return client.store_search(
        args.query or "",
        page=args.page,
        per_page=args.per_page,
        sort=args.sort,
        genres=args.genres,
        platforms=args.platforms,
        delivery_methods=args.delivery_methods,
    )


def _store_show(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``store show``: one product, with its full detail."""
    return client.store_product(args.product, birthdate=args.birthdate)


def _library_list(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``library list``: what you own, filtered and paged."""
    library = client.library(
        page=args.page,
        per_page=args.per_page,
        sort=args.sort,
        query=args.query or "",
        hide_revealed=args.hide_revealed,
        hide_expired=args.hide_expired,
    )
    if args.from_bundle:
        library = _library_members(
            client,
            library,
            args.from_bundle,
            sort=args.sort,
            hide_revealed=args.hide_revealed,
            hide_expired=args.hide_expired,
        )
    return _select_kind(library, kind=args.kind)


def _library_show(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``library show``: one item, with its keys and files."""
    item = client.library_item(args.item)
    return _filter_platform(item, args.platform) if args.platform else item


def _library_download(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``library download``: one item's signed links."""
    return client.download_manifest(
        args.item,
        download_key=args.download_key,
        platform=args.platform,
    )


def _orders_list(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``orders list``: the order history."""
    return client.orders(args.sort, page=args.page)


def _orders_show(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``orders show``: one order and its totals."""
    return client.order(args.order)


def _account(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``account``: the profile behind the session."""
    return client.account()


def _wallet(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``wallet``: the store credit balance."""
    return client.wallet()


def _wishlist(args: argparse.Namespace, client: HumbleBundleClient) -> Any:
    """Serve ``wishlist``: always raises, because the site retired the page."""
    client.wishlist()  # always raises; see WishlistUnavailableError
    raise _LookupFailure("the wishlist is unavailable")  # pragma: no cover - unreachable


#: ``(noun, verb)`` to handler. A noun with no verbs uses ``""``.
_HANDLERS: dict[tuple[str, str], Any] = {
    ("bundles", "list"): _bundles_list,
    ("bundles", "show"): _bundles_show,
    ("bundles", "items"): _bundles_items,
    ("choices", "list"): _choices_list,
    ("choices", "show"): _choices_show,
    ("store", "list"): _store_list,
    ("store", "search"): _store_search,
    ("store", "show"): _store_show,
    ("library", "list"): _library_list,
    ("library", "show"): _library_show,
    ("library", "download"): _library_download,
    ("orders", "list"): _orders_list,
    ("orders", "show"): _orders_show,
    ("account", ""): _account,
    ("wallet", ""): _wallet,
    ("wishlist", ""): _wishlist,
}

#: Nouns that must be followed by a verb; every other noun acts on its own.
_VERB_NOUNS = frozenset({"bundles", "choices", "store", "library", "orders", "auth"})

#: Nouns whose handlers need a signed-in session.
_SESSION_NOUNS = frozenset({"account", "wallet", "library", "orders", "wishlist"})


#: Pages of the library ``--from-bundle`` is willing to walk.
_MAX_BUNDLE_PAGES = 10

#: Page size used while walking the library for a bundle's members.
_BUNDLE_PAGE_SIZE = 500


def _library_members(
    client: HumbleBundleClient,
    library: Any,
    bundle: str,
    *,
    sort: str | None,
    hide_revealed: bool = False,
    hide_expired: bool = False,
) -> Any:
    """Return the entries of ``library`` that came from ``bundle``.

    A bundle purchase lists its products as separate entries, each naming the
    bundle in :attr:`LibraryItem.subtitle`, so membership is a name match
    against that label. The site's own ``query`` only searches titles, so this
    tries the query first and then walks the library, one page at a time.
    """
    labels = _bundle_labels(library, bundle)

    searched = client.library(query=bundle, per_page=_BUNDLE_PAGE_SIZE, sort=sort)
    members = _members_of(searched, labels)
    if members:
        return _with_entries(searched, members)

    per_page = library.per_page or _BUNDLE_PAGE_SIZE
    query = library.query
    page = library
    walked = 1
    while True:
        members = _members_of(page, labels)
        if members or walked >= _MAX_BUNDLE_PAGES or page.page >= (page.pages or 1):
            break
        page = client.library(
            page=page.page + 1,
            per_page=per_page,
            sort=sort,
            query=query,
            hide_revealed=hide_revealed,
            hide_expired=hide_expired,
        )
        walked += 1

    if not members:
        known = sorted({item.subtitle for item in library.values() if item.subtitle})
        listing = ", ".join(known[:10]) or "none on this page"
        raise _LookupFailure(
            f"no library item came from {bundle!r}; bundle names here: {listing}. "
            "Run 'library list --kind bundle' to list bundle entries, or "
            "'library list' to see every item."
        )
    return _with_entries(page, members)


def _bundle_labels(library: Any, bundle: str) -> tuple[str, ...]:
    """Return the labels a bundle's members carry, most specific first.

    A bundle entry in the library names itself, and its members use that name as
    their subtitle, so the entry's title is added to the label the user typed.
    """
    wanted = bundle.strip().casefold()
    labels = [wanted]
    for item in library.values():
        if not item.is_bundle:
            continue
        title = (item.title or "").casefold()
        matches = title and (wanted in title or (item.key or "").casefold() == wanted)
        if matches and title not in labels:
            labels.append(title)
    return tuple(labels)


def _members_of(library: Any, labels: tuple[str, ...]) -> dict[str, Any]:
    """Return the entries whose subtitle names one of ``labels``."""
    members: dict[str, Any] = {}
    for key, item in library.items():
        subtitle = (item.subtitle or "").casefold()
        if subtitle and any(label in subtitle for label in labels):
            members[key] = item
    return members


def _with_entries(library: Any, entries: Mapping[str, Any]) -> Any:
    """Return ``library`` with only ``entries``, keeping its page metadata."""
    return replace(
        library,
        entries=ProductCollection(dict(entries)),
        total=len(entries),
    )


def _select_kind(products: Any, *, kind: str) -> Any:
    """Apply ``--kind`` to a ``Library`` listing.

    A bundle purchase lists the bundle itself and each of its products as
    ordinary entries, so ``--kind`` answers "only my purchases" or "only my
    bundles". ``all`` (the default) leaves the listing alone.
    """
    if kind == "all" or not isinstance(products, Library):
        return products
    wanted = kind == "bundle"
    return _with_entries(
        products, {key: item for key, item in products.items() if item.is_bundle is wanted}
    )


def _match_one(products: Mapping[str, Any], name: str, *, noun: str) -> Any:
    """Narrow a collection to the single entry called ``name``.

    Matching is case-insensitive and tries the key, the title and the slug
    before falling back to a substring match. More than one hit is an error
    that lists them, because ``show`` promises one record, not a filter.
    """
    wanted = name.strip().casefold()

    def labels(product: Any) -> set[str]:
        return {
            str(candidate).casefold()
            for candidate in (
                product.key,
                product.title,
                getattr(product, "slug", None),
            )
            if candidate
        }

    rows = list(products.values())
    exact = [product for product in rows if wanted in labels(product)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise _LookupFailure(
            f"{name!r} matches {len(exact)} {noun}s: {', '.join(product.key for product in exact)}"
        )

    partial = [
        product
        for product in rows
        if wanted in (product.title or "").casefold() or wanted in product.key.casefold()
    ]
    if len(partial) == 1:
        return partial[0]
    if partial:
        known = ", ".join(f"{product.key} ({product.title})" for product in partial[:10])
        raise _LookupFailure(f"{name!r} matches {len(partial)} {noun}s: {known}")

    known = ", ".join(product.key for product in rows[:10]) or "none"
    raise _LookupFailure(f"no {noun} matched {name!r}; known: {known}")


def _filter_platform(item: LibraryItem, platform: str) -> LibraryItem:
    """Keep only the downloads of ``item`` that belong to ``platform``."""
    wanted = platform.strip().casefold()
    kept = tuple(
        group
        for group in item.downloads
        if wanted in {(group.platform or "").casefold(), (group.key or "").casefold()}
        or wanted in (group.title or "").casefold()
    )
    if not kept:
        known = (
            ", ".join(sorted({group.platform or group.key for group in item.downloads})) or "none"
        )
        raise HumbleBundleError(
            f"{(item.title or item.key)!r} has no {platform!r} download; available: {known}"
        )
    return replace(item, downloads=kept)


def _format_size(size: int) -> str:
    """Format a byte count for humans."""
    units = ("bytes", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:,.0f} {unit}" if unit == "bytes" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{size:,} bytes"


def _selected_files(manifest: DownloadManifest, args: argparse.Namespace) -> list[DownloadFile]:
    """Apply the ``--file`` and ``--torrent`` options to a manifest's files."""
    wanted = {name.strip().casefold() for name in (getattr(args, "files", None) or [])}
    torrent = bool(getattr(args, "torrent", False))

    chosen: list[DownloadFile] = []
    for entry in manifest.files:
        if wanted:
            names = {(entry.filename or "").casefold(), (entry.name or "").casefold()}
            if not any(name and name in wanted for name in names):
                continue
        if torrent and not entry.torrent_url:
            continue
        chosen.append(entry)

    if wanted and not chosen:
        known = ", ".join(sorted({entry.filename or entry.name or "?" for entry in manifest.files}))
        raise HumbleBundleError(f"no file matched --file; available: {known}")
    if torrent and not chosen:
        raise HumbleBundleError("this item publishes no .torrent files")
    return chosen


def _safe_path(root: Path, name: str) -> Path:
    """Join ``name`` onto ``root``, refusing names that escape it."""
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise HumbleBundleError(
            f"refusing to write {name!r}: humblebundle.com returned an unsafe file name"
        )
    return root / relative


def _download_to(url: str, path: Path, *, session: Any, overwrite: bool) -> tuple[int, bool]:
    """Stream ``url`` into ``path``.

    Returns:
        The number of bytes on disk, and whether this call wrote the file (it
        does not when the file already exists and ``overwrite`` is false).
    """
    if path.exists() and not overwrite:
        return path.stat().st_size, False

    path.parent.mkdir(parents=True, exist_ok=True)
    response = session.get(url, stream=True, timeout=60)
    try:
        if response.status_code >= 400:
            raise FetchError(
                f"HTTP {response.status_code} while downloading {path.name}",
                url=url,
                status_code=response.status_code,
            )
        written = 0
        with path.open("wb") as handle:
            for chunk in response.iter_content(_DOWNLOAD_CHUNK):
                if chunk:
                    handle.write(chunk)
                    written += len(chunk)
    finally:
        response.close()
    return written, True


def _save_downloads(products: Any, args: argparse.Namespace, client: HumbleBundleClient) -> None:
    """Write the files of a download manifest when ``--to`` was given."""
    if not isinstance(products, DownloadManifest):
        return
    out = getattr(args, "to", None)
    if not out:
        return

    chosen = _selected_files(products, args)
    root = Path(out).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    session = client.session
    if session is None:
        session = requests.Session()

    overwrite = bool(getattr(args, "overwrite", False))
    torrent = bool(getattr(args, "torrent", False))
    saved = 0
    skipped = 0
    total = 0
    for entry in chosen:
        url = entry.torrent_url if torrent else entry.url
        if not url:
            raise HumbleBundleError(f"no download link for {entry.filename or entry.name}")
        path = _safe_path(root, entry.filename or entry.name or "download")

        if not _quiet:
            _progress(f"get     {path.name} ... ")
        written, replaced = _download_to(url, path, session=session, overwrite=overwrite)
        if not replaced:
            skipped += 1
            if not _quiet:
                _write("already there")
            continue
        saved += 1
        total += written
        if not _quiet:
            _write(_format_size(written))

    if not saved and not skipped:
        _write("nothing to save")
        return

    summary = [f"saved {saved} {'file' if saved == 1 else 'files'} to {root}"]
    if total:
        summary.append(_format_size(total))
    if skipped:
        summary.append(f"{skipped} already there (--overwrite replaces them)")
    _write("\n" + ", ".join(summary))


def _bundle_name_tip(name: str, exc: HumbleBundleError) -> str | None:
    """Turn a failed bundle lookup into an explanation of the right name.

    The catalogue prints a key (``survivalfittest_bundle``) next to a slug
    (``survival-fittest``); when neither worked, the useful part is telling the
    user where to look rather than quoting a 404 URL.
    """
    if isinstance(exc, FetchError) and exc.status_code != 404:
        return None
    if not isinstance(exc, (FetchError, BundleNotFoundError, PageDataError)):
        return None
    return (
        f"{exc}\n"
        f"tip: {name!r} is not a live bundle. Run 'bundles list' (or "
        f"'bundles list books') and use the name in the SLUG column, or a KEY."
    )


def _with_tip(exc: HumbleBundleError, tip: str) -> HumbleBundleError:
    """Rebuild ``exc`` around ``tip``, keeping its class.

    The class is what tells :func:`_exit_code` whether the record was missing or
    the network failed, so a message must never be added at the cost of it.
    """
    if isinstance(exc, FetchError):
        return type(exc)(tip, url=exc.url, status_code=exc.status_code)
    return type(exc)(tip)


def _open_bundle(client: HumbleBundleClient, name: str) -> Bundle:
    """Fetch one bundle, explaining a wrong name instead of just failing."""
    try:
        return client.bundle(name)
    except HumbleBundleError as exc:
        tip = _bundle_name_tip(name, exc)
        if tip is None:
            raise
        raise _with_tip(exc, tip) from exc


def _open_items(client: HumbleBundleClient, name: str) -> Mapping[str, Any]:
    """Fetch a bundle's contents, explaining a wrong name instead of failing."""
    try:
        return client.items(name)
    except HumbleBundleError as exc:
        tip = _bundle_name_tip(name, exc)
        if tip is None:
            raise
        raise _with_tip(exc, tip) from exc


def _limit(products: Any, limit: int | None) -> Any:
    """Return at most ``limit`` products, preserving type where possible."""
    if not limit or limit <= 0 or isinstance(products, (Product, _RECORD_TYPES)):
        return products
    if isinstance(products, DownloadManifest):
        return replace(products, files=tuple(products.files[:limit]))
    if len(products) <= limit:
        return products

    selected = dict(list(products.items())[:limit])
    if isinstance(products, HumbleChoice):
        return HumbleChoice(
            month=products.month,
            year=products.year,
            url=products.url,
            games=selected,
            raw=products.raw,
        )
    if isinstance(products, (Store, StoreSearch)):
        return replace(products, products=ProductCollection(selected))
    if isinstance(products, Library):
        return replace(products, entries=ProductCollection(selected))
    if isinstance(products, OrderHistory):
        return replace(products, orders=ProductCollection(selected))
    return ProductCollection(selected)


def _parse_fields(raw: str | None) -> list[str] | None:
    """Split a ``--fields`` value into a list of field names."""
    if not raw:
        return None
    return [field.strip() for field in raw.split(",") if field.strip()]


def _display(value: Any) -> str:
    """Render a model value for the table output."""
    if value is None:
        return ""
    if isinstance(value, Money):
        return str(value)
    if isinstance(value, Wallet):
        return str(value.balance)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (list, tuple)):
        if any(isinstance(item, (Mapping, list, tuple)) for item in value):
            return json.dumps(value, ensure_ascii=False, default=str)
        return ", ".join(str(item) for item in value)
    return str(value)


def _record_cell(value: Any) -> str:
    """Render one field of a record on a single short line.

    Descriptions arrive as HTML and media lists as nested payloads; a record
    view that printed them whole would push every other field off the screen.
    """
    return _truncate(" ".join(_display(value).split()))


def _cell(product: Any, column: str) -> str:
    """Render one table cell, summarising the collections a row cannot show."""
    if isinstance(product, LibraryItem):
        if column == "product_keys":
            if not product.product_keys:
                return ""
            redeemable = len(product.redeemable_keys())
            suffix = f", {redeemable} to redeem" if redeemable != len(product.product_keys) else ""
            return f"{len(product.product_keys)}{suffix}"
        if column == "files":
            return str(len(product.files)) if product.files else ""
    if isinstance(product, Order):
        if column == "items":
            return str(len(product.items))
        if column == "created_at" and product.created_at is not None:
            return product.created_at.strftime("%Y-%m-%d")
    return _display(getattr(product, column, None))


def _is_interesting(product: Any, column: str) -> bool:
    """Whether ``column`` carries information for this product."""
    condition = _TABLE_CONDITIONS.get(column)
    if condition is not None:
        return bool(condition(product))
    return bool(_cell(product, column))


def _slug_adds_information(products: Mapping[str, Any]) -> bool:
    """Whether the slug differs from the key anywhere, so the column is worth it.

    For store products the two are the same string, so printing both only makes
    the table wider. For bundles they differ (``survivalfittest_bundle`` versus
    ``survival-fittest``) and only the slug opens the page.
    """
    for key, product in products.items():
        slug = getattr(product, "slug", None)
        if slug and slug != key:
            return True
    return False


def _collection_columns(products: Mapping[str, Any]) -> tuple[str, ...] | None:
    """Return the table columns used for a whole collection, if it has any."""
    if not products:
        return None
    for kind, columns in _COLLECTION_TABLE_FIELDS.items():
        if all(isinstance(product, kind) for product in products.values()):
            return columns
    return None


def _table_columns(products: Mapping[str, Any], fields: list[str] | None) -> list[str]:
    """Pick the columns to show for ``products``."""
    if fields:
        return fields

    template = _collection_columns(products)
    if template is not None:
        return [
            column
            for column in template
            if column in ("key", "title")
            or any(_is_interesting(product, column) for product in products.values())
        ]

    columns = ["key", "title"]
    for candidate in _TABLE_FIELDS[2:]:
        if candidate == "slug" and not _slug_adds_information(products):
            continue
        if any(_is_interesting(product, candidate) for product in products.values()):
            columns.append(candidate)
    return columns


def _write(text: str = "") -> None:
    """Print ``text``, degrading gracefully when the console cannot encode it.

    Store titles contain characters such as ``～`` that the legacy Windows code
    page cannot represent; escaping them keeps the command usable instead of
    raising :class:`UnicodeEncodeError`.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(text.encode(encoding, "backslashreplace").decode(encoding, "replace"))


def _truncate(text: str, width: int = _MAX_CELL_WIDTH) -> str:
    """Shorten ``text`` to ``width`` characters, adding an ellipsis."""
    if len(text) <= width:
        return text
    return f"{text[: width - 1]}…"


def _progress(text: str) -> None:
    """Print ``text`` without ending the line, so a download can report progress."""
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        sys.stdout.write(text.encode(encoding, "backslashreplace").decode(encoding, "replace"))
    sys.stdout.flush()


def _print_rows(columns: Sequence[str], rows: Sequence[Mapping[str, str]]) -> None:
    """Print an aligned table from pre-rendered cells."""
    if not rows:
        _write("nothing to show")
        return

    widths = {
        column: max([len(column), *(len(row.get(column, "")) for row in rows)])
        for column in columns
    }
    header = "  ".join(column.upper().ljust(widths[column]) for column in columns).rstrip()
    _write(_style(header, _BOLD))
    _write(_style("  ".join("-" * widths[column] for column in columns), _DIM))
    for row in rows:
        _write("  ".join(row.get(column, "").ljust(widths[column]) for column in columns).rstrip())


def _collection_noun(products: Any) -> str:
    """Return the word used for one entry of ``products``."""
    if isinstance(products, Library):
        return "item"
    if isinstance(products, OrderHistory):
        return "order"
    if isinstance(products, DownloadManifest):
        return "file"
    return "product"


def _collection_note(products: Any) -> str | None:
    """Describe where a paged collection sits in its whole."""
    if isinstance(products, Library):
        bits = [
            f"page {products.page} of {products.pages}"
            if products.pages
            else f"page {products.page}",
            f"{products.total} in total" if products.total else "",
        ]
        if products.query:
            bits.append(f"query {products.query!r}")
        return ", ".join(bit for bit in bits if bit)
    if isinstance(products, OrderHistory) and products.total:
        return f"{products.total} on this account"
    return None


def _render_table(products: Mapping[str, Any], fields: list[str] | None) -> None:
    """Print products as an aligned text table.

    For auto-selected columns a cell is blank when the product has nothing to
    say for that column (``base_price`` off sale, ``discount_percent`` at zero),
    so the table stays readable. Columns named by ``--fields`` always show the
    underlying value.
    """
    columns = _table_columns(products, fields)
    rows: list[dict[str, str]] = []

    for key, product in products.items():
        row: dict[str, str] = {}
        for column in columns:
            if column == "key":
                row[column] = _truncate(str(key))
                continue
            text = _truncate(_cell(product, column))
            if fields is None and not _is_interesting(product, column):
                text = ""
            row[column] = text
        rows.append(row)

    _print_rows(columns, rows)

    if _quiet:
        return

    count = len(rows)
    noun = _collection_noun(products)
    _write(f"\n{count} {noun if count == 1 else f'{noun}s'}")

    note = _collection_note(products)
    if note is not None:
        _write(note)

    hint = _next_step(products)
    if hint is not None:
        _write(_style(hint, _DIM))


def _render_keys(item: LibraryItem, *, reveal: bool) -> None:
    """Print the keys of one library item, masking the redeeming value."""
    if not item.product_keys:
        return

    _write("")
    _write(f"keys ({len(item.product_keys)})")
    for entry in item.product_keys:
        if entry.is_redeemed:
            state = "redeemed"
        elif entry.expired:
            state = "expired"
        elif entry.redeemable:
            state = "redeemable"
        else:
            state = "not redeemable"
        heading = entry.title or entry.key_type or "key"
        kind = f" [{entry.key_type}]" if entry.key_type and entry.key_type != heading else ""
        _write(f"  {heading}{kind} -- {state}")
        _write(f"    key : {entry.reveal() if reveal else '***'} (--reveal prints it)")
        if entry.redemption_url:
            _write(f"    url : {entry.redemption_url}")


def _render_downloads(item: LibraryItem) -> None:
    """Print the downloadable groups of one library item, without their URLs."""
    if not item.downloads:
        return

    total = len(item.files)
    _write("")
    _write(f"downloads ({len(item.downloads)}, {total} {'file' if total == 1 else 'files'})")
    for group in item.downloads:
        label = " / ".join(bit for bit in (group.platform, group.title) if bit) or group.key
        notes = f" ({group.notes})" if group.notes else ""
        _write(f"  {label}{notes}")
        for entry in group.files:
            details = "  ".join(bit for bit in (entry.name, entry.size, entry.arch) if bit)
            _write(f"    {entry.filename or '(no file name)'}  {details}".rstrip())


def _render_order_items(order: Order) -> None:
    """Print the line items, taxes and donations of one order."""
    if order.items:
        _write("")
        _write(f"items ({len(order.items)})")
        for entry in order.items:
            quantity = f" x{entry.quantity}" if entry.quantity and entry.quantity > 1 else ""
            price = f"  {entry.total_price}" if entry.total_price else ""
            _write(f"  {entry.title or entry.key}{quantity}{price}".rstrip())
            if entry.store_url:
                _write(f"    {entry.store_url}")

    for label, entries in (("taxes", order.taxes), ("donations", order.donations)):
        if not entries:
            continue
        _write("")
        _write(label)
        for name, amount in entries:
            _write(f"  {name}: {amount}")


def _render_record(record: Any, fields: list[str] | None, *, reveal: bool = False) -> None:
    """Print one model as a labelled record, with its collections underneath."""
    public = record.keys()
    names = fields or [name for name in public if name not in _LISTING_FIELDS]
    width = max((len(name) for name in names), default=0)
    for name in names:
        _write(f"{name.ljust(width)}  {_record_cell(getattr(record, name, None))}".rstrip())

    if fields:
        return
    if isinstance(record, LibraryItem):
        _render_keys(record, reveal=reveal)
        _render_downloads(record)
        if record.has_downloads and not _quiet:
            _write("")
            _write(_style(f"tip: library download {record.key} --to DIR saves these files", _DIM))
    elif isinstance(record, Order):
        _render_order_items(record)


_MANIFEST_FIELDS = ("name", "filename", "size", "md5", "url")


def _render_manifest(manifest: DownloadManifest, fields: list[str] | None) -> None:
    """Print the signed files of one item, without downloading anything."""
    columns = fields or list(_MANIFEST_FIELDS)
    rows = [
        {column: _truncate(_display(getattr(entry, column, None))) for column in columns}
        for entry in manifest.files
    ]
    if not rows:
        _write(f"no downloadable files for {manifest.title or manifest.item_id}")
        return

    _print_rows(columns, rows)

    count = len(rows)
    _write(
        f"\n{count} {'file' if count == 1 else 'files'} for {manifest.title or manifest.item_id}"
    )
    if manifest.expires_at is not None:
        _write(f"links expire {manifest.expires_at:%Y-%m-%d %H:%M} UTC")
    if not _quiet:
        _write(_style(f"tip: library download {manifest.item_id} --to DIR saves these files", _DIM))


def _next_step(products: Mapping[str, Any]) -> str | None:
    """Suggest the command that opens the first product in ``products``.

    The table prints an opaque key next to a friendly title, so the cheapest way
    to teach the next command is to print it: the user should never have to
    guess which of the two strings ``bundle`` accepts.
    """
    for product in products.values():
        slug = getattr(product, "slug", None)
        if isinstance(product, LibraryItem):
            return f"tip: library show {product.key} --reveal shows its keys and files"
        if isinstance(product, Order):
            return f"tip: orders show {product.key} opens its items and totals"
        if isinstance(product, Bundle):
            if slug:
                return f"tip: bundles items {slug} shows what is inside it"
            continue
        if isinstance(product, StoreProduct):
            # Store keys are derived from the slug, so either one works here.
            return f"tip: store show {slug or product.key} opens it"
    return None


def _project(records: Mapping[str, Mapping[str, Any]], fields: list[str]) -> dict[str, Any]:
    """Keep only ``fields`` in each keyed record."""
    return {key: {field: record.get(field) for field in fields} for key, record in records.items()}


def _project_rows(records: list[Any], fields: list[str]) -> list[Any]:
    """Keep only ``fields`` in each record of a list."""
    return [
        {field: record.get(field) for field in fields}
        for record in records
        if isinstance(record, Mapping)
    ]


#: The list a page-shaped collection keeps its records in.
_COLLECTION_LABELS: dict[type, str] = {
    HumbleChoice: "games",
    Store: "products",
    StoreSearch: "products",
    Library: "items",
    OrderHistory: "orders",
}


def _collection_label(products: Any) -> str | None:
    """Return the payload key a page-shaped collection stores its records in."""
    for kind, label in _COLLECTION_LABELS.items():
        if isinstance(products, kind):
            return label
    return None


def _render_json(
    products: Any,
    *,
    fields: list[str] | None,
    include_raw: bool,
) -> None:
    """Print a result as JSON.

    Page-shaped results (:class:`HumbleChoice`, :class:`Store`,
    :class:`StoreSearch`, :class:`Library`, :class:`OrderHistory`) carry
    metadata next to their records, so they are serialised as a whole and only
    the records are projected when ``--fields`` is given.
    """
    to_dict = getattr(products, "to_dict", None)
    label = _collection_label(products)
    if label is not None and callable(to_dict):
        payload: dict[str, Any] = to_dict(include_raw=include_raw)
        if fields:
            if isinstance(payload.get(label), Mapping):
                payload[label] = _project(payload[label], fields)
            for section in payload.get("sections") or ():
                if isinstance(section, dict):
                    section["products"] = _project_rows(list(section.get("products") or ()), fields)
        _write(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
        return

    if isinstance(products, DownloadManifest):
        manifest: dict[str, Any] = products.to_dict(include_raw=include_raw)
        if fields:
            manifest["files"] = _project_rows(list(manifest.get("files") or ()), fields)
        _write(json.dumps(manifest, indent=2, ensure_ascii=False, default=str))
        return

    if isinstance(products, (Product, DownloadManifest)):
        record_json = products.to_dict(include_raw=include_raw)
        payload_record = (
            {field: record_json.get(field) for field in fields} if fields else record_json
        )
        _write(json.dumps(payload_record, indent=2, ensure_ascii=False, default=str))
        return

    payload = {}
    for key, product in products.items():
        record = product.to_dict(include_raw=include_raw)
        payload[key] = {field: record.get(field) for field in fields} if fields else record

    _write(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _flatten(products: Any, *, fields: list[str] | None, include_raw: bool) -> list[Any]:
    """Return one payload per record, for the line- and column-oriented formats.

    Page-shaped collections keep their metadata in JSON output, but ``jsonl``
    and ``tsv`` are about the records themselves, so only those are returned.
    """
    if isinstance(products, DownloadManifest):
        rows: list[Any] = list(products.to_dict(include_raw=include_raw).get("files") or ())
    elif isinstance(products, Product):
        rows = [products.to_dict(include_raw=include_raw)]
    else:
        rows = [product.to_dict(include_raw=include_raw) for product in products.values()]

    if fields:
        return [
            {field: row.get(field) for field in fields} if isinstance(row, Mapping) else row
            for row in rows
        ]
    return rows


def _tsv_cell(value: Any) -> str:
    """Render one value for TSV output, keeping tabs and newlines out of it.

    A :class:`Money` is serialised as ``{"amount", "currency"}``, which would put
    a JSON blob inside a column; ``--fields price`` is advertised as a plain
    column, so the same ``19.99 USD`` text the table prints is used here.
    """
    if value is None:
        return ""
    if isinstance(value, Mapping):
        if set(value) == {"amount", "currency"}:
            amount, currency = value["amount"], value["currency"]
            if amount is None:
                return str(currency or "")
            text = f"{float(amount):,.2f}"
            return f"{text} {currency}" if currency else text
        return json.dumps(value, ensure_ascii=False, default=str).replace("\t", " ")
    if isinstance(value, (list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str).replace("\t", " ")
    return str(value).replace("\t", " ").replace("\n", " ")


def _render_jsonl(products: Any, *, fields: list[str] | None, include_raw: bool) -> None:
    """Print one JSON object per line, for line-oriented tools such as ``jq -c``."""
    for row in _flatten(products, fields=fields, include_raw=include_raw):
        _write(json.dumps(row, ensure_ascii=False, default=str))


def _render_tsv(products: Any, *, fields: list[str] | None) -> None:
    """Print a header row and one tab-separated row per record."""
    records = _flatten(products, fields=fields, include_raw=False)
    if not records:
        _write("nothing to show")
        return

    first = records[0]
    columns = fields or (list(first) if isinstance(first, Mapping) else [])
    _write("\t".join(columns))
    for record in records:
        _write("\t".join(_tsv_cell(record.get(column)) for column in columns))


def _render(products: Any, args: argparse.Namespace) -> None:
    """Render the result in the format ``-o/--output`` asked for.

    ``--raw`` is a JSON modifier, so it implies JSON rather than being a format
    of its own.
    """
    fields = _parse_fields(getattr(args, "fields", None))
    fmt = getattr(args, "output", None) or "table"
    include_raw = bool(getattr(args, "raw", False))
    if include_raw and fmt not in ("json", "jsonl"):
        fmt = "json"

    if fmt == "json":
        _render_json(products, fields=fields, include_raw=include_raw)
        return
    if fmt == "jsonl":
        _render_jsonl(products, fields=fields, include_raw=include_raw)
        return
    if fmt == "tsv":
        _render_tsv(products, fields=fields)
        return
    if isinstance(products, DownloadManifest):
        _render_manifest(products, fields)
        return
    if isinstance(products, Product):
        _render_record(products, fields, reveal=bool(getattr(args, "reveal", False)))
        return
    _render_table(products, fields)


def _emit(products: Any, args: argparse.Namespace, client: HumbleBundleClient) -> None:
    """Render a result and apply the side effects its options ask for."""
    limited = _limit(products, getattr(args, "limit", None))
    _render(limited, args)
    _save_downloads(limited, args, client)


def _stdin_value(label: str) -> str:
    """Read one value from stdin, so secrets never appear in ``argv``."""
    value = sys.stdin.readline().strip()
    if not value:
        raise AuthenticationError(f"no {label} was provided on stdin")
    return value


def _read_password(args: argparse.Namespace) -> str:
    """Read the password from stdin or an interactive prompt."""
    if getattr(args, "password_stdin", False):
        return _stdin_value("password")
    value = getpass.getpass("Humble Bundle password: ")
    if not value:
        raise AuthenticationError("no password was provided")
    return value


def _read_totp(args: argparse.Namespace) -> Any:
    """Return a one-time-code reader.

    Humble Bundle asks for a second factor on every sign-in (an e-mailed code by
    default), so a reader is always supplied: ``--totp-stdin`` for pipelines,
    an interactive prompt otherwise. It is only called when the site actually
    asks, so an account with no second factor never sees it.
    """
    if getattr(args, "totp_stdin", False):
        return lambda: _stdin_value("one-time code")
    return lambda: getpass.getpass("One-time code (check your e-mail if none was typed): ")


def _build_authenticator(args: argparse.Namespace) -> CookieAuthenticator | KratosAuthenticator:
    """Build the authenticator named by the ``auth`` options."""
    if getattr(args, "cookie_stdin", False):
        return CookieAuthenticator(_stdin_value("session cookie"), timeout=args.timeout)

    email = getattr(args, "email", None)
    if not email:
        raise AuthenticationError("pass --email ... or --cookie-stdin")
    return KratosAuthenticator(
        email=email,
        password=_read_password(args),
        totp=_read_totp(args),
        timeout=args.timeout,
    )


def _run_auth(args: argparse.Namespace) -> int:
    """Run ``auth login``, ``auth status`` or ``auth logout``.

    Returns:
        The process exit code.
    """
    action = getattr(args, "verb", None)
    json_output = (getattr(args, "output", None) or "table") == "json"
    staying = bool(getattr(args, "keep_alive", False)) and action == "login"

    authenticator: Any = None
    manager: SessionManager | None = None
    try:
        if staying:
            _write("keeping the session alive until ctrl-c")

        authenticator = _build_authenticator(args)
        manager = SessionManager(authenticator, keep_alive=staying)

        if action == "logout":
            manager.ensure_valid()
            revoked = manager.logout()
            if json_output:
                _write(json.dumps({"revoked": revoked}, indent=2))
            else:
                _write("session revoked" if revoked else "the site did not accept the revocation")
            return EXIT_OK

        session = manager.ensure_valid(force=action == "login")
        _print_status(session, manager.status(), json_output=json_output)

        if getattr(args, "export", False):
            header = "; ".join(
                f"{cookie.name}={cookie.value.reveal()}" for cookie in session.cookies
            )
            _write(header)

        if staying:
            return _stay(manager)
        return EXIT_OK
    except HumbleBundleError as exc:
        _report(exc)
        return _exit_code(exc)
    finally:
        if manager is not None:
            manager.stop()
        close = getattr(authenticator, "close", None)
        if callable(close):
            close()


def _print_status(session: Any, status: Any, *, json_output: bool) -> None:
    """Report a session, as JSON or as aligned ``key : value`` lines.

    Args:
        session: The :class:`~humblebundle.AuthSession` to report on.
        status: Its secret-free summary.
        json_output: Print JSON instead of text.
    """
    names = [cookie.name for cookie in session.cookies]
    if json_output:
        payload = status.to_dict()
        payload["cookies"] = names
        _write(json.dumps(payload, indent=2))
        return

    _write(f"email     : {status.email or 'unknown'}")
    _write(f"identity  : {status.identity_id or 'unknown'}")
    expiry = status.expires_at.isoformat() if status.expires_at else "unknown"
    _write(f"expires   : {expiry}")
    _write(f"assurance : {status.assurance or 'unknown'}")
    _write(f"method    : {status.method.value if status.method else 'unknown'}")
    if status.provider:
        _write(f"provider  : {status.provider}")
    _write(f"cookies   : {', '.join(names) or 'none'}")


#: Short words the loop expands into ``auth`` verbs.
_SESSION_ALIASES = {
    "login": ("auth", "login"),
    "signin": ("auth", "login"),
    "relogin": ("auth", "login"),
    "renew": ("auth", "login"),
    "logout": ("auth", "logout"),
    "signout": ("auth", "logout"),
    "status": ("auth", "status"),
}


def _session_banner() -> None:
    """Explain the interactive session once, at the top."""
    _write("every command works here except 'session' itself, and none needs sign-in flags")
    _write("  a noun, then a verb: bundle, choice, store and order data")
    _write("  bundles list [games|books|...]                 (lists SLUG and KEY)")
    _write("  bundles items survival-fittest [NAME]         (what is inside it)")
    _write("  bundles show survival-fittest                 (one bundle's record)")
    _write("  choices list | choices show NAME              (this month, or one game)")
    _write("  store list [PATH] [--section X]               (a store page)")
    _write("  store search QUERY [--sort ORDER] [--page 2]  (a store search)")
    _write("  store show hades                              (one product's detail)")
    _write("  library list [--query X] [--kind purchase]    (your purchases and bundles)")
    _write("  library list --from-bundle BUNDLE             (what a bundle gave you)")
    _write("  library show ITEM [--reveal]                  (its keys and files)")
    _write("  library download ITEM --to DIR                (saves the files)")
    _write("  orders list | orders show TEST000000000000    (history, or one order)")
    _write("  account | wallet                              (profile and store credit)")
    _write("  -o json|jsonl|tsv --fields a,b --limit N --raw work on all of them")
    _write("  status [--json]   report the session")
    _write("  login | renew     sign in again (asks for a fresh one-time code)")
    _write("  logout            revoke the session server-side and leave")
    _write("  schema | version | help | quit")


def _session_auth(command: argparse.Namespace, manager: SessionManager) -> bool:
    """Run an ``auth`` sub-command against the session's own manager.

    The loop must never build a second manager: it holds the only session, so
    re-signing in, reporting and revoking all go through it. A failed
    re-authentication is reported and the existing session is kept, so a typo in
    a one-time code costs nothing.

    Args:
        command: Parsed ``auth`` arguments. ``verb`` may be ``None``, which
            means "report the session".
        manager: The session's manager.

    Returns:
        ``True`` to stay at the prompt, ``False`` when the session has been
        revoked and the loop should end.
    """
    action = getattr(command, "verb", None)
    json_output = (getattr(command, "output", None) or "table") == "json"

    if action in (None, "status"):
        _print_status(manager.ensure_valid(), manager.status(), json_output=json_output)
        return True

    if action == "login":
        _write("signing in again")
        try:
            session = manager.ensure_valid(force=True)
        except HumbleBundleError as exc:
            print(f"error: {exc}", file=sys.stderr)
            if manager.current is not None:
                _write("the existing session is untouched; run 'status' to check it")
            return True
        _print_status(session, manager.status(), json_output=json_output)
        if getattr(command, "export", False):
            _write(
                "; ".join(f"{cookie.name}={cookie.value.reveal()}" for cookie in session.cookies)
            )
        return True

    if action == "logout":
        revoked = manager.logout()
        if json_output:
            _write(json.dumps({"revoked": revoked}, indent=2))
        else:
            _write("session revoked" if revoked else "the site did not accept the revocation")
            _write("the session is finished; leaving the prompt")
        return False

    print(f"error: unknown auth action {action!r}", file=sys.stderr)
    return True


def _session_error_hint(exc: HumbleBundleError) -> None:
    """Explain what to do next after a failed in-session command."""
    if isinstance(exc, AuthenticationError):
        _write("the session is no longer usable; type 'login' to sign in again")
    if isinstance(exc, (FetchError, BundleNotFoundError)) and not isinstance(
        exc, AuthenticationError
    ):
        _write("nothing was changed; the session is still signed in")


def _session_command(
    line: str,
    parser: argparse.ArgumentParser,
    manager: SessionManager,
    client: HumbleBundleClient,
    args: argparse.Namespace,
) -> bool:
    """Run one line typed at the ``humblebundle>`` prompt.

    Args:
        line: The raw line, already stripped and known not to be empty.
        parser: A freshly built parser, so prompt commands get the same options
            as the shell.
        manager: The session's manager.
        client: The session's client.
        args: The ``session`` command's own arguments (for ``--timeout``/``-v``).

    Returns:
        ``True`` to keep prompting, ``False`` when the session is over.
    """
    try:
        tokens = shlex.split(line)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return True
    if not tokens:
        return True

    word = tokens[0].lower()
    if word in {"quit", "exit"}:
        return False
    if word in {"help", "?"}:
        _session_banner()
        return True

    alias = _SESSION_ALIASES.get(word)
    if alias is not None:
        tokens = [*alias, *tokens[1:]]
    elif word == "version":
        tokens = ["--version"]

    try:
        command = parser.parse_args(tokens)
    except SystemExit:  # --help, --version or a usage error: already printed
        return True

    if command.noun is None:
        _session_banner()
        return True
    if command.noun == "session":
        print("error: already inside a session", file=sys.stderr)
        return True
    if command.noun == "schema":
        _write(json.dumps(describe_models(), indent=command.indent, sort_keys=True, default=str))
        return True
    if command.noun == "auth":
        return _session_auth(command, manager)

    verb = getattr(command, "verb", None)
    if (command.noun, verb or "") not in _HANDLERS:
        print(
            f"error: {command.noun!r} {verb or ''}".rstrip() + " is not available here",
            file=sys.stderr,
        )
        return True

    command.timeout = args.timeout
    command.verbose = args.verbose
    try:
        products = _dispatch(command, client)
    except HumbleBundleError as exc:
        _report(exc)
        _session_error_hint(exc)
        return True

    _emit(products, command, client)
    _write()
    return True


def _run_session(args: argparse.Namespace) -> int:
    """Sign in once, then run commands in this process until the user quits.

    The session lives in memory for the life of the process, which is what makes
    it possible to run several commands against one sign-in without ever writing
    a cookie to disk. Nothing that happens to a command ends the session: only
    ``quit``, ``logout``, ctrl-c at the prompt, or end of input do.

    Returns:
        ``0`` when the user quits or presses ctrl-c.
    """
    manager = _client_auth(args, keep_alive=True)
    if manager is None:
        raise AuthenticationError("pass --email ADDRESS or --cookie-stdin to start a session")

    client: HumbleBundleClient | None = None
    try:
        try:
            session = manager.ensure_valid(force=True)
        except KeyboardInterrupt:
            _write()
            return 0
        _print_status(session, manager.status(), json_output=False)
        _session_banner()

        client = HumbleBundleClient(timeout=args.timeout, auth=manager)
        parser = build_parser()
        while True:
            try:
                line = input("humblebundle> ").strip()
            except (EOFError, KeyboardInterrupt):
                _write()
                break
            if not line:
                continue

            try:
                keep_going = _session_command(line, parser, manager, client, args)
            except KeyboardInterrupt:
                # ctrl-c abandons the running command, not the session.
                _write("cancelled")
                continue
            except Exception as exc:  # a command must never take the session down
                print(f"error: {exc}", file=sys.stderr)
                continue
            if not keep_going:
                break
        return 0
    finally:
        manager.stop()
        close = getattr(client, "close", None)
        if callable(close):
            close()


def _stay(manager: SessionManager) -> int:
    """Keep the session alive, reporting each change, until ctrl-c.

    The manager's keep-alive thread does the work; this only watches the clock
    the user can see and prints when the state changes.

    Args:
        manager: The manager whose session to report on.

    Returns:
        ``0`` once the user interrupts the command.
    """
    _write("staying signed in; press ctrl-c to stop")
    seen: tuple[bool, Any] | None = None
    try:
        while True:
            status = manager.status()
            marker = (status.valid, status.expires_at)
            if marker != seen:
                seen = marker
                when = status.expires_at.isoformat() if status.expires_at else "unknown"
                state = "valid" if status.valid else "signed out"
                _write(f"{state:>10}  expires {when}")
            time.sleep(_STAY_INTERVAL)
    except KeyboardInterrupt:
        _write("stopped")
        return 0


def _report(exc: HumbleBundleError) -> None:
    """Write a failure the way command line tools do: one line, on stderr."""
    print(f"error: {exc}", file=sys.stderr)


def _exit_code(exc: HumbleBundleError) -> int:
    """Map a failure onto an exit code a script can branch on.

    Usage errors exit ``2`` (from :mod:`argparse`) and success exits ``0``, so
    the remaining codes leave ``1`` for anything unexpected.
    """
    if isinstance(
        exc,
        (
            _LookupFailure,
            BundleNotFoundError,
            StoreProductNotFoundError,
            LibraryItemNotFoundError,
            OrderNotFoundError,
        ),
    ):
        return EXIT_NOT_FOUND
    if isinstance(exc, AuthenticationError):
        return EXIT_AUTH
    if isinstance(exc, FetchError):
        # A 404 means the record is not there, which is not a network failure.
        return EXIT_NOT_FOUND if exc.status_code == 404 else EXIT_NETWORK
    return EXIT_ERROR


def _configure(args: argparse.Namespace) -> None:
    """Apply the switches that change how output is written.

    Colour is on only when the user asked for it or stdout is a terminal, and
    ``NO_COLOR`` (https://no-color.org) wins over everything, because a variable
    set in the environment is a deliberate instruction for the whole session.
    """
    global _color, _quiet

    _quiet = bool(getattr(args, "quiet", False))
    choice = getattr(args, "color", None) or "auto"
    if os.environ.get("NO_COLOR") and choice != "always":
        _color = False
    elif choice == "always":
        _color = True
    elif choice == "never":
        _color = False
    else:
        _color = bool(getattr(sys.stdout, "isatty", None) and sys.stdout.isatty())


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``humblebundle`` command.

    Args:
        argv: Argument list, or ``None`` to read from :data:`sys.argv`.

    Returns:
        Process exit code: ``0`` on success, ``2`` for invalid usage (from
        :mod:`argparse`), ``3`` when signing in fails, ``4`` when the record does
        not exist, ``5`` for network failures and ``1`` for anything else.
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure(args)

    if args.noun is None:
        parser.print_help()
        return EXIT_OK

    if args.noun == "schema":
        _write(json.dumps(describe_models(), indent=args.indent, sort_keys=True, default=str))
        return EXIT_OK

    verb = getattr(args, "verb", None)
    if verb is None and args.noun in _VERB_NOUNS:
        subparsers = getattr(args, "_noun_parsers", None)
        if subparsers and args.noun in subparsers:
            subparsers[args.noun].print_help()
        return EXIT_OK

    configure_logging(logging.DEBUG if getattr(args, "verbose", 0) else logging.WARNING)

    if args.noun == "auth":
        return _run_auth(args)

    if args.noun == "session":
        try:
            return _run_session(args)
        except HumbleBundleError as exc:
            _report(exc)
            return _exit_code(exc)

    client: HumbleBundleClient | None = None
    try:
        client = _build_client(args)
        _emit(_dispatch(args, client), args, client)
    except HumbleBundleError as exc:
        _report(exc)
        return _exit_code(exc)
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()
    return EXIT_OK


if __name__ == "__main__":  # pragma: no cover - convenience for ``python cli.py``
    raise SystemExit(main())
