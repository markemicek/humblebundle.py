"""Small helpers that normalise the values humblebundle.com publishes.

The site mixes absolute and relative URLs, ISO-8601 timestamps with and without
a ``Z`` suffix, and lists of ``{"name": ...}`` dictionaries. These helpers turn
that payload soup into plain Python values. They are private implementation
details; use the typed models in :mod:`humblebundle.models` instead.
"""

from __future__ import annotations

import html as _html
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

__all__ = [
    "BASE_URL",
    "absolute_url",
    "carousel_urls",
    "media_urls",
    "name_list",
    "parse_datetime",
    "plain_text",
    "slugify",
    "text_list",
    "utcnow",
]

BASE_URL = "https://www.humblebundle.com"

_AWARENESS = timezone.utc

_TAG_RE = re.compile(r"<[^>]+>")
_BREAK_RE = re.compile(r"<\s*(br|/p|/div|/h[1-6]|/li)\s*/?\s*>", re.IGNORECASE)
_SPACE_RE = re.compile(r"[ \t\f\v]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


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
        values: Entries that are either mappings with ``name``/``payeeName``/
            ``label`` keys, or plain strings.

    Returns:
        A tuple of non-empty names.
    """
    names: list[str] = []
    for value in values or ():
        if isinstance(value, Mapping):
            name = (
                value.get("name")
                or value.get("payeeName")
                or value.get("label")
                or value.get("localizedTitle")
            )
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


def carousel_urls(entries: Iterable[Any] | None) -> tuple[str, ...]:
    """Flatten a store product carousel into image and YouTube URLs.

    Store carousels mix images (``{"imageUrl": ...}``) and YouTube videos
    (``{"youtubeId": ...}``), so this helper converts the latter to watch URLs.

    Args:
        entries: Carousel entries from a store product page.

    Returns:
        A tuple of non-empty URLs, in carousel order.

    Example:
        >>> carousel_urls([{"youtubeId": "abc"}])
        ('https://www.youtube.com/watch?v=abc',)
    """
    urls: list[str] = []
    for entry in entries or ():
        if isinstance(entry, Mapping):
            url = entry.get("imageUrl") or entry.get("videoUrl")
            if not url and entry.get("youtubeId"):
                url = f"https://www.youtube.com/watch?v={entry['youtubeId']}"
        else:
            url = entry
        if url:
            urls.append(str(url))
    return tuple(urls)


def plain_text(value: Any) -> str | None:
    """Convert an HTML fragment into readable plain text.

    Store descriptions and system requirements are published as HTML. This
    helper keeps the words (and paragraph breaks) while dropping the markup, so
    the value is safe to print or send to an LLM.

    Args:
        value: An HTML string, a plain string, or ``None``.

    Returns:
        The plain-text version, or ``None`` when there is no text.

    Example:
        >>> plain_text("<p>Hello <b>world</b></p>")
        'Hello world'
    """
    if value is None:
        return None
    text = str(value)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = _html.unescape(text)
    text = _SPACE_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    text = _BLANK_LINES_RE.sub("\n\n", text).strip()
    return text or None


def slugify(value: Any) -> str:
    """Turn a display label into a stable machine key.

    Args:
        value: Text such as ``"Featured Deals"``.

    Returns:
        A lowercase, hyphen-separated key, or ``""`` when nothing remains.

    Example:
        >>> slugify("SEGA BLACK FRIDAY")
        'sega-black-friday'
    """
    if value is None:
        return ""
    return _SLUG_RE.sub("-", str(value).strip().lower()).strip("-")
