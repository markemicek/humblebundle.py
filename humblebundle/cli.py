"""Command line interface for :mod:`humblebundle`.

The CLI is designed to be equally useful to humans and to scripts (including AI
agents): every command supports ``--json`` for a stable machine-readable payload
and ``--fields`` to project the output. [[humblebundle schema]] prints a
machine-readable description of the models.

Examples:
    ``humblebundle bundles games``
    ``humblebundle bundle survival-fittest --items --json``
    ``humblebundle items survival-fittest --fields key,title,msrp``
    ``humblebundle choices --json``
    ``humblebundle schema``
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from . import __version__
from .client import HumbleBundleClient
from .exceptions import HumbleBundleError
from .logger import configure_logging
from .models import HumbleChoice, Money, Product, ProductCollection, describe_models

__all__ = ["build_parser", "main"]

_MAX_CELL_WIDTH = 60

#: Fields that are interesting in a table, in display order.
_TABLE_FIELDS = ("key", "title", "price", "msrp", "end_date", "developers")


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

    raise ValueError(f"unknown command {args.command!r}")


def _limit(products: Mapping[str, Any], limit: int | None) -> Mapping[str, Any]:
    """Return at most ``limit`` products, preserving type where possible."""
    if not limit or limit <= 0 or len(products) <= limit:
        return products

    selected = list(products.items())[:limit]
    if isinstance(products, HumbleChoice):
        return HumbleChoice(
            month=products.month,
            year=products.year,
            url=products.url,
            games=dict(selected),
            raw=products.raw,
        )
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


def _table_columns(products: Mapping[str, Any], fields: list[str] | None) -> list[str]:
    """Pick the columns to show for ``products``."""
    if fields:
        return fields

    columns = ["key", "title"]
    for candidate in _TABLE_FIELDS[2:]:
        if any(_display(getattr(product, candidate, None)) for product in products.values()):
            columns.append(candidate)
    return columns


def _truncate(text: str, width: int = _MAX_CELL_WIDTH) -> str:
    """Shorten ``text`` to ``width`` characters, adding an ellipsis."""
    if len(text) <= width:
        return text
    return f"{text[: width - 1]}…"


def _render_table(products: Mapping[str, Any], fields: list[str] | None) -> None:
    """Print products as an aligned text table."""
    columns = _table_columns(products, fields)
    rows: list[dict[str, str]] = []

    for key, product in products.items():
        row = {
            column: _truncate(
                key if column == "key" else _display(getattr(product, column, None))
            )
            for column in columns
        }
        rows.append(row)

    widths = {
        column: max([len(column), *(len(row[column]) for row in rows)])
        for column in columns
    }

    print("  ".join(column.upper().ljust(widths[column]) for column in columns).rstrip())
    print("  ".join("-" * widths[column] for column in columns))
    for row in rows:
        print("  ".join(row[column].ljust(widths[column]) for column in columns).rstrip())

    count = len(rows)
    print(f"\n{count} {'product' if count == 1 else 'products'}")


def _render_json(
    products: Mapping[str, Any],
    *,
    fields: list[str] | None,
    include_raw: bool,
) -> None:
    """Print products as JSON."""
    if isinstance(products, HumbleChoice):
        payload: dict[str, Any] = products.to_dict(include_raw=include_raw)
        if fields:
            payload["games"] = {
                key: {field: record.get(field) for field in fields}
                for key, record in payload["games"].items()
            }
    else:
        payload = {}
        for key, product in products.items():
            record = product.to_dict(include_raw=include_raw)
            payload[key] = (
                {field: record.get(field) for field in fields} if fields else record
            )

    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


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
        print(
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
