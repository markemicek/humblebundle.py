"""Shared fixtures for the humblebundle test suite.

The tests never touch the network. ``make_page`` builds the smallest HTML
document that still looks like a Next.js page to the RSC reader, and
``FakeSource`` replaces the HTTP transport.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

import pytest


def make_page(rows: Mapping[str, Any] | Iterable[Any]) -> str:
    """Build minimal Next.js RSC HTML for the given row payloads.

    Args:
        rows: Either a mapping of row id to payload, or an iterable of payloads
            (row ids are then assigned ``1``, ``2``, ... in hex).

    Returns:
        An HTML document containing a single ``self.__next_f.push`` chunk.
    """
    if not isinstance(rows, Mapping):
        rows = {format(index, "x"): value for index, value in enumerate(rows, start=1)}

    stream = "".join(f"{row_id}:{json.dumps(value)}\n" for row_id, value in rows.items())
    chunk = json.dumps(stream)
    return (
        "<!doctype html><html><body>"
        f"<script>self.__next_f.push([1,{chunk}])</script>"
        "</body></html>"
    )


def feed_page(*values: Any) -> str:
    """Build a category page whose ``feedItems`` wrap ``values``."""
    return make_page(
        [
            {
                "feedItems": [
                    {"relationTo": "algolia-hit", "value": value} for value in values
                ]
            }
        ]
    )


class FakeSource:
    """In-memory stand-in for :class:`humblebundle._http.HttpClient`."""

    def __init__(self, pages: Mapping[str, str]) -> None:
        self.pages = dict(pages)
        self.calls: list[str] = []

    def get_text(self, path_or_url: str) -> str:
        self.calls.append(path_or_url)
        try:
            return self.pages[path_or_url]
        except KeyError:  # pragma: no cover - assertion aid
            raise AssertionError(f"unexpected request for {path_or_url!r}") from None


@pytest.fixture
def page() -> Any:
    """Fixture exposing :func:`make_page`."""
    return make_page


@pytest.fixture
def feed() -> Any:
    """Fixture exposing :func:`feed_page`."""
    return feed_page


@pytest.fixture
def source_factory() -> Any:
    """Fixture exposing :class:`FakeSource`."""
    return FakeSource
