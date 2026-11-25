"""HTTP transport used by :class:`humblebundle.HumbleBundleClient`.

The transport wraps :mod:`requests` with the behaviour a scraper needs:

* a browser-like ``User-Agent`` and ``Accept`` header set;
* a configurable timeout;
* bounded retries with exponential backoff for transient failures
  (connection errors and the 429/5xx status codes);
* HTML/text responses only -- JSON parsing is done elsewhere.

:meth:`HttpClient.post_text` uses :mod:`http.client` instead of
:mod:`requests`: Cloudflare fronts humblebundle.com and answers the
``requests``/``urllib3`` TLS fingerprint with HTTP 403 on the Next.js
server-action endpoint, while the standard library client is accepted.

A custom :class:`requests.Session` can be supplied, and the ``source``
argument of the client accepts any object with a compatible ``get_text``
method, which keeps the whole library testable without patching globals.
"""

from __future__ import annotations

import contextlib
import http.client
import itertools
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any
from urllib.parse import urlsplit

import requests

from ._values import BASE_URL
from .exceptions import FetchError, RateLimitError

__all__ = ["DEFAULT_HEADERS", "DEFAULT_USER_AGENT", "HttpClient", "iter_session_bytes"]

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

#: Makes every multipart boundary unique within the process.
_BOUNDARY_COUNTER = itertools.count(1)


def _retry_after(response: Any) -> str | None:
    """Return a response's ``Retry-After`` header, when it has headers."""
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    try:
        return headers.get("Retry-After")
    except AttributeError:  # pragma: no cover - defensive
        return None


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
        return self._request("GET", path_or_url)

    def iter_bytes(
        self,
        path_or_url: str,
        *,
        headers: Mapping[str, str] | None = None,
        chunk_size: int = 1 << 16,
    ) -> Iterator[bytes]:
        """Stream a response body in chunks.

        Only the *start* of the response is retried: a failure after the first
        chunk has been yielded cannot be resumed, so the caller restarts the
        transfer instead. Status handling matches :meth:`get_text`.

        Args:
            path_or_url: Absolute URL or a site-relative path.
            headers: Extra request headers.
            chunk_size: Number of bytes to yield per chunk.

        Returns:
            An iterator of byte chunks, empty chunks omitted.

        Raises:
            RateLimitError: If humblebundle.com keeps answering with HTTP 429.
            FetchError: For connection errors, timeouts and other failed
                responses.
        """
        url = self.absolute(path_or_url)
        extra = dict(headers) if headers else None
        last_error: Exception | None = None

        for attempt in range(self.retries + 1):
            try:
                response = self._session.get(
                    url,
                    stream=True,
                    timeout=self.timeout,
                    headers=extra,
                )
            except (OSError, http.client.HTTPException, requests.RequestException) as exc:
                last_error = exc
                logger.debug(
                    "download of %s could not start (attempt %d): %s", url, attempt + 1, exc
                )
                if attempt < self.retries:
                    self._sleep(self.backoff * (2**attempt))
                continue

            try:
                status = response.status_code
                if status in _RETRY_STATUS and attempt < self.retries:
                    delay = self._retry_delay(_retry_after(response), attempt)
                    logger.debug("HTTP %d from %s; retrying in %.2fs", status, url, delay)
                    self._sleep(delay)
                    continue
                if status == 429:
                    raise RateLimitError(
                        f"rate limited by humblebundle.com while downloading {url}",
                        url=url,
                        status_code=status,
                    )
                if status >= 400:
                    raise FetchError(
                        f"humblebundle.com returned HTTP {status} for {url}",
                        url=url,
                        status_code=status,
                    )
                try:
                    for chunk in response.iter_content(chunk_size):
                        if chunk:
                            yield chunk
                except (OSError, http.client.HTTPException, requests.RequestException) as exc:
                    raise FetchError(
                        f"download of {url} was interrupted: {exc}",
                        url=url,
                    ) from exc
                return
            finally:
                response.close()

        raise FetchError(
            f"could not reach humblebundle.com at {url}: {last_error}",
            url=url,
        ) from last_error

    def post_text(
        self,
        path_or_url: str,
        data: Mapping[str, str] | Iterable[tuple[str, str]],
        *,
        headers: Mapping[str, str] | None = None,
    ) -> str:
        """Send a multipart form POST and return the response body as text.

        Humble Bundle exposes its store search as a Next.js server action,
        which only accepts ``multipart/form-data`` bodies.

        Args:
            path_or_url: Absolute URL or a site-relative path such as
                ``"search?query=witcher"``.
            data: Form fields, either a mapping or an iterable of ``(name,
                value)`` pairs. Field order is preserved.
            headers: Extra request headers (for example ``next-action``).

        Returns:
            The response body.

        Raises:
            RateLimitError: If humblebundle.com keeps answering with HTTP 429.
            FetchError: For connection errors, timeouts and other failed
                responses.
        """
        pairs = data.items() if isinstance(data, Mapping) else data
        fields = [(str(name), str(value)) for name, value in pairs]
        return self._request("POST", path_or_url, files=fields, headers=headers)

    def post_body(
        self,
        path_or_url: str,
        body: str,
        *,
        content_type: str = "text/plain;charset=UTF-8",
        headers: Mapping[str, str] | None = None,
    ) -> str:
        """Send a raw body POST and return the response body as text.

        The account pages talk to Next.js server actions whose arguments are a
        JSON array sent as ``text/plain``. Like :meth:`post_text` this uses
        :mod:`http.client`, because Cloudflare answers the ``urllib3`` TLS
        fingerprint with HTTP 403, and it adds the session cookies from the
        underlying :class:`requests.Session` so account actions authenticate.

        Args:
            path_or_url: Absolute URL or a site-relative path such as
                ``"home/library"``.
            body: The exact request body.
            content_type: ``Content-Type`` header for the body.
            headers: Extra request headers (for example ``next-action``).

        Returns:
            The response body.

        Raises:
            RateLimitError: If humblebundle.com keeps answering with HTTP 429.
            FetchError: For connection errors, timeouts and other failed
                responses.
        """
        return self._request(
            "POST",
            path_or_url,
            payload=body.encode("utf-8"),
            content_type=content_type,
            headers=headers,
        )

    def set_cookie(
        self,
        name: str,
        value: str,
        *,
        domain: str = ".humblebundle.com",
    ) -> None:
        """Store a cookie on the underlying session.

        The client uses this to answer the store's age gate, which is a plain
        cookie (``age_gate_verified_birthdate=YYYY-MM-DD``).

        Args:
            name: Cookie name.
            value: Cookie value.
            domain: Cookie domain.
        """
        self._session.cookies.set(name, value, domain=domain)

    def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        files: Iterable[tuple[str, str]] | None = None,
        payload: bytes | None = None,
        content_type: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> str:
        """Perform a request with retries and map failures to library errors."""
        url = self.absolute(path_or_url)
        last_error: Exception | None = None

        for attempt in range(self.retries + 1):
            try:
                if method == "POST" and payload is not None:
                    status, retry_after, text = self._post_raw(
                        url,
                        payload,
                        content_type or "text/plain;charset=UTF-8",
                        headers or {},
                    )
                elif method == "POST":
                    status, retry_after, text = self._post_multipart(
                        url, files or (), headers or {}
                    )
                else:
                    if headers:
                        response = self._session.get(
                            url, timeout=self.timeout, headers=dict(headers)
                        )
                    else:
                        response = self._session.get(url, timeout=self.timeout)
                    status, retry_after, text = (
                        response.status_code,
                        response.headers.get("Retry-After"),
                        response.text,
                    )
            except (OSError, http.client.HTTPException, requests.RequestException) as exc:
                last_error = exc
                logger.debug("request to %s failed (attempt %d): %s", url, attempt + 1, exc)
            else:
                if status in _RETRY_STATUS and attempt < self.retries:
                    delay = self._retry_delay(retry_after, attempt)
                    logger.debug("HTTP %d from %s; retrying in %.2fs", status, url, delay)
                    self._sleep(delay)
                    continue

                if status == 429:
                    raise RateLimitError(
                        f"rate limited by humblebundle.com while fetching {url}",
                        url=url,
                        status_code=status,
                    ) from None
                if status >= 400:
                    raise FetchError(
                        f"humblebundle.com returned HTTP {status} for {url}",
                        url=url,
                        status_code=status,
                    )
                return text

            if attempt < self.retries:
                self._sleep(self.backoff * (2**attempt))

        raise FetchError(
            f"could not reach humblebundle.com at {url}: {last_error}",
            url=url,
        ) from last_error

    def _post_multipart(
        self,
        url: str,
        fields: Iterable[tuple[str, str]],
        headers: Mapping[str, str],
    ) -> tuple[int, str | None, str]:
        """POST ordered multipart fields and return status, retry hint and body.

        Cloudflare rejects the TLS fingerprint of ``requests``/``urllib3`` on
        the Next.js server-action endpoint (it answers 403 to an otherwise
        identical request), so this path uses :mod:`http.client`. The body is
        still built as ``multipart/form-data`` because that is the only encoding
        the action accepts.
        """
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"

        boundary = f"----humblebundlepy{next(_BOUNDARY_COUNTER)}"
        chunks: list[str] = []
        for name, value in fields:
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
            )
        chunks.append(f"--{boundary}--\r\n")
        body = "".join(chunks).encode("utf-8")
        return self._post_raw(url, body, f"multipart/form-data; boundary={boundary}", headers)

    def _post_raw(
        self,
        url: str,
        body: bytes,
        content_type: str,
        headers: Mapping[str, str],
    ) -> tuple[int, str | None, str]:
        """POST ``body`` with :mod:`http.client` and return status, retry hint and text.

        Cloudflare answers HTTP 403 to the ``requests``/``urllib3`` TLS
        fingerprint on the Next.js server-action endpoint, so every action POST
        goes through the standard library client. The session cookies are copied
        from the :class:`requests.Session` because this path bypasses it.
        """
        parts = urlsplit(url)
        path = parts.path or "/"
        if parts.query:
            path = f"{path}?{parts.query}"

        request_headers = {
            "User-Agent": self._session.headers.get("User-Agent", DEFAULT_USER_AGENT),
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            **headers,
        }
        cookie_header = self._cookie_header()
        if cookie_header:
            request_headers.setdefault("Cookie", cookie_header)

        connection_class = (
            http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        )
        connection = connection_class(parts.netloc, timeout=self.timeout)
        try:
            connection.request("POST", path, body=body, headers=request_headers)
            response = connection.getresponse()
            return (
                response.status,
                response.getheader("Retry-After"),
                response.read().decode("utf-8", "replace"),
            )
        finally:
            connection.close()

    def _cookie_header(self) -> str:
        """Return the session cookies as a ``Cookie`` header value."""
        try:
            pairs = list(self._session.cookies.items())
        except (AttributeError, TypeError):  # pragma: no cover - defensive
            return ""
        return "; ".join(f"{name}={value}" for name, value in pairs)

    def _retry_delay(self, retry_after: str | None, attempt: int) -> float:
        """Return the delay before retrying, honouring ``Retry-After``."""
        if retry_after:
            try:
                return max(0.0, float(retry_after))
            except ValueError:
                pass
        return self.backoff * (2**attempt)

    def close(self) -> None:
        """Close the underlying session."""
        self._session.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()


def iter_session_bytes(
    session: Any,
    url: str,
    *,
    timeout: float = 30.0,
    retries: int = 0,
    backoff: float = 0.5,
    chunk_size: int = 1 << 16,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[bytes]:
    """Stream ``url`` through a bare :class:`requests.Session`.

    A ``source`` passed to a client may be a plain session wrapper rather than
    an :class:`HttpClient`, in which case there is no ``iter_bytes`` to use.
    This adapter applies the same retry policy for the start of the response so
    such a caller still gets backoff and ``Retry-After`` handling.

    Args:
        session: An object with a ``requests``-compatible ``get`` method.
        url: Absolute URL to stream.
        timeout: Per-request timeout in seconds.
        retries: Number of additional attempts to start the response.
        backoff: Base delay in seconds for exponential backoff.
        chunk_size: Number of bytes to yield per chunk.
        sleep: Sleep function, injected for tests.

    Returns:
        An iterator of byte chunks, empty chunks omitted.

    Raises:
        RateLimitError: If the CDN keeps answering with HTTP 429.
        FetchError: For connection errors, timeouts and other failed responses.
    """
    last_error: Exception | None = None

    for attempt in range(retries + 1):
        try:
            response = session.get(url, stream=True, timeout=timeout)
        except (OSError, http.client.HTTPException, requests.RequestException) as exc:
            last_error = exc
            logger.debug("download of %s could not start (attempt %d): %s", url, attempt + 1, exc)
            if attempt < retries:
                sleep(backoff * (2**attempt))
            continue

        try:
            status = response.status_code
            retry_after = _retry_after(response)
            if status in _RETRY_STATUS and attempt < retries:
                delay = backoff * (2**attempt)
                if retry_after:
                    with contextlib.suppress(ValueError):
                        delay = max(0.0, float(retry_after))
                logger.debug("HTTP %d from %s; retrying in %.2fs", status, url, delay)
                sleep(delay)
                continue
            if status == 429:
                raise RateLimitError(
                    f"rate limited by humblebundle.com while downloading {url}",
                    url=url,
                    status_code=status,
                )
            if status >= 400:
                raise FetchError(
                    f"humblebundle.com returned HTTP {status} for {url}",
                    url=url,
                    status_code=status,
                )
            try:
                for chunk in response.iter_content(chunk_size):
                    if chunk:
                        yield chunk
            except (OSError, http.client.HTTPException, requests.RequestException) as exc:
                raise FetchError(
                    f"download of {url} was interrupted: {exc}",
                    url=url,
                ) from exc
            return
        finally:
            response.close()

    raise FetchError(
        f"could not reach humblebundle.com at {url}: {last_error}",
        url=url,
    ) from last_error
