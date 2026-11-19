"""
Helpers for reading data out of humblebundle.com pages.

humblebundle.com is served by a Next.js (App Router) application.  The data the
old site exposed in ``<script id="..." type="application/json">`` tags is now
streamed inside the React Server Components payload (the "flight" stream) that
Next.js embeds in the page as a series of ``self.__next_f.push([1, "..."])``
calls.

This module extracts that payload, splits it into its rows, and resolves the
``"$<row-id>"`` references the format uses to de-duplicate values, so callers
get ordinary Python dictionaries and lists back.
"""

import json
import re

__all__ = ["extract_flight", "parse_flight", "walk", "find_dict", "FLIGHT_MARKER"]

# Every chunk of the RSC payload is written to the page like:
#   <script>self.__next_f.push([1,"1:\"$Sreact.fragment\"\n..."])</script>
FLIGHT_MARKER = "self.__next_f.push([1,"

_ROW_RE = re.compile(r"^([0-9a-fA-F]+):", re.MULTILINE)
_ROW_ID_RE = re.compile(rb"([0-9a-fA-F]+):")
_TEXT_ROW_RE = re.compile(rb"T([0-9a-fA-F]+),")

# Flight uses these sentinels instead of JSON values.
_UNDEFINED = "$undefined"

# Guards against pathological/deeply nested documents.
_MAX_DEPTH = 64

# Slots of a React element tuple: ``["$", type, key, props, ...]``.
_ELEMENT_FIELDS = {"type": 1, "key": 2, "props": 3}

_MISSING = object()


def extract_flight(html: str) -> str:
    """
    Pull the concatenated React Server Components payload out of a page.

    Args:
        html (str): Raw HTML of a humblebundle.com page.

    Returns:
        str: The flight stream. Empty if the page does not contain one.
    """
    decoder = json.JSONDecoder()
    marker_len = len(FLIGHT_MARKER)
    chunks = []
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


def _split_rows(flight: str):
    """
    Split a flight stream into ``(row_id, payload)`` pairs.

    The stream is a sequence of ``<row-id>:<payload>`` records.  Most payloads
    are single-line JSON, but ``T<hex-length>,`` introduces a text row whose
    payload is exactly that many bytes long and may contain newlines.
    """
    data = flight.encode("utf-8")
    size = len(data)
    pos = 0

    while pos < size:
        while pos < size and data[pos:pos + 1] in (b"\n", b"\r"):
            pos += 1
        if pos >= size:
            break

        if data[pos:pos + 1] == b":":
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


def _decode_row(payload):
    """Best-effort decode of a single row payload."""
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except ValueError:
            return payload
    return payload


def parse_flight(flight: str) -> dict:
    """
    Turn a flight stream into a mapping of row id to decoded value.

    Args:
        flight (str): Output of :func:`extract_flight`.

    Returns:
        dict: Row id (lowercase hex) -> decoded value. Values that are not
        valid JSON are kept as their raw string so nothing is silently lost.
    """
    rows = {}
    for row_id, payload in _split_rows(flight):
        if row_id is None:
            continue
        rows[row_id.lower()] = _decode_row(payload)
    return rows


class _Resolver:
    """Resolves ``$<row-id>`` references inside decoded flight rows."""

    def __init__(self, rows: dict):
        self.rows = rows
        self._cache = {}
        self._active = set()

    def resolve_row(self, row_id: str):
        row_id = row_id.lower()
        if row_id in self._cache:
            return self._cache[row_id]
        if row_id in self._active or row_id not in self.rows:
            return None
        self._active.add(row_id)
        try:
            value = self._resolve(self.rows[row_id], 0)
        finally:
            self._active.discard(row_id)
        self._cache[row_id] = value
        return value

    def _resolve(self, node, depth):
        if depth > _MAX_DEPTH:
            return node
        if isinstance(node, str):
            return self._resolve_string(node, depth)
        if isinstance(node, list):
            return [self._resolve(item, depth + 1) for item in node]
        if isinstance(node, dict):
            return {key: self._resolve(value, depth + 1) for key, value in node.items()}
        return node

    def _resolve_string(self, node: str, depth):
        if node == _UNDEFINED:
            return None
        if len(node) > 1 and node[0] == "$":
            reference, _, path = node[1:].partition(":")
            if reference and all(c in "0123456789abcdefABCDEF" for c in reference):
                value = self.resolve_row(reference)
                if path:
                    return self._walk_path(value, path, depth, node)
                return value
        # Client module references ("$L65") cannot be resolved without the
        # component tree.
        return node

    def _walk_path(self, value, path, depth, original):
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
    def _step(value, segment):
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


def resolve(rows: dict) -> dict:
    """Resolve every row in ``rows`` and return the resolved mapping."""
    resolver = _Resolver(rows)
    return {row_id: resolver.resolve_row(row_id) for row_id in rows}


def walk(node, depth=0, _seen=None):
    """
    Yield every container (dict or list) found in a decoded structure.

    Args:
        node: Decoded flight value.

    Yields:
        dict | list: Each container, outermost first.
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


def find_dict(node, predicate, scoring=None):
    """
    Return the container in ``node`` that best matches ``predicate``.

    Args:
        node: Decoded flight value.
        predicate (callable): ``predicate(dict) -> bool``.
        scoring (callable, optional): ``scoring(dict) -> int``; the highest
            score wins. Defaults to the number of keys in the dict.

    Returns:
        dict | None: The best matching dict, or ``None`` when nothing matches.
    """
    best = None
    best_score = None
    for container in walk(node):
        if isinstance(container, dict) and predicate(container):
            score = scoring(container) if scoring else len(container)
            if best_score is None or score > best_score:
                best, best_score = container, score
    return best
