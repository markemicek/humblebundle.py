"""Tests for the typed models."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from datetime import datetime, timezone

import pytest

from humblebundle import (
    Bundle,
    BundleItem,
    Category,
    ChoiceGame,
    HumbleChoice,
    LibraryKind,
    Money,
    ProductCollection,
    Tier,
    describe_models,
)


@pytest.mark.parametrize(
    "payload, expected",
    [
        (None, None),
        (12.5, Money(12.5, None)),
        ("19.99", Money(19.99, None)),
        ({"amount": 19.99}, Money(19.99, None)),
        ({"amount": 19.99, "currencyCode": "USD"}, Money(19.99, "USD")),
        ({"centAmount": 1999, "fractionDigits": 2, "currencyCode": "EUR"}, Money(19.99, "EUR")),
        ({"centAmount": 1999}, Money(19.99, None)),
        ({"currencyCode": "USD"}, Money(None, "USD")),
        ({"centAmount": "bad"}, Money(None, None)),
        (True, None),
    ],
)
def test_money_from_payload(payload: object, expected: Money | None) -> None:
    assert Money.from_payload(payload) == expected


def test_money_behaviour() -> None:
    price = Money(19.5, "USD")

    assert float(price) == 19.5
    assert bool(price) is True
    assert str(price) == "19.50 USD"
    assert price.to_dict() == {"amount": 19.5, "currency": "USD"}
    assert bool(Money()) is False


def test_category_coerce() -> None:
    assert Category.coerce(None) is Category.GAMES
    assert Category.coerce("books") is Category.BOOKS
    assert Category.coerce("ALL") is Category.ALL
    assert Category.coerce(Category.SOFTWARE) is Category.SOFTWARE

    with pytest.raises(ValueError, match="unknown bundle category"):
        Category.coerce("movies")


def test_library_kind_coerce() -> None:
    """The default is everything, and both spellings of a kind are accepted."""
    assert LibraryKind.coerce(None) is LibraryKind.BOTH
    assert LibraryKind.coerce("") is LibraryKind.BOTH
    assert LibraryKind.coerce("none") is LibraryKind.BOTH
    assert LibraryKind.coerce("all") is LibraryKind.BOTH
    assert LibraryKind.coerce("purchases") is LibraryKind.PURCHASED
    assert LibraryKind.coerce("BUNDLES") is LibraryKind.BUNDLE
    assert LibraryKind.coerce(LibraryKind.BUNDLE) is LibraryKind.BUNDLE

    with pytest.raises(ValueError, match="unknown library kind"):
        LibraryKind.coerce("by-vibes")


def test_product_mapping_protocol() -> None:
    bundle = Bundle(key="b", title="Bundle", raw={"secret": True})

    assert bundle.name == "b"
    assert bundle["title"] == "Bundle"
    assert "title" in bundle
    assert bundle.get("missing", "fallback") == "fallback"
    assert "raw" not in bundle
    assert dict(bundle)["title"] == "Bundle"
    assert json.loads(json.dumps(bundle.to_dict()))["title"] == "Bundle"

    with pytest.raises(KeyError):
        bundle["raw"]

    with pytest.raises(FrozenInstanceError):
        bundle.title = "mutated"  # type: ignore[misc]


def test_to_dict_serialises_nested_values() -> None:
    item = BundleItem(key="i", title="Item", msrp=Money(30.0, "USD"))
    bundle = Bundle(
        key="b",
        title="Bundle",
        price=Money(9.99, "USD"),
        end_date=datetime(2026, 12, 1, 18, tzinfo=timezone.utc),
        tiers=(Tier(key="t", price=Money(5, "USD"), items=(item,)),),
        included_item_titles=("Item",),
    )

    data = bundle.to_dict()

    assert data["price"] == {"amount": 9.99, "currency": "USD"}
    assert data["end_date"] == "2026-12-01T18:00:00+00:00"
    assert data["included_item_titles"] == ["Item"]
    assert data["tiers"][0]["items"][0]["key"] == "i"
    assert json.loads(json.dumps(data))["tiers"][0]["price"]["amount"] == 5.0


def test_bundle_helpers() -> None:
    bundle = Bundle(
        key="b",
        title="Bundle",
        platforms=("Windows", "linux"),
        end_date=datetime(2000, 1, 1, tzinfo=timezone.utc),
        price=Money(5, "USD"),
        tiers=(Tier(key="t"),),
    )

    assert bundle.supports("windows") is True
    assert bundle.supports("mac") is False
    assert bundle.is_expired is True
    assert bundle.currency == "USD"
    assert bundle.highlights == ()
    assert bundle.bundles_sold is None

    assert Bundle(key="c").is_expired is None


def test_bundle_stepin_alias_emits_deprecation_warning() -> None:
    class MaybeClient:
        def items(self, bundle: Bundle) -> ProductCollection[BundleItem]:
            return ProductCollection({"x": BundleItem(key="x")})

    bundle = Bundle(key="b", _client=MaybeClient())

    with pytest.warns(DeprecationWarning):
        items = bundle.stepin()

    assert list(items) == ["x"]


def test_product_collection_behaviour() -> None:
    first = Bundle(key="survival-a", title="Survival A")
    second = Bundle(key="other", title="Other")
    collection = ProductCollection({"survival-a": first, "other": second})

    assert len(collection) == 2
    assert collection["other"] is second
    assert collection.first is first
    assert collection.titles == {"survival-a": "Survival A", "other": "Other"}
    assert list(collection.search("SURVIVAL")) == ["survival-a"]
    assert list(collection.search("")) == ["survival-a", "other"]
    assert "items" in repr(collection)
    assert collection.to_dict()["other"]["title"] == "Other"


def test_humble_choice_is_a_mapping() -> None:
    game = ChoiceGame(key="g", title="Game", price=Money(12, "USD"))
    choice = HumbleChoice(month="November", year=2026, games={"g": game})

    assert len(choice) == 1
    assert choice["g"] is game
    assert list(choice) == ["g"]
    assert dict(choice)["g"] is game
    assert choice.to_dict()["games"]["g"]["title"] == "Game"
    assert choice.to_dict()["month"] == "November"


def test_choice_game_currency() -> None:
    assert ChoiceGame(key="g", price=Money(1, "GBP")).currency == "GBP"
    assert ChoiceGame(key="g").currency is None


def test_describe_models_is_json_serialisable() -> None:
    schema = describe_models()

    assert schema["categories"] == ["games", "books", "software", "bundles", "all"]
    assert schema["models"]["Bundle"]["fields"]["price"]["description"]
    assert schema["models"]["HumbleChoice"]["fields"]["games"]["type"] == "Mapping[str, ChoiceGame]"
    json.dumps(schema)
