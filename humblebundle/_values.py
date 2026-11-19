"""Small helpers that normalise the values humblebundle.com publishes.

The site mixes absolute and relative URLs, ISO-8601 timestamps with and without
a ``Z`` suffix, and lists of ``{"name": ...}`` dictionaries. These helpers turn
that payload soup into plain Python values. They are private implementation
details; use the typed models in :mod:`humblebundle.models` instead.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "BASE_URL",
    "absolute_url",
    "media_urls",
    "name_list",
    "parse_datetime",
    "text_list",
    "utcnow",
]

BASE_URL = "https://www.humblebundle.com"

_AWARENESS = timezone.utc


def utcnow() -> datetime:
    """Return the current time as a timezone-aware UTC :class:`datetime`."""
    return datetime.now(_AWARENESS)


def absolute_url(path_or_url: str | None, *, base_url: str = BASE_URL) -> str | None:
    """Return ``path_or_url`` as an absolute URL.

    ``None`` and empty strings are passed through unchanged, absolute URLs are
    returned untouched, and everything else is resolved against ``base_url``.

    Args:
        path_or_url: A path such as ``"games/survival-fittest"`` or a full URL.
        base_url: Site root used to resolve relative paths.

    Returns:
        The absolute URL, or ``None`` when no value was supplied.

    Example:
        >>> absolute_url("games/survival-fittest")
        'https://www.humblebundle.com/games/survival-fittest'
        >>> absolute_url("https://example.com/x")
        'https://example.com/x'
    """
    if not path_or_url:
        return None
    if path_or_url.startswith(("http://", "https://")):
        return path_or_url
    return f"{base_url.rstrip('/')}/{path_or_url.lstrip('/')}"


def parse_datetime(value: Any) -> datetime | None:
    """Parse the ISO-8601 timestamps humblebundle.com returns.

    Timestamps are normalised to timezone-aware UTC. Naive values are assumed to
    already be UTC, and unparseable input returns ``None`` rather than raising,
    because page data is not covered by any contract.

    Args:
        value: A string such as ``"2026-12-03T18:00:00Z"``, an existing
            :class:`datetime`, or anything else.

    Returns:
        A timezone-aware :class:`datetime`, or ``None``.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=_AWARENESS)
    if not isinstance(value, str):
        return None

    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=_AWARENESS)


def text_list(values: Iterable[Any] | None) -> tuple[str, ...]:
    """Return ``values`` as a tuple of strings, dropping empties.

    Args:
        values: An iterable of strings, numbers, or ``None``.

    Returns:
        A tuple of non-empty strings.
    """
    if not values:
        return ()
    if isinstance(values, (str, bytes)):
        values = [values]
    return tuple(str(value) for value in values if value not in (None, ""))


def name_list(values: Iterable[Any] | None) -> tuple[str, ...]:
    """Flatten the ``[{"name": ...}]`` lists the site uses into names.

    Args:
        values: Entries that are either mappings with ``name``/``payeeName``
            keys, or plain strings.

    Returns:
        A tuple of non-empty names.
    """
    names: list[str] = []
    for value in values or ():
        if isinstance(value, Mapping):
            name = value.get("name") or value.get("payeeName")
        else:
            name = value
        if name:
            names.append(str(name))
    return tuple(names)


def media_urls(entries: Iterable[Any] | None) -> tuple[str, ...]:
    """Flatten a media carousel into a tuple of image/video URLs.

    Args:
        entries: Entries shaped ``{"imageUrl": ...}`` / ``{"videoUrl": ...}``,
            or plain URL strings.

    Returns:
        A tuple of non-empty URLs.
    """
    urls: list[str] = []
    for entry in entries or ():
        if isinstance(entry, Mapping):
            url = entry.get("imageUrl") or entry.get("videoUrl")
        else:
            url = entry
        if url:
            urls.append(str(url))
    return tuple(urls)
