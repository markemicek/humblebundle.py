"""Tests for the value helpers and logging helpers."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

import pytest

from humblebundle import configure_logging, get_logger, silence
from humblebundle._values import (
    absolute_url,
    media_urls,
    name_list,
    parse_datetime,
    text_list,
    utcnow,
)


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, None),
        ("", None),
        ("games", "https://www.humblebundle.com/games"),
        ("/games/x", "https://www.humblebundle.com/games/x"),
        ("https://example.com/x", "https://example.com/x"),
        ("http://example.com/x", "http://example.com/x"),
    ],
)
def test_absolute_url(value: str | None, expected: str | None) -> None:
    assert absolute_url(value) == expected


def test_absolute_url_accepts_custom_base() -> None:
    assert absolute_url("/x", base_url="https://mirror.test/") == "https://mirror.test/x"


@pytest.mark.parametrize(
    "value, expected",
    [
        ("2026-12-01T18:00:00Z", datetime(2026, 12, 1, 18, tzinfo=timezone.utc)),
        ("2026-12-01T18:00:00+00:00", datetime(2026, 12, 1, 18, tzinfo=timezone.utc)),
        ("2026-12-01T18:00:00", datetime(2026, 12, 1, 18, tzinfo=timezone.utc)),
        (datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=timezone.utc)),
        ("", None),
        ("not a date", None),
        (None, None),
        (42, None),
    ],
)
def test_parse_datetime(value: object, expected: datetime | None) -> None:
    assert parse_datetime(value) == expected


def test_parse_datetime_preserves_offsets() -> None:
    parsed = parse_datetime("2026-12-01T18:00:00+02:00")

    assert parsed is not None
    offset = parsed.utcoffset()
    assert offset is not None
    assert offset.total_seconds() == 7200


def test_parse_datetime_preserves_aware_datetimes() -> None:
    aware = datetime(2026, 5, 1, tzinfo=timezone.utc)

    assert parse_datetime(aware) is aware


def test_text_list() -> None:
    assert text_list(None) == ()
    assert text_list([]) == ()
    assert text_list(["a", "", None, 3]) == ("a", "3")
    assert text_list("single") == ("single",)


def test_name_list() -> None:
    assert name_list(None) == ()
    assert name_list([{"name": "A"}, {"payeeName": "B"}, "C", {"nothing": 1}, None]) == (
        "A",
        "B",
        "C",
    )


def test_media_urls() -> None:
    entries = [
        {"imageUrl": "https://img/1.png"},
        {"videoUrl": "https://video/1.mp4"},
        "https://plain/x.png",
        {"other": "ignored"},
        None,
    ]

    assert media_urls(entries) == (
        "https://img/1.png",
        "https://video/1.mp4",
        "https://plain/x.png",
    )
    assert media_urls(None) == ()


def test_utcnow_is_timezone_aware() -> None:
    now = utcnow()

    assert now.tzinfo is timezone.utc


def test_configure_logging_installs_single_handler() -> None:
    logger = configure_logging("DEBUG")
    assert logger is get_logger()

    configure_logging("DEBUG")  # second call replaces, not duplicates

    configured = [h for h in logger.handlers if getattr(h, "_humblebundle_configured", False)]
    assert len(configured) == 1

    silence()


def test_silence_removes_configured_handlers() -> None:
    logger = configure_logging("DEBUG")

    silence()

    assert [h for h in logger.handlers if getattr(h, "_humblebundle_configured", False)] == []
    assert logger.level == logging.CRITICAL
    assert any(isinstance(h, logging.NullHandler) for h in logger.handlers)


def test_get_logger_namespacing() -> None:
    assert get_logger("client").name == "humblebundle.client"
    assert get_logger().name == "humblebundle"
