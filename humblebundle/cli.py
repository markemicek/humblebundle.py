"""Command line interface for :mod:`humblebundle`.

The CLI is designed to be equally useful to humans and to scripts (including AI
agents): every command supports ``--json`` for a stable machine-readable payload
and ``--fields`` to project the output. ``humblebundle schema`` prints a
machine-readable description of the models.

Examples:
    ``humblebundle bundles games``
    ``humblebundle bundle survival-fittest --items --json``
    ``humblebundle items survival-fittest --fields key,title,msrp``
    ``humblebundle choices --json``
    ``humblebundle store``
    ``humblebundle store store/page/summer-sale --section featured-deals``
    ``humblebundle store-product cult-of-the-lamb --json``
    ``humblebundle store-search witcher --sort top-discounts --genre rpg``
    ``humblebundle schema``
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from . import __version__
from .client import HumbleBundleClient
from .exceptions import HumbleBundleError
from .logger import configure_logging
from .models import (
    HumbleChoice,
    Money,
    Product,
    ProductCollection,
    Store,
    StoreSearch,
    describe_models,
)

__all__ = ["build_parser", "main"]

_MAX_CELL_WIDTH = 60

#: Fields that are interesting in a table, in display order.
_TABLE_FIELDS = (
    "key",
    "title",
    "price",
    "msrp",
    "base_price",
    "discount_percent",
    "end_date",
    "developers",
)

#: Extra conditions for columns that should only appear when they add meaning.
_TABLE_CONDITIONS: dict[str, Any] = {
    "base_price": lambda product: getattr(product, "on_sale", None) is True,
    "discount_percent": lambda product: (getattr(product, "discount_percent", None) or 0) > 0,
}


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    """Add the shared output options to a sub-command parser."""
    parser.add_argument(
        "--json",
        action="store_true",
        help="print JSON instead of a table (stable, script-friendly output)",
    )
    parser.add_argument(
        "--fields",
        metavar="LIST",
        help="comma-separated fields to include, e.g. key,title,price",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="print at most N products",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="include the untouched source payload in JSON output",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the ``humblebundle`` command.

    Returns:
        A configured :class:`argparse.ArgumentParser`.
    """
    parser = argparse.ArgumentParser(
        prog="humblebundle",
        description="Query humblebundle.com from the command line.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
        help="print the library version and exit",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="increase log verbosity (repeat for more)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        metavar="SECONDS",
        help="HTTP timeout in seconds (default: 30)",
    )

    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    bundles = subparsers.add_parser("bundles", help="list live bundles")
    bundles.add_argument(
        "categories",
        nargs="*",
        help="categories: games, books, software, bundles or all (default: games)",
    )
    _add_output_options(bundles)

    bundle = subparsers.add_parser("bundle", help="show a single bundle")
    bundle.add_argument("slug", help="bundle slug or URL")
    bundle.add_argument(
        "-i",
        "--items",
        action="store_true",
        help="list the items inside the bundle instead of the bundle itself",
    )
    _add_output_options(bundle)

    items = subparsers.add_parser("items", help="list the items inside a bundle")
    items.add_argument("slug", help="bundle slug or URL")
    _add_output_options(items)

    choices = subparsers.add_parser(
        "choices", help="show this month's Humble Choice games"
    )
    choices.add_argument("--month", help="month label to record on the result")
    choices.add_argument("--year", type=int, help="year to record on the result")
    _add_output_options(choices)

    store = subparsers.add_parser(
        "store", help="list the products of a store page (landing, promotion or category)"
    )
    store.add_argument(
        "path",
        nargs="?",
        default="store",
        help="store path or URL: store, store/page/<slug>, or a full URL",
    )
    store.add_argument(
        "-s",
        "--section",
        help="only list one section, by key or title (e.g. featured-deals)",
    )
    _add_output_options(store)

    product = subparsers.add_parser("store-product", help="show one store product")
    product.add_argument("slug", help="store product slug or URL")
    product.add_argument(
        "--birthdate",
        metavar="YYYY-MM-DD",
        help="answer the age gate with this birthdate instead of the client default",
    )
    _add_output_options(product)

    search = subparsers.add_parser("store-search", help="search the Humble Store")
    search.add_argument("query", nargs="?", default="", help="search text ('' browses all)")
    search.add_argument("--page", type=int, default=1, help="page number (default: 1)")
    search.add_argument(
        "--per-page",
        type=int,
        default=25,
        metavar="N",
        help="results per page, 1-100 (default: 25)",
    )
    search.add_argument(
        "--sort",
        help="sort order: relevance, top-discounts, alphabetical, newest",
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
    _add_output_options(search)

    schema = subparsers.add_parser(
        "schema",
        help="print a machine-readable description of the models (for AI agents)",
    )
    schema.add_argument("--indent", type=int, default=2, help="JSON indentation")

    return parser


def _build_client(args: argparse.Namespace) -> HumbleBundleClient:
    """Create the client used by a command (overridable in tests)."""
    return HumbleBundleClient(timeout=args.timeout)


def _collect(args: argparse.Namespace) -> Mapping[str, Product]:
    """Run the requested command and return the products it found."""
    client = _build_client(args)

    if args.command == "bundles":
        return client.bundles(args.categories or None)

    if args.command == "bundle":
        bundle = client.bundle(args.slug)
        return client.items(bundle) if args.items else ProductCollection({bundle.key: bundle})

    if args.command == "items":
        return client.items(args.slug)

    if args.command == "choices":
        return client.choices(args.month, args.year)

    if args.command == "store":
        store = client.store(args.path)
        if args.section:
            section = store.section(args.section)
            if section is None:
                known = ", ".join(item.key for item in store.sections) or "none"
                raise HumbleBundleError(
                    f"no section {args.section!r} on {store.url}; available sections: {known}"
                )
            return replace(
                store,
                sections=(section,),
                products=ProductCollection(
                    {product.key: product for product in section.products}
                ),
            )
        return store

    if args.command == "store-product":
        product = client.store_product(args.slug, birthdate=args.birthdate)
        return ProductCollection({product.key: product})

    if args.command == "store-search":
        return client.store_search(
            args.query,
            page=args.page,
            per_page=args.per_page,
            sort=args.sort,
            genres=args.genres,
            platforms=args.platforms,
            delivery_methods=args.delivery_methods,
        )

    raise ValueError(f"unknown command {args.command!r}")


def _limit(products: Mapping[str, Any], limit: int | None) -> Mapping[str, Any]:
    """Return at most ``limit`` products, preserving type where possible."""
    if not limit or limit <= 0 or len(products) <= limit:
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
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _is_interesting(product: Any, column: str) -> bool:
    """Whether ``column`` carries information for this product."""
    condition = _TABLE_CONDITIONS.get(column)
    if condition is not None:
        return bool(condition(product))
    return bool(_display(getattr(product, column, None)))


def _table_columns(products: Mapping[str, Any], fields: list[str] | None) -> list[str]:
    """Pick the columns to show for ``products``."""
    if fields:
        return fields

    columns = ["key", "title"]
    for candidate in _TABLE_FIELDS[2:]:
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
                row[column] = _truncate(key)
                continue
            text = _truncate(_display(getattr(product, column, None)))
            if fields is None and not _is_interesting(product, column):
                text = ""
            row[column] = text
        rows.append(row)

    widths = {
        column: max([len(column), *(len(row[column]) for row in rows)])
        for column in columns
    }

    _write("  ".join(column.upper().ljust(widths[column]) for column in columns).rstrip())
    _write("  ".join("-" * widths[column] for column in columns))
    for row in rows:
        _write("  ".join(row[column].ljust(widths[column]) for column in columns).rstrip())

    count = len(rows)
    _write(f"\n{count} {'product' if count == 1 else 'products'}")


def _project(
    records: Mapping[str, Mapping[str, Any]], fields: list[str]
) -> dict[str, Any]:
    """Keep only ``fields`` in each keyed record."""
    return {
        key: {field: record.get(field) for field in fields}
        for key, record in records.items()
    }


def _project_rows(records: list[Any], fields: list[str]) -> list[Any]:
    """Keep only ``fields`` in each record of a list."""
    return [
        {field: record.get(field) for field in fields}
        for record in records
        if isinstance(record, Mapping)
    ]


def _render_json(
    products: Mapping[str, Any],
    *,
    fields: list[str] | None,
    include_raw: bool,
) -> None:
    """Print products as JSON.

    :class:`HumbleChoice`, :class:`Store` and :class:`StoreSearch` carry page
    metadata next to their products, so they are serialised as a whole and only
    the product records are projected when ``--fields`` is given.
    """
    if isinstance(products, (HumbleChoice, Store, StoreSearch)):
        payload: dict[str, Any] = products.to_dict(include_raw=include_raw)
        label = "games" if isinstance(products, HumbleChoice) else "products"
        if fields:
            payload[label] = _project(payload.get(label) or {}, fields)
            for section in payload.get("sections") or ():
                if isinstance(section, Mapping):
                    section["products"] = _project_rows(
                        list(section.get("products") or ()), fields
                    )
    else:
        payload = {}
        for key, product in products.items():
            record = product.to_dict(include_raw=include_raw)
            payload[key] = (
                {field: record.get(field) for field in fields} if fields else record
            )

    _write(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def _render(products: Mapping[str, Any], args: argparse.Namespace) -> None:
    """Render ``products`` according to the command line options."""
    fields = _parse_fields(args.fields)
    if args.json:
        _render_json(products, fields=fields, include_raw=args.raw)
    else:
        _render_table(products, fields)


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``humblebundle`` command.

    Args:
        argv: Argument list, or ``None`` to read from :data:`sys.argv`.

    Returns:
        Process exit code: ``0`` on success, ``1`` when the library raises, and
        ``2`` for invalid usage (handled by :mod:`argparse`).
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "schema":
        _write(
            json.dumps(describe_models(), indent=args.indent, sort_keys=True, default=str)
        )
        return 0

    configure_logging(logging.DEBUG if args.verbose else logging.WARNING)

    try:
        products = _collect(args)
    except HumbleBundleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    _render(_limit(products, args.limit), args)
    return 0


if __name__ == "__main__":  # pragma: no cover - convenience for ``python cli.py``
    raise SystemExit(main())
