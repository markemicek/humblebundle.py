"""Logging helpers for :mod:`humblebundle`.

The library follows standard :mod:`logging` practice: it never configures the
root logger and it never prints. The package logger has a
:class:`logging.NullHandler` attached (see ``humblebundle/__init__.py``), so the
library is silent by default and emits only what you ask for.

Call :func:`configure_logging` in your application if you want the library's
debug messages on stderr::

    import humblebundle

    humblebundle.configure_logging("DEBUG")

The command line interface calls :func:`configure_logging` automatically when
``--verbose`` is given.
"""

from __future__ import annotations

import logging
import sys
from typing import TextIO

__all__ = ["DEFAULT_FORMAT", "LOGGER_NAME", "configure_logging", "get_logger", "silence"]

LOGGER_NAME = "humblebundle"

DEFAULT_FORMAT = "%(asctime)s %(levelname)-8s %(name)s - %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def get_logger(name: str | None = None) -> logging.Logger:
    """Return a logger inside the ``humblebundle`` namespace.

    Args:
        name: Suffix such as ``"client"``; ``None`` returns the package logger.

    Returns:
        ``logging.getLogger("humblebundle" if name is None else f"humblebundle.{name}")``.
    """
    return logging.getLogger(LOGGER_NAME if name is None else f"{LOGGER_NAME}.{name}")


def configure_logging(
    level: int | str = logging.INFO,
    *,
    stream: TextIO | None = None,
    fmt: str = DEFAULT_FORMAT,
) -> logging.Logger:
    """Attach a stderr handler to the ``humblebundle`` logger.

    Calling this more than once is safe: the handler added by a previous call is
    replaced rather than duplicated.

    Args:
        level: Logging level, as an :mod:`logging` constant or a name such as
            ``"DEBUG"``.
        stream: Destination stream. Defaults to :data:`sys.stderr`.
        fmt: Log record format string.

    Returns:
        The configured ``humblebundle`` logger.
    """
    logger = get_logger()
    logger.setLevel(level)

    for handler in list(logger.handlers):
        if getattr(handler, "_humblebundle_configured", False):
            logger.removeHandler(handler)
            handler.close()

    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(fmt, datefmt=DEFAULT_DATE_FORMAT))
    handler._humblebundle_configured = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    return logger


def silence() -> None:
    """Raise the ``humblebundle`` logger to ``CRITICAL`` and drop its handlers.

    Useful in tests or in applications that only want the library's results.
    """
    logger = get_logger()
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.addHandler(logging.NullHandler())
    logger.setLevel(logging.CRITICAL)
