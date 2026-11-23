"""Tests for the module-level convenience helpers."""

from __future__ import annotations

from typing import cast

import pytest

import humblebundle
from humblebundle import Bundle, HumbleBundleClient, ProductCollection, get


class FakeClient:
    def __init__(self, products: ProductCollection) -> None:
        self.products = products
        self.closed = False

    def bundles(self, categories=None):
        return self.products

    def bundle(self, slug):
        return self.products.first

    def items(self, bundle_or_slug):
        return self.products

    def choices(self, month=None, year=None):
        return None

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def isolated_client():
    """Ensure each test starts and ends with no shared client."""
    get.reset_default_client()
    yield
    get.reset_default_client()


def test_default_client_is_cached_per_thread() -> None:
    first = get.default_client()
    second = get.default_client()

    assert first is second
    assert isinstance(first, HumbleBundleClient)


def test_set_default_client_is_used_by_helpers() -> None:
    fake = FakeClient(ProductCollection({"b": Bundle(key="b", title="B")}))
    get.set_default_client(cast(HumbleBundleClient, fake))

    assert list(get.bundles("games")) == ["b"]
    assert get.bundle("b").key == "b"
    assert list(get.items("b")) == ["b"]
    assert get.choices() is None


def test_reset_default_client_closes_client() -> None:
    fake = FakeClient(ProductCollection())
    client = cast(HumbleBundleClient, fake)
    get.set_default_client(client)

    get.reset_default_client()

    assert fake.closed is True
    assert get.default_client() is not client


def test_module_exports() -> None:
    assert humblebundle.get is get
    assert humblebundle.bundles is get.bundles
    assert humblebundle.items is get.items
    assert humblebundle.choices is get.choices
    assert humblebundle.bundle is get.bundle
    assert humblebundle.__version__


def test_public_api_is_documented() -> None:
    for name in humblebundle.__all__:
        assert getattr(humblebundle, name) is not None, name

    for name in ("HumbleBundleClient", "AsyncHumbleBundleClient", "Bundle", "Money"):
        exported = getattr(humblebundle, name)
        assert exported.__doc__, f"{name} has no docstring"
