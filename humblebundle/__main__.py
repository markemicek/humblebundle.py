"""
Command line interface.

Examples:
    python -m humblebundle bundles games
    python -m humblebundle choices
    python -m humblebundle items games survival-fittest
"""

import argparse
import json
import sys

import humblebundle


def _dump(products):
    """Render a mapping of products as JSON."""
    data = {name: product.to_dict() for name, product in products.items()}
    print(json.dumps(data, indent=2, default=str))


def main(argv=None):
    """Entry point for ``python -m humblebundle``."""
    parser = argparse.ArgumentParser(
        prog="humblebundle",
        description="Query humblebundle.com from the command line.",
    )
    parser.add_argument(
        "command",
        choices=["bundles", "bundle", "items", "choices"],
        help=(
            "bundles: list live bundles; bundle: one bundle; "
            "items: the items inside a bundle; choices: this month's Humble Choice"
        ),
    )
    parser.add_argument(
        "args",
        nargs="*",
        help="bundles: categories (default games). bundle/items: a bundle slug.",
    )
    options = parser.parse_args(argv)

    if options.command == "choices":
        _dump(humblebundle.get.choices())
        return 0

    if options.command == "bundles":
        _dump(humblebundle.get.bundles(options.args or ["games"]))
        return 0

    if not options.args:
        parser.error(f"{options.command} needs a bundle slug")

    slug = options.args[-1]
    product = humblebundle.get.bundle(slug)
    if product is None:
        print(f"no data for {slug}", file=sys.stderr)
        return 1

    if options.command == "bundle":
        _dump({slug: product})
        return 0

    _dump(product.stepin() or {})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
