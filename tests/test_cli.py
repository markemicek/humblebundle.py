"""Tests for the command line interface."""

from __future__ import annotations

import json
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
    def __init__(self, *, products=None, choice=None, error=None) -> None:
        self.products = products if products is not None else BUNDLES
        self.choice = choice
        self.error = error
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
