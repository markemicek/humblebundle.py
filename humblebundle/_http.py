"""HTTP transport used by :class:`humblebundle.HumbleBundleClient`.

The transport wraps :mod:`requests` with the behaviour a scraper needs:

* a browser-like ``User-Agent`` and ``Accept`` header set;
* a configurable timeout;
* bounded retries with exponential backoff for transient failures
  (connection errors and the 429/5xx status codes);
* HTML/text responses only -- JSON parsing is done elsewhere.

A custom :class:`requests.Session` can be supplied, and the ``source``
argument of the client accepts any object with a compatible ``get_text``
method, which keeps the whole library testable without patching globals.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

import requests

from ._values import BASE_URL
from .exceptions import FetchError, RateLimitError

__all__ = ["DEFAULT_HEADERS", "DEFAULT_USER_AGENT", "HttpClient"]

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS: Mapping[str, str] = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

#: Status codes that are worth retrying.
_RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class HttpClient:
    """A small, retrying HTTP client for a single site.

    Instances are cheap and hold a :class:`requests.Session`, so reuse one
    client for a batch of calls and close it when done (or use it as a context
    manager).

    Args:
        base_url: Site root used to resolve relative paths.
        timeout: Per-request timeout in seconds.
        retries: Number of additional attempts for transient failures.
        backoff: Base delay in seconds for exponential backoff.
        user_agent: Override the default browser ``User-Agent``.
        session: An existing :class:`requests.Session` to use.
        sleep: Sleep function, injected for tests.

    Raises:
        ValueError: If ``timeout`` is not positive or ``retries`` is negative.

    Example:
        >>> with HttpClient(timeout=10, retries=2) as http:
        ...     html = http.get_text("games")
    """

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout: float = 30.0,
        retries: int = 3,
        backoff: float = 0.5,
        user_agent: str | None = None,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        if retries < 0:
            raise ValueError("retries must be zero or greater")

        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.retries = int(retries)
        self.backoff = float(backoff)
        self._sleep = sleep
        self._session = session if session is not None else requests.Session()
        self._session.headers.update(DEFAULT_HEADERS)
        if user_agent:
            self._session.headers["User-Agent"] = user_agent

    @property
    def session(self) -> requests.Session:
        """The underlying :class:`requests.Session`."""
        return self._session

    def absolute(self, path_or_url: str) -> str:
        """Resolve ``path_or_url`` against :attr:`base_url`."""
        if path_or_url.startswith(("http://", "https://")):
            return path_or_url
        return f"{self.base_url}/{path_or_url.lstrip('/')}"

    def get_text(self, path_or_url: str) -> str:
        """Fetch a page and return its body as text.

        Args:
            path_or_url: Absolute URL or a site-relative path such as ``"games"``.

        Returns:
            The response body.

        Raises:
            RateLimitError: If humblebundle.com keeps answering with HTTP 429.
            FetchError: For connection errors, timeouts and other failed
                responses.
        """
        url = self.absolute(path_or_url)
        last_error: Exception | None = None

        for attempt in range(self.retries + 1):
            try:
                response = self._session.get(url, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                logger.debug("request to %s failed (attempt %d): %s", url, attempt + 1, exc)
            else:
                if response.status_code in _RETRY_STATUS and attempt < self.retries:
                    delay = self._retry_delay(response, attempt)
                    logger.debug(
                        "HTTP %d from %s; retrying in %.2fs",
                        response.status_code,
                        url,
                        delay,
                    )
                    self._sleep(delay)
                    continue

                if response.status_code == 429:
                    raise RateLimitError(
                        f"rate limited by humblebundle.com while fetching {url}",
                        url=url,
                        status_code=response.status_code,
                    ) from None
                if response.status_code >= 400:
                    raise FetchError(
                        f"humblebundle.com returned HTTP {response.status_code} for {url}",
                        url=url,
                        status_code=response.status_code,
                    )
                return response.text

            if attempt < self.retries:
                self._sleep(self.backoff * (2**attempt))

        raise FetchError(
            f"could not reach humblebundle.com at {url}: {last_error}",
            url=url,
        ) from last_error

    def _retry_delay(self, response: requests.Response, attempt: int) -> float:
        """Return the delay before retrying, honouring ``Retry-After``."""
        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return self.backoff * (2**attempt)

    def close(self) -> None:
        """Close the underlying session."""
        self._session.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
