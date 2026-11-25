"""Tests for the synchronous client, using an in-memory page source."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from conftest import FakeSource, feed_page, make_page
from humblebundle import (
    Bundle,
    BundleNotFoundError,
    Category,
    FetchError,
    HumbleBundleClient,
    PageDataError,
)
from test_auth import StubManager

BUNDLE_VALUE = {
    "productKey": "survivalfittest_bundle",
    "title": "Survival Fittest",
    "url": "/games/survival-fittest",
    "slug": "survival-fittest",
    "productType": "bundle",
    "category": "games",
    "itemsCount": 5,
    "includedItemTitles": ["Item A", "Item B"],
    "displayPrice": {
        "currentPrice": {"amount": 12.5, "currencyCode": "USD"},
        "basePrice": {"centAmount": 2500, "fractionDigits": 2, "currencyCode": "USD"},
        "isSale": True,
    },
    "endDate": "2026-12-01T18:00:00Z",
    "platforms": ["windows"],
    "deliveryMethods": ["steam"],
    "value": {"amount": 120.0, "currencyCode": "USD"},
}

ITEM_A = {
    "key": "item-a",
    "title": "Item A",
    "description": "Description A",
    "msrp": {"amount": 30.0, "currencyCode": "USD"},
    "developers": [{"name": "Dev A"}],
    "publishers": [{"name": "Pub A"}],
    "deliveryMethods": ["steam"],
    "platforms": ["windows", "linux"],
    "bundleType": "game",
    "thumbnailImageUrl": "https://img.example/a.png",
    "carousel": [
        {"imageUrl": "https://img.example/a-1.png"},
        {"videoUrl": "https://video.example/a.mp4"},
    ],
    "tpkdSkus": ["sku-a"],
}

ITEM_B = {
    "key": "item-b",
    "title": "Item B",
    "msrp": {"centAmount": 1000, "fractionDigits": 2, "currencyCode": "USD"},
    "developers": ["Dev B"],
    "platforms": ["windows"],
}

DETAIL_PAYLOAD = {
    "slug": "survival-fittest",
    "title": "Survival Fittest",
    "description": "A bundle",
    "headline": "Hurry",
    "bundleType": "games",
    "bundleTypes": ["games"],
    "value": {"amount": 120.0, "currencyCode": "USD"},
    "endDate": "2026-12-01T18:00:00Z",
    "tiers": [
        {
            "id": "tier-1",
            "sku": "sku-1",
            "price": {"amount": 10.0, "currencyCode": "USD"},
            "bundleItems": [ITEM_A, ITEM_B],
        },
        {
            "id": "tier-2",
            "sku": "sku-2",
            "bundleItems": [ITEM_B, "an-item-reference"],
        },
    ],
}


def detail_page(payload: dict | None = None) -> str:
    return make_page([payload if payload is not None else DETAIL_PAYLOAD])


def test_bundles_defaults_to_games(source_factory) -> None:
    source = source_factory({"games": feed_page(BUNDLE_VALUE)})
    client = HumbleBundleClient(source=source)

    bundles = client.bundles()

    assert source.calls == ["games"]
    assert len(bundles) == 1
    bundle = bundles["survivalfittest_bundle"]
    assert isinstance(bundle, Bundle)
    assert bundle.title == "Survival Fittest"
    assert bundle.price is not None and bundle.price.amount == 12.5
    assert bundle.base_price is not None and bundle.base_price.amount == 25.0
    assert bundle.retail_value is not None and bundle.retail_value.amount == 120.0
    assert bundle.currency == "USD"
    assert bundle.url == "https://www.humblebundle.com/games/survival-fittest"
    assert bundle.items_count == 5
    assert bundle.included_item_titles == ("Item A", "Item B")
    assert bundle.on_sale is True
    assert bundle.end_date == datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
    assert bundle.is_expired is False
    assert bundle.supports("WINDOWS") is True


def test_bundles_merges_categories(source_factory) -> None:
    other = dict(BUNDLE_VALUE, productKey="books_bundle", slug="books-bundle", title="Books")
    source = source_factory({"games": feed_page(BUNDLE_VALUE), "books": feed_page(other)})
    client = HumbleBundleClient(source=source)

    bundles = client.bundles(["games", Category.BOOKS])

    assert source.calls == ["games", "books"]
    assert set(bundles) == {"survivalfittest_bundle", "books_bundle"}


def test_bundles_all_category_reads_combined_feed(source_factory) -> None:
    source = source_factory({"bundles": feed_page(BUNDLE_VALUE)})

    HumbleBundleClient(source=source).bundles(Category.ALL)

    assert source.calls == ["bundles"]


def test_bundles_skips_non_product_feed_entries(source_factory) -> None:
    source = source_factory(
        {
            "games": make_page(
                [
                    {
                        "feedItems": [
                            {"value": {"title": "Editorial only"}},
                            {"value": None},
                            {"value": {"title": "No key"}},
                            {"value": BUNDLE_VALUE},
                        ]
                    }
                ]
            )
        }
    )

    bundles = HumbleBundleClient(source=source).bundles()

    assert list(bundles) == ["survivalfittest_bundle"]


def test_bundles_to_dict_is_json_serialisable(source_factory) -> None:
    source = source_factory({"games": feed_page(BUNDLE_VALUE)})

    data = HumbleBundleClient(source=source).bundles().to_dict()

    assert json.loads(json.dumps(data))["survivalfittest_bundle"]["price"]["amount"] == 12.5


def test_bundle_fetches_detail_and_parses_tiers(source_factory) -> None:
    source = source_factory({"games/survival-fittest": detail_page()})
    client = HumbleBundleClient(source=source)

    bundle = client.bundle("survival-fittest")

    assert source.calls == ["games/survival-fittest"]
    assert bundle.key == "survival-fittest"
    assert bundle.title == "Survival Fittest"
    assert bundle.description == "A bundle"
    assert bundle.headline == "Hurry"
    assert bundle.url == "https://www.humblebundle.com/games/survival-fittest"
    assert len(bundle.tiers) == 2

    first = bundle.tiers[0]
    assert first.key == "tier-1"
    assert first.price is not None and first.price.amount == 10.0
    assert [item.key for item in first.items] == ["item-a", "item-b"]

    item = first.items[0]
    assert item.title == "Item A"
    assert item.developers == ("Dev A",)
    assert item.publishers == ("Pub A",)
    assert item.msrp is not None and item.msrp.amount == 30.0
    assert item.media == (
        "https://img.example/a-1.png",
        "https://video.example/a.mp4",
    )
    assert item.tier_key == "tier-1"
    assert item.tier_sku == "sku-1"
    assert item.Title == "Item A"
    assert item.currency == "USD"

    # A string entry in a tier is skipped, not treated as an item.
    assert [item.key for item in bundle.tiers[1].items] == ["item-b"]


def test_bundle_page_items_are_flattened_and_deduplicated(source_factory) -> None:
    source = source_factory({"games/survival-fittest": detail_page()})
    client = HumbleBundleClient(source=source)
    bundle = client.bundle("survival-fittest")

    items = client.items(bundle)

    assert source.calls == ["games/survival-fittest"]  # tiers reused, no extra request
    assert list(items) == ["item-a", "item-b"]
    assert items["item-b"].tier_key == "tier-2"  # last tier wins


def test_bundle_items_method_uses_attached_client(source_factory) -> None:
    source = source_factory({"games/survival-fittest": detail_page()})
    bundle = HumbleBundleClient(source=source).bundle("survival-fittest")

    items = bundle.items()

    assert set(items) == {"item-a", "item-b"}
    assert source.calls == ["games/survival-fittest"]


def test_items_for_feed_bundle_fetches_product_url(source_factory) -> None:
    url = "https://www.humblebundle.com/games/survival-fittest"
    source = source_factory({"games": feed_page(BUNDLE_VALUE), url: detail_page()})
    client = HumbleBundleClient(source=source)
    bundle = client.bundles().first

    assert bundle is not None
    items = client.items(bundle)

    assert source.calls == ["games", url]
    assert set(items) == {"item-a", "item-b"}


@pytest.mark.parametrize(
    "target, expected",
    [
        ("survival-fittest", "games/survival-fittest"),
        ("/survival-fittest", "games/survival-fittest"),
        ("books/some-bundle", "books/some-bundle"),
        ("https://www.humblebundle.com/games/x", "https://www.humblebundle.com/games/x"),
    ],
)
def test_bundle_target_normalisation(source_factory, target: str, expected: str) -> None:
    source = source_factory({expected: detail_page()})

    HumbleBundleClient(source=source).bundle(target)

    assert source.calls == [expected]


def test_empty_bundle_slug_is_rejected(source_factory) -> None:
    client = HumbleBundleClient(source=source_factory({}))

    with pytest.raises(ValueError, match="slug or URL"):
        client.bundle("")


def test_page_without_flight_payload_raises(source_factory) -> None:
    client = HumbleBundleClient(source=source_factory({"games": "<html></html>"}))

    with pytest.raises(PageDataError, match="RSC payload"):
        client.bundles()


def test_page_without_feed_block_raises(source_factory) -> None:
    client = HumbleBundleClient(source=source_factory({"games": make_page([{"unrelated": 1}])}))

    with pytest.raises(PageDataError, match="bundle feed"):
        client.bundles()


def test_page_without_bundle_detail_raises(source_factory) -> None:
    client = HumbleBundleClient(source=source_factory({"games/x": make_page([{"unrelated": 1}])}))

    with pytest.raises(BundleNotFoundError, match="bundle data"):
        client.bundle("x")


class NotFoundSource(FakeSource):
    """A source that answers 404 for pages it does not have."""

    def get_text(self, path_or_url: str) -> str:
        self.calls.append(path_or_url)
        if path_or_url in self.pages:
            return self.pages[path_or_url]
        raise FetchError(f"HTTP 404 for {path_or_url}", url=path_or_url, status_code=404)


def test_a_bundle_key_opens_the_bundle(source_factory) -> None:
    """The key printed by ``bundles`` works, so no one has to derive the slug."""
    page_url = "https://www.humblebundle.com/games/survival-fittest"
    source = NotFoundSource({"games": feed_page(BUNDLE_VALUE), page_url: detail_page()})
    client = HumbleBundleClient(source=source)

    bundle = client.bundle("survivalfittest_bundle")

    assert bundle.slug == "survival-fittest"
    assert source.calls == ["games/survivalfittest_bundle", "games", page_url]


def test_a_bundle_title_opens_the_bundle() -> None:
    """A title is unique enough to resolve, and friendlier than a key."""
    page_url = "https://www.humblebundle.com/games/survival-fittest"
    source = NotFoundSource({"games": feed_page(BUNDLE_VALUE), page_url: detail_page()})
    client = HumbleBundleClient(source=source)

    assert client.bundle("survival fittest").slug == "survival-fittest"


def test_an_unknown_bundle_name_keeps_the_original_error() -> None:
    """Nothing matched, so the caller sees the real failure, not a lookup error."""
    source = NotFoundSource({"games": feed_page(BUNDLE_VALUE)})
    client = HumbleBundleClient(source=source)

    with pytest.raises(FetchError, match="404"):
        client.bundle("no-such-bundle")


def test_choices_parses_products_and_media(source_factory) -> None:
    page = make_page(
        [
            {
                "subscriptionProducts": [
                    {
                        "id": "game-1",
                        "title": "Game One",
                        "description": "One",
                        "thumbnail": "https://img.example/g1.png",
                        "displayPrice": {
                            "currentPrice": {"amount": 11.99, "currencyCode": "USD"},
                            "isSale": True,
                        },
                        "developers": [{"name": "Dev One"}],
                        "genres": ["Action", "Indie"],
                        "deliveryMethods": ["steam"],
                        "platforms": ["windows"],
                        "url": "https://www.humblebundle.com/games/game-1",
                        "productType": "game",
                        "endDate": "2026-12-02T18:00:00Z",
                    }
                ],
                "mediaItems": [
                    {"title": "Game One", "imageUrl": "https://img.example/1.png"},
                    {"title": "Another", "imageUrl": "https://img.example/2.png"},
                ],
            }
        ]
    )
    source = source_factory({"membership": page})

    choice = HumbleBundleClient(source=source).choices(month="November", year=2026)

    assert source.calls == ["membership"]
    assert choice.month == "November"
    assert choice.year == 2026
    assert choice.url == "https://www.humblebundle.com/membership"
    assert list(choice) == ["game-1"]

    game = choice["game-1"]
    assert game.title == "Game One"
    assert game.price is not None and game.price.amount == 11.99
    assert game.developers == ("Dev One",)
    assert game.genres == ("Action", "Indie")
    assert game.media == ("https://img.example/1.png",)
    assert game.end_date == datetime(2026, 12, 2, 18, tzinfo=timezone.utc)
    assert game.on_sale is True
    assert choice.to_dict()["games"]["game-1"]["title"] == "Game One"


def test_choices_ignores_malformed_products(source_factory) -> None:
    page = make_page([{"subscriptionProducts": [None, {}, {"title": "no id"}], "mediaItems": []}])
    client = HumbleBundleClient(source=source_factory({"membership": page}))

    choice = client.choices()

    assert len(choice) == 0
    assert choice.month is not None
    assert choice.year is not None


def test_authenticated_client_validates_without_a_session(source_factory) -> None:
    client = HumbleBundleClient(source=source_factory({}))

    assert client.auth is None
    assert client.auth_status().valid is False


def test_client_context_manager_closes_source() -> None:
    closed: list[bool] = []

    class Closable:
        def get_text(self, path_or_url: str) -> str:  # pragma: no cover - unused
            raise AssertionError

        def close(self) -> None:
            closed.append(True)

    with HumbleBundleClient(source=Closable()):
        pass

    assert closed == [True]


def test_authenticated_client_can_hold_the_session_open() -> None:
    """``keep_alive=True`` is forwarded, so a long-running client stays signed in."""
    client = HumbleBundleClient.authenticated("me@example.com", "hunter2", keep_alive=True)

    assert client.auth is not None
    assert client.auth._keep_alive is True
    client.close()


def test_authenticated_client_is_not_kept_alive_by_default() -> None:
    """A one-shot command must not leave a background thread behind."""
    client = HumbleBundleClient.authenticated("me@example.com", "hunter2")

    assert client.auth is not None
    assert client.auth._keep_alive is False
    client.close()


def test_close_stops_the_session_manager() -> None:
    """Closing the client releases the keep-alive thread as well as the transport."""
    manager = StubManager()
    client = HumbleBundleClient(source=FakeSource({}), auth=manager)
    assert manager._stop.is_set() is False

    client.close()

    assert manager._stop.is_set() is True
