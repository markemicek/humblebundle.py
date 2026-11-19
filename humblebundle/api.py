"""
Low-level access to humblebundle.com.

Humble Bundle has moved to a Next.js (App Router) front end. Pages no longer
ship their data in ``<script id="..." type="application/json">`` islands; the
data now lives in the React Server Components "flight" payload that Next.js
streams into the HTML document. The helpers here fetch a page, pull that
payload out and hand back the plain Python objects it contains.
"""

import logging

import requests

from ._rsc import extract_flight, find_dict, parse_flight, resolve
from .logger import Logger

BASE_URL = "https://www.humblebundle.com"

TIMEOUT = 30

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

session = requests.Session()
session.headers.update(DEFAULT_HEADERS)


class HumbleBundleError(RuntimeError):
    """Raised when a page does not contain the data we expect."""


def _absolute(path_or_url):
    """Turn a site-relative path into an absolute URL (``None`` stays ``None``)."""
    if not path_or_url:
        return None
    if path_or_url.startswith("http"):
        return path_or_url
    return f"{BASE_URL}/{path_or_url.lstrip('/')}"


def _fetch_page(path_or_url, timeout=TIMEOUT):
    """
    Fetch a page and return its resolved flight rows.

    Args:
        path_or_url (str): Absolute URL or a path such as ``'games'``.
        timeout (int): Request timeout in seconds.

    Returns:
        dict: Row id -> resolved value.
    """
    url = _absolute(path_or_url)
    response = session.get(url, timeout=timeout)
    response.raise_for_status()

    flight = extract_flight(response.text)
    if not flight:
        raise HumbleBundleError(f"{url} did not contain any page data")
    return resolve(parse_flight(flight))


def _find(rows, predicate, scoring=None, description="page data"):
    """Return the best matching object in ``rows`` or raise."""
    found = find_dict(rows, predicate, scoring=scoring)
    if found is None:
        raise HumbleBundleError(f"could not find the expected {description}")
    return found


def _money(price):
    """
    Convert a money object into a float.

    humblebundle.com uses two shapes: ``{'amount': 19.99}`` and
    ``{'centAmount': 1999, 'fractionDigits': 2}``.
    """
    if not isinstance(price, dict):
        return price
    if "centAmount" in price:
        digits = price.get("fractionDigits", 2)
        return round(price["centAmount"] / (10 ** digits), 2)
    return price.get("amount")


@Logger(logging.ERROR)
def _get_bundles(bundle):
    """
    Return the bundle feed for a category.

    Args:
        bundle (str): ``'games'``, ``'books'``, ``'software'``, ``'bundles'``
            or ``'all'``.

    Returns:
        dict: The feed block. Its ``feedItems`` list holds the bundles, each
        shaped ``{'relationTo': 'algolia-hit', 'value': {...}}``.
    """
    bundle = (bundle or "games").lower()
    path = "bundles" if bundle in ("bundles", "all") else bundle
    rows = _fetch_page(path)
    return _find(
        rows,
        lambda node: isinstance(node.get("feedItems"), list),
        scoring=lambda node: len(node["feedItems"]),
        description=f"{path} bundle feed",
    )


@Logger(logging.ERROR)
def _get_choice(month=None, year=None):
    """
    Return the Humble Choice block for the current month.

    ``month``/``year`` are accepted for backwards compatibility only: Humble
    removed the per-month pages, so only the current month is available.

    Returns:
        dict: The "Choice Carousel" block. Its ``subscriptionProducts`` list
        holds this month's games.
    """
    rows = _fetch_page("membership")
    return _find(
        rows,
        lambda node: isinstance(node.get("subscriptionProducts"), list),
        scoring=lambda node: len(node["subscriptionProducts"]),
        description="Humble Choice products",
    )


def _looks_like_bundle_detail(node):
    """True when ``node`` is the bundle detail object for a single bundle."""
    tiers = node.get("tiers")
    if isinstance(tiers, list) and tiers:
        first = tiers[0]
        return isinstance(first, dict) and "bundleItems" in first
    return "bundleType" in node and "slug" in node


@Logger(logging.ERROR)
def _get_bundle_games(url):
    """
    Return the detail block for a single bundle page.

    Args:
        url (str): Absolute or relative URL of a bundle, e.g.
            ``'games/survival-fittest'``.

    Returns:
        dict: The bundle, including a ``tiers`` list whose entries hold
        ``bundleItems`` (the games/books/software in that tier).
    """
    rows = _fetch_page(url)
    return _find(
        rows,
        _looks_like_bundle_detail,
        scoring=lambda node: len(node.get("tiers") or []) + len(node),
        description=f"bundle data for {url}",
    )


class _Login():
    session = requests.Session()

    @classmethod
    @Logger(logging.ERROR)
    def login(self, username: str, password: str, google_auth: str = None, recaptcha_challenge: str = None, recaptcha_response: str = None):
        url = 'https://www.humblebundle.com'
        loginURL = 'https://www.humblebundle.com/login'
        headers = {
            'Accept': 'application/json',
            'Accept-Charset': 'utf-8',
            'Keep-Alive': 'true',
            'X-Requested-By': 'hb_android_app',
            'User-Agent': 'Apache-HttpClient/UNAVAILABLE (java 1.4)'
            }
        
        payload = {
            'username': username,
            'password': password,
            'authy_token': google_auth,
            'recaptcha_challenge_field': recaptcha_challenge,
            'recaptcha_response_field': recaptcha_response
            }
        self.session.get(url)
        response = self.session.post(url=loginURL,headers=headers, data=payload)
        return response