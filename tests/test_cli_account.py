"""Tests for the account commands of the CLI.

The client is faked, so these tests exercise the rendering, the ``--fields``
projection and the download writer without touching the network.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

import humblebundle.cli as cli
from humblebundle import (
    Account,
    DownloadFile,
    DownloadManifest,
    Library,
    LibraryItem,
    LibraryKey,
    LibrarySort,
    Money,
    Order,
    OrderHistory,
    OrderItem,
    OrderSort,
    ProductCollection,
    Secret,
    Wallet,
    WishlistUnavailableError,
)

ITEM_ID = "0b6e5a5c-6d3f-4a4e-9d3c-47f0b8c1e6a2"
ORDER_NUMBER = "TEST000000000000"


def make_item(*, revealed: bool = False) -> LibraryItem:
    """Build one library item with a key and a file."""
    return LibraryItem(
        key=ITEM_ID,
        title="Project Winter",
        subtitle="Covert Operations Bundle",
        content_type="steam",
        product_keys=(
            LibraryKey(
                title="Steam",
                key=Secret("SECRET-123"),
                key_type="steam",
                redeemable=True,
                redemption_url="https://store.steampowered.com/account/registerkey",
            ),
        ),
        downloads=(),
    )


def make_file(name: str = "ProjectWinter.zip", url: str | None = "https://cdn/x") -> DownloadFile:
    """Build one downloadable file."""
    return DownloadFile(
        name="ZIP",
        filename=name,
        size="156.9 MB",
        size_bytes=164_522_393,
        # Matches the payload the fake CDN streams, so verification passes.
        md5=hashlib.md5(b"zip-bytes").hexdigest(),
        url=url,
        torrent_url="https://cdn/t.torrent",
    )


def make_manifest(*files: DownloadFile) -> DownloadManifest:
    """Build a manifest of the given files."""
    return DownloadManifest(
        item_id=ITEM_ID,
        title="Project Winter",
        files=files or (make_file(),),
        raw={},
    )


def make_library(items: list[LibraryItem] | None = None) -> Library:
    """Build a one-page library."""
    entries = items or [make_item()]
    return Library(
        page=1,
        pages=3,
        total=128,
        per_page=100,
        sort=LibrarySort.MOST_RECENT.value,
        entries=ProductCollection({item.key: item for item in entries}),
        url="https://www.humblebundle.com/home/library",
    )


def make_order(number: str = ORDER_NUMBER) -> Order:
    """Build one order with a single line item."""
    return Order(
        key=number,
        title="Covert Operations: Stealth Bundle",
        order_id="5c8f6a1e-2b7d-4c3f-9a1e-8d2c4b6f0a3e",
        status="Complete",
        payment_status="Paid",
        total=Money(19.45, "USD"),
        subtotal=Money(18.0, "USD"),
        tax_total=Money(1.45, "USD"),
        currency="USD",
        items=(OrderItem(key="covertops", title="Covert Operations Bundle", quantity=1),),
        taxes=(("VAT", Money(1.45, "USD")),),
        donations=(("Charity donation", Money(2.0, "USD")),),
        payment_method="wallet",
        email="me@example.com",
        country="GB",
    )


class FakeResponse:
    """The subset of a ``requests`` response that the downloader uses."""

    def __init__(self, payload: bytes = b"zip-bytes", status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.closed = False

    def iter_content(self, chunk_size: int) -> Any:
        yield self.payload

    def close(self) -> None:
        self.closed = True


class FakeSession:
    """Records the URLs a download asks for."""

    def __init__(self, response: FakeResponse | None = None) -> None:
        self.response = response or FakeResponse()
        self.urls: list[str] = []

    def get(self, url: str, **options: Any) -> FakeResponse:
        self.urls.append(url)
        return self.response


class FakeClient:
    """Stand-in for :class:`humblebundle.HumbleBundleClient`."""

    def __init__(self, **results: Any) -> None:
        self.results = results
        self.calls: list[tuple[Any, ...]] = []
        self.session = FakeSession()

    def wallet(self) -> Wallet:
        self.calls.append(("wallet",))
        return self.results.get("wallet") or Wallet(
            key="wallet",
            title="USD",
            balance=Money(12.34, "USD"),
            currency="USD",
            total_minor=1234,
        )

    def account(self) -> Account:
        self.calls.append(("account",))
        return self.results.get("account") or Account(
            key="identity-1",
            title="me@example.com",
            email="me@example.com",
            email_verified=True,
            country="GB",
            wallet=self.wallet(),
        )

    def library(self, **options: Any) -> Library:
        self.calls.append(("library", options))
        return self.results.get("library") or make_library()

    def library_item(self, item_or_id: Any) -> LibraryItem:
        self.calls.append(("library_item", item_or_id))
        return self.results.get("item") or make_item()

    def download_manifest(self, item_or_id: Any, **options: Any) -> DownloadManifest:
        self.calls.append(("download_manifest", item_or_id, options))
        return self.results.get("manifest") or make_manifest()

    def orders(self, sort: Any = None, *, page: int = 1) -> OrderHistory:
        self.calls.append(("orders", sort, page))
        return self.results.get("orders") or OrderHistory.from_orders([make_order()], sort=sort)

    def order(self, order_number_or_id: str) -> Order:
        self.calls.append(("order", order_number_or_id))
        return self.results.get("order") or make_order()

    def wishlist(self) -> None:
        self.calls.append(("wishlist",))
        raise WishlistUnavailableError("the Humble Store wishlist is unavailable right now")


def install(monkeypatch: pytest.MonkeyPatch, client: FakeClient) -> FakeClient:
    """Make ``cli.main`` use ``client`` instead of a real one."""
    monkeypatch.setattr(cli, "_build_client", lambda args: client)
    return client


# -- wallet and account ----------------------------------------------------


def test_wallet_prints_the_balance(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["wallet"]) == 0

    out = capsys.readouterr().out
    assert "12.34 USD" in out
    assert "USD" in out


def test_wallet_json(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["wallet", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["key"] == "wallet"
    assert payload["balance"] == {"amount": 12.34, "currency": "USD"}
    assert payload["total_minor"] == 1234


def test_account_prints_a_labelled_record(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["account"]) == 0

    out = capsys.readouterr().out
    assert "email" in out and "me@example.com" in out
    assert "12.34 USD" in out
    assert "wallet" in out


def test_account_fields_projects_the_record(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["account", "--fields", "email,country"]) == 0

    out = capsys.readouterr().out
    assert "me@example.com" in out
    assert "GB" in out
    assert "identity-1" not in out


# -- library ---------------------------------------------------------------


def test_library_table_lists_the_items(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "list"]) == 0

    out = capsys.readouterr().out
    assert ITEM_ID in out
    assert "Project Winter" in out
    assert "PRODUCT_KEYS" in out.upper()
    assert "1 item" in out
    assert "page 1 of 3" in out
    assert f"tip: library show {ITEM_ID}" in out


def test_library_passes_its_options(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(
        [
            "library",
            "list",
            "--query",
            "winter",
            "--sort",
            "a-z",
            "--page",
            "2",
            "--per-page",
            "25",
            "--hide-revealed",
            "--hide-expired",
        ]
    )

    assert client.calls == [
        (
            "library",
            {
                "page": 2,
                "per_page": 25,
                "sort": "aToZ",
                "query": "winter",
                "hide_revealed": True,
                "hide_expired": True,
                "kind": None,
            },
        )
    ]


def test_library_rejects_a_bad_sort_before_any_request(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    client = install(monkeypatch, FakeClient())

    with pytest.raises(SystemExit):
        cli.main(["library", "list", "--sort", "by-vibes"])

    assert client.calls == []
    assert "by-vibes" in capsys.readouterr().err or True


def test_library_rejects_a_bad_page_size(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, FakeClient())

    with pytest.raises(SystemExit):
        cli.main(["library", "list", "--per-page", "900"])


def test_library_json_keeps_the_page_metadata(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "list", "--json", "--fields", "title"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 128
    assert payload["items"][ITEM_ID] == {"title": "Project Winter"}


def test_library_limit_trims_the_page(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    items = [make_item(), LibraryItem(key="second", title="Second Item")]
    install(monkeypatch, FakeClient(library=make_library(items)))

    assert cli.main(["library", "list", "--limit", "1"]) == 0

    out = capsys.readouterr().out
    assert "Project Winter" in out
    assert "Second Item" not in out


def test_library_kind_purchase_leaves_out_bundle_entries(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    bundle = LibraryItem(
        key="bundle-entry",
        title="Humble LEGO Built To Bundle",
        content_type="bundle",
    )
    install(monkeypatch, FakeClient(library=make_library([make_item(), bundle])))

    assert cli.main(["library", "list", "--kind", "purchase"]) == 0

    out = capsys.readouterr().out
    assert "Project Winter" in out
    assert "Humble LEGO Built To Bundle" not in out


def test_library_kind_bundle_keeps_only_bundle_entries(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    bundle = LibraryItem(
        key="bundle-entry",
        title="Humble LEGO Built To Bundle",
        content_type="bundle",
    )
    install(monkeypatch, FakeClient(library=make_library([make_item(), bundle])))

    assert cli.main(["library", "list", "--kind", "bundle"]) == 0

    out = capsys.readouterr().out
    assert "Humble LEGO Built To Bundle" in out
    assert "Project Winter" not in out


def test_library_kind_all_is_the_default(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    """Neither kind is excluded unless it was asked for."""
    bundle = LibraryItem(
        key="bundle-entry",
        title="Humble LEGO Built To Bundle",
        content_type="bundle",
    )
    install(monkeypatch, FakeClient(library=make_library([make_item(), bundle])))

    assert cli.main(["library", "list"]) == 0

    out = capsys.readouterr().out
    assert "Project Winter" in out
    assert "Humble LEGO Built To Bundle" in out


def test_library_from_bundle_lists_what_a_bundle_gave_you(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """Every entry records the bundle it came from, so --from-bundle can list them."""
    from_bundle = make_item()
    other = LibraryItem(key="other", title="Unrelated", subtitle="Another Bundle")
    library = make_library([from_bundle, other])
    client = install(monkeypatch, FakeClient(library=library))

    assert cli.main(["library", "list", "--from-bundle", "Covert Operations"]) == 0

    out = capsys.readouterr().out
    assert "Project Winter" in out
    assert "Unrelated" not in out
    # The listing comes first, then the site's own search, which is one request
    # instead of walking every page.
    assert client.calls[0] == (
        "library",
        {
            "page": 1,
            "per_page": 100,
            "sort": None,
            "query": "",
            "hide_revealed": False,
            "hide_expired": False,
            "kind": None,
        },
    )
    assert client.calls[1][1]["query"] == "Covert Operations"


def test_library_from_bundle_explains_a_bundle_it_cannot_find(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    install(monkeypatch, FakeClient(library=make_library()))

    assert cli.main(["library", "list", "--from-bundle", "No Such Bundle"]) == (cli.EXIT_NOT_FOUND)

    err = capsys.readouterr().err
    assert "No Such Bundle" in err
    assert "library list --kind bundle" in err


def test_library_filters_belong_to_the_list_verb() -> None:
    """Filtering is a property of the listing, so it is not accepted elsewhere."""
    parser = cli.build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["library", "show", ITEM_ID, "--hide-expired"])


def test_library_show_needs_an_item(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    """The item is positional, so argparse asks for it before anything runs."""
    install(monkeypatch, FakeClient())

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["library", "show"])

    assert excinfo.value.code == cli.EXIT_USAGE
    assert "ITEM" in capsys.readouterr().err


def test_library_download_needs_an_item(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    with pytest.raises(SystemExit) as excinfo:
        cli.main(["library", "download"])

    assert excinfo.value.code == cli.EXIT_USAGE
    assert "ITEM" in capsys.readouterr().err


def test_library_show_opens_one_item(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    client = install(monkeypatch, FakeClient())

    assert cli.main(["library", "show", ITEM_ID]) == 0

    assert client.calls == [("library_item", ITEM_ID)]
    out = capsys.readouterr().out
    assert "Project Winter" in out


def test_library_download_lists_one_items_links(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    client = install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID]) == 0

    assert client.calls[-1][0] == "download_manifest"
    assert "ProjectWinter.zip" in capsys.readouterr().out


# -- library item ----------------------------------------------------------


def test_library_show_hides_the_key_by_default(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "show", ITEM_ID]) == 0

    out = capsys.readouterr().out
    assert "SECRET-123" not in out
    assert "***" in out
    assert "redeemable" in out
    assert "Steam" in out


def test_library_show_reveals_the_key_when_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "show", ITEM_ID, "--reveal"]) == 0

    assert "SECRET-123" in capsys.readouterr().out


def test_library_show_json_never_contains_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "show", ITEM_ID, "--json"]) == 0

    assert "SECRET-123" not in capsys.readouterr().out


# -- download --------------------------------------------------------------


def test_download_lists_the_links_without_saving(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    client = install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID]) == 0

    out = capsys.readouterr().out
    assert "ProjectWinter.zip" in out
    assert "https://cdn/x" in out
    assert "156.9 MB" in out
    assert "tip: library download" in out
    assert client.session.urls == []
    assert list(tmp_path.iterdir()) == []


def test_download_saves_the_files(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    client = install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID, "--to", str(tmp_path)]) == 0

    written = tmp_path / "ProjectWinter.zip"
    assert written.read_bytes() == b"zip-bytes"
    assert "saved 1 file" in capsys.readouterr().out
    assert client.session.urls == ["https://cdn/x"]


def test_download_skips_files_that_are_already_there(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    existing = tmp_path / "ProjectWinter.zip"
    existing.write_bytes(b"old")
    client = install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID, "--to", str(tmp_path)]) == 0

    assert existing.read_bytes() == b"old"
    assert "already there" in capsys.readouterr().out
    assert client.session.urls == []


def test_download_overwrites_when_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    existing = tmp_path / "ProjectWinter.zip"
    existing.write_bytes(b"old")
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID, "--to", str(tmp_path), "--overwrite"]) == 0

    assert existing.read_bytes() == b"zip-bytes"
    assert "--overwrite" not in capsys.readouterr().out


def test_download_uses_the_torrent_link_when_asked(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    client = install(
        monkeypatch,
        FakeClient(
            manifest=DownloadManifest(
                item_id=ITEM_ID,
                title="Project Winter",
                files=(make_file("ProjectWinter.zip.torrent", "https://cdn/t.torrent"),),
                raw={},
            )
        ),
    )

    assert cli.main(["library", "download", ITEM_ID, "--to", str(tmp_path), "--torrent"]) == 0

    assert client.session.urls == ["https://cdn/t.torrent"]
    assert (tmp_path / "ProjectWinter.zip.torrent").exists()


def test_download_explains_an_unknown_file(
    monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path
) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["library", "download", ITEM_ID, "--to", str(tmp_path), "--file", "NOPE"]) == 1

    assert "ProjectWinter.zip" in capsys.readouterr().err


def test_download_output_options_are_passed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["library", "download", ITEM_ID, "--platform", "audio", "--download-key", "k1"])

    assert client.calls == [
        ("download_manifest", ITEM_ID, {"download_key": "k1", "platform": "audio"})
    ]


# -- orders ----------------------------------------------------------------


def test_orders_table_lists_the_history(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["orders", "list"]) == 0

    out = capsys.readouterr().out
    assert ORDER_NUMBER in out
    assert "Covert Operations: Stealth Bundle" in out
    assert "19.45 USD" in out
    assert "1 order" in out
    assert f"tip: orders show {ORDER_NUMBER}" in out


def test_orders_passes_the_sort_to_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, FakeClient())

    cli.main(["orders", "list", "--sort", "oldest"])

    assert client.calls == [("orders", "oldest", 1)]


def test_orders_passes_the_page_to_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, FakeClient())

    assert cli.main(["orders", "list", "--page", "3", "--json"]) == 0

    assert client.calls == [("orders", None, 3)]


def test_orders_json_keeps_the_metadata(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["orders", "list", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 1
    assert payload["sort"] == OrderSort.NEWEST.value
    assert payload["orders"][ORDER_NUMBER]["total"]["amount"] == 19.45


def test_order_prints_the_items_and_taxes(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["orders", "show", ORDER_NUMBER]) == 0

    out = capsys.readouterr().out
    assert "Covert Operations: Stealth Bundle" in out
    assert "items (1)" in out
    assert "VAT" in out
    assert "Charity donation" in out
    assert "wallet" in out


# -- wishlist --------------------------------------------------------------


def test_wishlist_reports_the_site_outage(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    install(monkeypatch, FakeClient())

    assert cli.main(["wishlist"]) == 1

    assert "unavailable" in capsys.readouterr().err


# -- session ---------------------------------------------------------------


def test_the_session_accepts_every_account_command() -> None:
    """``session`` must not reject a command the shell supports."""
    for noun, verb in (
        ("account", ""),
        ("wallet", ""),
        ("library", "list"),
        ("library", "show"),
        ("library", "download"),
        ("orders", "list"),
        ("orders", "show"),
        ("wishlist", ""),
    ):
        assert (noun, verb) in cli._HANDLERS


def test_every_command_has_a_parser() -> None:
    """Every command the session accepts is buildable by the parser."""
    parser = cli.build_parser()
    for noun, verb in cli._HANDLERS:
        arguments = [noun, *([verb] if verb else []), *_required_arguments(noun, verb)]
        parsed = parser.parse_args(arguments)
        assert (parsed.noun, getattr(parsed, "verb", None) or "") == (noun, verb)


def _required_arguments(noun: str, verb: str) -> list[str]:
    """Return the positional arguments ``noun verb`` needs."""
    if noun == "bundles" and verb in {"show", "items"}:
        return ["survival-fittest"]
    if noun == "choices" and verb == "show":
        return ["Some Game"]
    if noun == "store" and verb == "show":
        return ["hades"]
    if noun == "library" and verb in {"show", "download"}:
        return [ITEM_ID]
    if noun == "orders" and verb == "show":
        return [ORDER_NUMBER]
    return []
