"""Reader for the React Server Components payload embedded in humblebundle.com.

humblebundle.com is served by a Next.js (App Router) application. Rather than
publishing data in ``<script type="application/json">`` islands, the site
streams it inside the React Server Components "flight" payload, which Next.js
writes to the document as a series of ``self.__next_f.push([1, "..."])`` calls.

This module has no knowledge of Humble Bundle's data model. It:

1. extracts the flight stream from the HTML (:func:`extract_flight`);
2. splits the stream into ``<row-id>:<payload>`` rows (:func:`parse_flight`);
3. resolves the ``"$<row-id>"`` / ``"$<row-id>:<path>"`` references the format
   uses to de-duplicate values (:func:`resolve`).

The result is ordinary dictionaries and lists, which
:mod:`humblebundle._parser` then searches for the objects the client needs.

References:
    https://github.com/facebook/react/blob/main/packages/react-server/src/ReactFlightServer.js
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any

__all__ = [
    "FLIGHT_MARKER",
    "extract_flight",
    "find_dict",
    "parse_flight",
    "resolve",
    "walk",
]

# Every chunk of the RSC payload is written to the page like:
#   <script>self.__next_f.push([1,"1:\"$Sreact.fragment\"\n..."])</script>
FLIGHT_MARKER = "self.__next_f.push([1,"

_ROW_ID_RE = re.compile(rb"([0-9a-fA-F]+):")
_TEXT_ROW_RE = re.compile(rb"T([0-9a-fA-F]+),")

# Flight uses these sentinels instead of JSON values.
_UNDEFINED = "$undefined"

# Guards against pathological or maliciously deep documents.
_MAX_DEPTH = 64

# Slots of a React element tuple: ``["$", type, key, props, ...]``.
_ELEMENT_FIELDS = {"type": 1, "key": 2, "props": 3}

_MISSING = object()

Rows = dict[str, Any]
Predicate = Callable[[dict[str, Any]], bool]
Scorer = Callable[[dict[str, Any]], int]


def extract_flight(html: str) -> str:
    """Pull the concatenated React Server Components payload out of a page.

    Args:
        html: Raw HTML of a humblebundle.com page.

    Returns:
        The concatenated flight stream, or an empty string when the page does
        not contain one.
    """
    decoder = json.JSONDecoder()
    marker_len = len(FLIGHT_MARKER)
    chunks: list[str] = []
    index = 0

    while True:
        found = html.find(FLIGHT_MARKER, index)
        if found == -1:
            break
        start = found + marker_len
        try:
            chunk, end = decoder.raw_decode(html, start)
        except ValueError:
            index = start + 1
            continue
        if isinstance(chunk, str):
            chunks.append(chunk)
        index = end

    return "".join(chunks)


def _split_rows(flight: str) -> Iterator[tuple[str, str]]:
    """Split a flight stream into ``(row_id, payload)`` pairs.

    The stream is a sequence of ``<row-id>:<payload>`` records. Most payloads are
    single-line JSON, but ``T<hex-length>,`` introduces a text row whose payload
    is exactly that many bytes long and may contain newlines.
    """
    data = flight.encode("utf-8")
    size = len(data)
    pos = 0

    while pos < size:
        while pos < size and data[pos : pos + 1] in (b"\n", b"\r"):
            pos += 1
        if pos >= size:
            break

        if data[pos : pos + 1] == b":":
            # Rows like ``:HL[...]`` carry no id and no useful data.
            newline = data.find(b"\n", pos)
            pos = size if newline == -1 else newline + 1
            continue

        match = _ROW_ID_RE.match(data, pos)
        if not match:
            newline = data.find(b"\n", pos)
            pos = size if newline == -1 else newline + 1
            continue

        row_id = match.group(1).decode("ascii")
        payload_start = match.end()

        text_match = _TEXT_ROW_RE.match(data, payload_start)
        if text_match:
            length = int(text_match.group(1), 16)
            start = text_match.end()
            end = start + length
            yield row_id, data[start:end].decode("utf-8", "replace")
            pos = end
            continue

        newline = data.find(b"\n", payload_start)
        end = size if newline == -1 else newline
        yield row_id, data[payload_start:end].decode("utf-8", "replace")
        pos = size if newline == -1 else newline + 1


def _decode_row(payload: str) -> Any:
    """Best-effort decode of a single row payload."""
    try:
        return json.loads(payload)
    except ValueError:
        # Text rows (``{"title": "..."}``, plain strings, ...) are not always
        # valid JSON; keep the raw text so nothing is silently lost.
        return payload


def parse_flight(flight: str) -> Rows:
    """Turn a flight stream into a mapping of row id to decoded value.

    Args:
        flight: Output of :func:`extract_flight`.

    Returns:
        Mapping of lowercase hex row id to the decoded value. Rows that are not
        valid JSON are kept as their raw string.
    """
    rows: Rows = {}
    for row_id, payload in _split_rows(flight):
        rows[row_id.lower()] = _decode_row(payload)
    return rows


class _Resolver:
    """Resolve ``$<row-id>`` references inside decoded flight rows."""

    def __init__(self, rows: Rows) -> None:
        self.rows = rows
        self._cache: dict[str, Any] = {}
        self._active: set[str] = set()

    def resolve_row(self, row_id: str) -> Any:
        row_id = row_id.lower()
        if row_id in self._cache:
            return self._cache[row_id]
        if row_id in self._active or row_id not in self.rows:
            # A cycle, or a reference to a row that was not streamed.
            return None
        self._active.add(row_id)
        try:
            value = self._resolve(self.rows[row_id], 0)
        finally:
            self._active.discard(row_id)
        self._cache[row_id] = value
        return value

    def _resolve(self, node: Any, depth: int) -> Any:
        if depth > _MAX_DEPTH:
            return node
        if isinstance(node, str):
            return self._resolve_string(node, depth)
        if isinstance(node, list):
            return [self._resolve(item, depth + 1) for item in node]
        if isinstance(node, dict):
            return {key: self._resolve(value, depth + 1) for key, value in node.items()}
        return node

    def _resolve_string(self, node: str, depth: int) -> Any:
        if node == _UNDEFINED:
            return None
        if len(node) > 1 and node[0] == "$":
            reference, _, path = node[1:].partition(":")
            if reference and all(char in "0123456789abcdefABCDEF" for char in reference):
                value = self.resolve_row(reference)
                if path:
                    return self._walk_path(value, path, depth, node)
                return value
        # Client module references ("$L65") cannot be resolved without the
        # component tree, so they are returned untouched.
        return node

    def _walk_path(self, value: Any, path: str, depth: int, original: str) -> Any:
        """Follow a ``:props:children:0:...`` path inside a resolved row."""
        if depth > _MAX_DEPTH:
            return original
        for segment in path.split(":"):
            if not segment:
                continue
            value = self._step(value, segment)
            if value is _MISSING:
                return original
        return self._resolve(value, depth + 1)

    @staticmethod
    def _step(value: Any, segment: str) -> Any:
        """Move one step along a path, understanding React element tuples."""
        if isinstance(value, list):
            # React elements are encoded as ``["$", type, key, props]``; the
            # site addresses their props by name rather than by index.
            if len(value) >= 4 and value[0] == "$":
                position = _ELEMENT_FIELDS.get(segment)
                if position is not None and position < len(value):
                    return value[position]
            try:
                index = int(segment)
            except ValueError:
                return _MISSING
            if 0 <= index < len(value):
                return value[index]
            return _MISSING
        if isinstance(value, dict):
            return value.get(segment, _MISSING)
        return _MISSING


def resolve(rows: Rows) -> Rows:
    """Resolve every row in ``rows`` and return the resolved mapping.

    Args:
        rows: Output of :func:`parse_flight`.

    Returns:
        A new mapping of row id to fully resolved value.
    """
    resolver = _Resolver(rows)
    return {row_id: resolver.resolve_row(row_id) for row_id in rows}


def walk(node: Any, depth: int = 0, _seen: set[int] | None = None) -> Iterator[Any]:
    """Yield every container (dict or list) found in a decoded structure.

    Traversal is depth-first and outermost-first, and cycles are detected via
    object identity.

    Args:
        node: Any decoded flight value.

    Yields:
        Each ``dict`` or ``list`` in the structure, exactly once.
    """
    if depth > _MAX_DEPTH:
        return
    if _seen is None:
        _seen = set()
    if isinstance(node, (dict, list)):
        if id(node) in _seen:
            return
        _seen.add(id(node))
        yield node
        values = node.values() if isinstance(node, dict) else node
        for value in values:
            yield from walk(value, depth + 1, _seen)


def find_dict(
    node: Any,
    predicate: Predicate,
    scoring: Scorer | None = None,
) -> dict[str, Any] | None:
    """Return the container in ``node`` that best matches ``predicate``.

    Args:
        node: Any decoded flight value.
        predicate: Called with each ``dict`` found; the first truthy result
            marks a candidate.
        scoring: Optional score function; the highest score wins. Defaults to
            the number of keys in the candidate.

    Returns:
        The best-matching ``dict``, or ``None`` when nothing matches.
    """
    best: dict[str, Any] | None = None
    best_score: int | None = None

    for container in walk(node):
        if isinstance(container, dict) and predicate(container):
            score = scoring(container) if scoring is not None else len(container)
            if best_score is None or score > best_score:
                best, best_score = container, score

    return best
