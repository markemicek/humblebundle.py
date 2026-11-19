"""
HumbleBundle Unofficial Client

This package provides a client interface to interact with the HumbleBundle
website. It retrieves bundle listings, the items inside a bundle, and the
current month's Humble Choice games.

Modules:
    get: Bundle and Humble Choice helpers.

Usage:
    import humblebundle

    bundles = humblebundle.get.bundles(['games'])
    items = bundles['survivalfittest_bundle'].stepin()
    choices = humblebundle.get.choices()
"""
from . import get
from ._get import bundle, bundles, choices
from .api import HumbleBundleError

__version__ = "0.2.0"

__all__ = [
    "get",
    "bundles",
    "bundle",
    "choices",
    "HumbleBundleError",
    "__version__",
]