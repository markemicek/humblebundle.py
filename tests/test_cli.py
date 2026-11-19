"""Tests for the command line interface."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pytest

import humblebundle.cli as cli
from humblebundle import (
    Bundle,
    BundleItem,
    ChoiceGame,
    FetchError,
    HumbleChoice,
    Money,
    ProductCollection,
    Store,
    StoreProduct,
    StoreProductDetail,
    StoreSearch,
    StoreSection,
)

BUNDLES = ProductCollection(
    {
        "bundle-b": Bundle(
            key="bundle-b",
            title="Bundle B",
            price=Money(9.99, "USD"),
            end_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
        ),
        "bundle-a": Bundle(key="bundle-a", title="Bundle A", price=Money(1.0, "USD")),
    }
)

ITEMS = ProductCollection(
    {
        "item-a": BundleItem(key="item-a", title="Item A", msrp=Money(30.0, "USD")),
        "item-b": BundleItem(key="item-b", title="Item B"),
    }
)


class FakeClient:
    def __init__(
        self,
        *,
        products=None,
        choice=None,
        error=None,
        store=None,
        product=None,
        search=None,
    ) -> None:
        self.products = products if products is not None else BUNDLES
        self.choice = choice
        self.error = error
        self._store = store
        self._product = product
        self._search = search
        self.calls: list[tuple] = []

    def _maybe_raise(self) -> None:
        if self.error is not None:
            raise self.error

    def bundles(self, categories=None):
        self.calls.append(("bundles", categories))
        self._maybe_raise()
        return self.products

    def bundle(self, slug):
        self.calls.append(("bundle", slug))
        self._maybe_raise()
        return self.products.first

    def items(self, bundle_or_slug):
        self.calls.append(("items", bundle_or_slug))
        self._maybe_raise()
        return self.products if self.products is ITEMS else ITEMS

    def choices(self, month=None, year=None):
        self.calls.append(("choices", month, year))
        self._maybe_raise()
        return self.choice or HumbleChoice(games={})

    def store(self, path_or_url="store"):
        self.calls.append(("store", path_or_url))
        self._maybe_raise()
        return self._store or STORE

    def store_product(self, slug_or_url, *, birthdate=None):
        self.calls.append(("store_product", slug_or_url, birthdate))
        self._maybe_raise()
        return self._product or STORE_PRODUCT

    def store_search(self, query="", **options):
        self.calls.append(("store_search", query, options))
        self._maybe_raise()
        return self._search or STORE_SEARCH


HADES = StoreProduct(
    key="hades",
    title="Hades",
    price=Money(9.99, "USD"),
    base_price=Money(24.99, "USD"),
)
CELESTE = StoreProduct(key="celeste", title="Celeste", price=Money(19.99, "USD"))

STORE = Store(
    url="https://www.humblebundle.com/store",
    sections=(
        StoreSection(
            key="featured-deals",
            title="Featured Deals",
            products=(HADES,),
        ),
        StoreSection(
            key="under-10",
            title="Under $10",
            products=(CELESTE,),
        ),
    ),
    products=ProductCollection({"hades": HADES, "celeste": CELESTE}),
)

STORE_PRODUCT = StoreProductDetail(
    key="hades",
    title="Hades",
    slug="hades",
    developers=("Supergiant Games",),
    price=Money(9.99, "USD"),
)

STORE_SEARCH = StoreSearch(
    query="hades",
    page=1,
    pages=2,
    total=31,
    per_page=25,
    products=ProductCollection({"hades": HADES}),
)


def install(monkeypatch, client: FakeClient) -> FakeClient:
    monkeypatch.setattr(cli, "_build_client", lambda args: client)
    return client


def test_bundles_json_output(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    code = cli.main(["bundles", "--json"])

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["bundle-b"]["title"] == "Bundle B"
    assert payload["bundle-b"]["price"] == {"amount": 9.99, "currency": "USD"}
    assert payload["bundle-b"]["end_date"] == "2026-12-01T00:00:00+00:00"


def test_bundles_passes_categories(monkeypatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["bundles", "books", "software"])

    assert client.calls == [("bundles", ["books", "software"])]


def test_bundles_default_categories(monkeypatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["bundles"])

    assert client.calls == [("bundles", None)]


def test_table_output(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["bundles"]) == 0

    out = capsys.readouterr().out
    assert "KEY" in out and "TITLE" in out and "PRICE" in out
    assert "bundle-b" in out
    assert "Bundle A" in out
    assert "2 products" in out


def test_table_respects_fields(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    cli.main(["bundles", "--fields", "key,title"])

    out = capsys.readouterr().out
    assert "PRICE" not in out
    assert "KEY" in out and "TITLE" in out


def test_json_respects_fields(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    cli.main(["bundles", "--json", "--fields", "title"])

    payload = json.loads(capsys.readouterr().out)
    assert payload["bundle-a"] == {"title": "Bundle A"}


def test_limit_truncates_output(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    cli.main(["bundles", "--json", "--limit", "1"])

    payload = json.loads(capsys.readouterr().out)
    assert list(payload) == ["bundle-b"]


def test_bundle_command_with_items(monkeypatch) -> None:
    client = install(monkeypatch, FakeClient(products=ITEMS))

    cli.main(["bundle", "some-slug", "--items", "--json"])

    assert ("bundle", "some-slug") in client.calls
    assert ("items", ITEMS.first) in client.calls


def test_items_command_json(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient(products=ITEMS))

    cli.main(["items", "survival-fittest", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert payload["item-a"]["msrp"] == {"amount": 30.0, "currency": "USD"}


def test_choices_command_json(monkeypatch, capsys) -> None:
    choice = HumbleChoice(
        month="November",
        year=2026,
        games={"game-1": ChoiceGame(key="game-1", title="Game One", price=Money(12, "USD"))},
    )
    install(monkeypatch, FakeClient(choice=choice))

    cli.main(["choices", "--month", "November", "--year", "2026", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert payload["month"] == "November"
    assert payload["year"] == 2026
    assert payload["games"]["game-1"]["title"] == "Game One"


def test_choices_fields_projection(monkeypatch, capsys) -> None:
    choice = HumbleChoice(games={"game-1": ChoiceGame(key="game-1", title="Game One")})
    install(monkeypatch, FakeClient(choice=choice))

    cli.main(["choices", "--json", "--fields", "title"])

    payload = json.loads(capsys.readouterr().out)
    assert payload["games"] == {"game-1": {"title": "Game One"}}


def test_schema_command(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["schema"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert "games" in payload["categories"]
    assert payload["models"]["Bundle"]["fields"]["title"]["description"]


def test_library_errors_return_exit_code_one(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient(error=FetchError("boom")))

    assert cli.main(["bundles"]) == 1

    captured = capsys.readouterr()
    assert "error: boom" in captured.err
    assert captured.out == ""


def test_no_command_prints_help(capsys) -> None:
    assert cli.main([]) == 0

    assert "usage:" in capsys.readouterr().out.lower()


def test_version_flag() -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])

    assert excinfo.value.code == 0


# -- store commands --------------------------------------------------------


def test_store_command_defaults_to_the_landing_page(monkeypatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["store"])

    assert ("store", "store") in client.calls


def test_store_command_json_includes_metadata(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["store", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["url"] == "https://www.humblebundle.com/store"
    assert [section["title"] for section in payload["sections"]] == [
        "Featured Deals",
        "Under $10",
    ]
    assert payload["products"]["hades"]["price"] == {"amount": 9.99, "currency": "USD"}


def test_store_command_fields_projects_products(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    cli.main(["store", "--json", "--fields", "title"])

    payload = json.loads(capsys.readouterr().out)
    assert payload["products"] == {
        "hades": {"title": "Hades"},
        "celeste": {"title": "Celeste"},
    }
    assert payload["sections"][0]["products"] == [{"title": "Hades"}]


def test_store_command_section_filter(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["store", "--section", "Featured Deals", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert [section["key"] for section in payload["sections"]] == ["featured-deals"]
    assert list(payload["products"]) == ["hades"]


def test_store_command_unknown_section(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["store", "--section", "nope"]) == 1

    captured = capsys.readouterr()
    assert "no section 'nope'" in captured.err
    assert "featured-deals" in captured.err


def test_store_command_limit(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    cli.main(["store", "--json", "--limit", "1"])

    payload = json.loads(capsys.readouterr().out)
    assert list(payload["products"]) == ["hades"]
    # The page metadata survives the truncation.
    assert payload["url"] == "https://www.humblebundle.com/store"


def test_store_product_command(monkeypatch, capsys) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["store-product", "hades", "--json"])

    assert ("store_product", "hades", None) in client.calls
    payload = json.loads(capsys.readouterr().out)
    assert payload["hades"]["developers"] == ["Supergiant Games"]


def test_store_product_command_passes_birthdate(monkeypatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["store-product", "hades", "--birthdate", "2000-05-06"])

    assert ("store_product", "hades", "2000-05-06") in client.calls


def test_store_search_command(monkeypatch, capsys) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(
        [
            "store-search",
            "hades",
            "--page",
            "2",
            "--per-page",
            "50",
            "--sort",
            "top-discounts",
            "--genre",
            "rpg",
            "--genre",
            "action",
            "--platform",
            "windows",
            "--delivery",
            "steam",
            "--json",
        ]
    )

    assert client.calls == [
        (
            "store_search",
            "hades",
            {
                "page": 2,
                "per_page": 50,
                "sort": "top-discounts",
                "genres": ["rpg", "action"],
                "platforms": ["windows"],
                "delivery_methods": ["steam"],
            },
        )
    ]
    payload = json.loads(capsys.readouterr().out)
    assert payload["query"] == "hades"
    assert payload["total"] == 31
    assert list(payload["products"]) == ["hades"]


def test_store_search_command_table(monkeypatch, capsys) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["store-search", "hades"]) == 0

    out = capsys.readouterr().out
    assert "Hades" in out
    assert "1 product" in out


def test_store_table_blank_cells_for_unsold_products(monkeypatch, capsys) -> None:
    """Price columns only carry a value where the product has one."""
    on_sale = StoreProduct(
        key="hades",
        title="Hades",
        price=Money(9.99, "USD"),
        base_price=Money(24.99, "USD"),
        on_sale=True,
    )
    full_price = StoreProduct(key="celeste", title="Celeste", price=Money(19.99, "USD"))
    store = Store(
        products=ProductCollection({"hades": on_sale, "celeste": full_price}),
    )
    install(monkeypatch, FakeClient(store=store))

    assert cli.main(["store"]) == 0

    lines = capsys.readouterr().out.splitlines()
    header = next(line for line in lines if line.startswith("KEY"))
    hades = next(line for line in lines if line.startswith("hades"))
    celeste = next(line for line in lines if line.startswith("celeste"))

    assert "BASE_PRICE" in header
    assert "DISCOUNT_PERCENT" in header
    # 9.99 of 24.99 is 60% off; Celeste is not on sale, so both cells are blank.
    assert hades.split()[-1] == "60"
    assert celeste.split()[-1] == "USD"


def test_json_output_escapes_unencodable_text(monkeypatch) -> None:
    """A legacy console code page must not crash on exotic store titles."""

    class NarrowStdout:
        encoding = "cp1252"

        def __init__(self) -> None:
            self.parts: list[str] = []

        def write(self, text: str) -> int:
            text.encode(self.encoding)
            self.parts.append(text)
            return len(text)

        def flush(self) -> None:
            pass

    store = Store(
        products=ProductCollection(
            {"kh": StoreProduct(key="kh", title="KINGDOM HEARTS [I～III]")}
        )
    )
    stream = NarrowStdout()
    monkeypatch.setattr(sys, "stdout", stream)

    cli._render_json(store, fields=None, include_raw=False)

    written = "".join(stream.parts)
    assert "\\uff5e" in written
    assert "KINGDOM HEARTS" in written

