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
from ._get import bundle, bundles, choices

__all__ = ["bundles", "bundle", "choices"]
