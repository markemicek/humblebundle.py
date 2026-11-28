"""Tests for the account features: wallet, profile, library, downloads, orders.

Everything here is hermetic. The account pages are built with
:func:`conftest.make_page` and the server actions (library listing, signed
download URLs, wallet balance) are answered by an in-memory source, so no test
touches the network or a real account.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest

from conftest import FakeSource, make_page
from humblebundle import (
    AuthenticationError,
    DownloadManifest,
    HumbleBundleClient,
    HumbleBundleError,
    Library,
    LibraryItem,
    LibraryItemNotFoundError,
    LibraryKind,
    LibrarySort,
    Order,
    OrderHistory,
    OrderSort,
    PageDataError,
    Wallet,
    WishlistUnavailableError,
)

LIBRARY_ACTION = "filterUserLibrary"
SIGNED_URLS_ACTION = "getSignedUrlsForEntitlements"
WALLET_ACTION = "walletNavBalanceAction"

ACTIONS = {
    LIBRARY_ACTION: "a" * 40,
    SIGNED_URLS_ACTION: "b" * 40,
    WALLET_ACTION: "c" * 40,
}

ITEM_ID = "0b6e5a5c-6d3f-4a4e-9d3c-47f0b8c1e6a2"
CONTENT_ID = "d7f4c0b2-1f9a-4a44-9f5e-2c1d3e4f5a6b"
#: Id of one entry of the library page's ``bundleItems`` list.
BUNDLE_ID = "b1a2c3d4-0e5f-4a6b-8c7d-9e0f1a2b3c4d"
#: The live detail page names the *product*, not the library item, in its payload.
PRODUCT_ID = "9a1f0b7c-2d3e-4f50-8a6b-7c8d9e0f1a2b"


# -- payload builders ------------------------------------------------------


def flight(value: Any) -> str:
    """Build the bare flight stream a server action answers with."""
    return "1:" + json.dumps(value) + "\n"


def library_row(
    item_id: str = ITEM_ID,
    title: str = "Project Winter",
    *,
    content_type: str = "steam",
    keys: list[dict[str, Any]] | None = None,
    downloads: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build one library listing row."""
    return {
        "id": item_id,
        "title": title,
        "subTitle": "Covert Operations Bundle",
        "itemType": "content-entitlement",
        "type": content_type,
        "userId": "user-1",
        "contentId": CONTENT_ID,
        "productEntitlementId": f"entitlement-{item_id}",
        "deliveryMethods": ["steam"],
        "preOrder": False,
        "releaseDate": "2019-01-23T00:00:00.000Z",
        "entitlements": {
            "keys": keys or [],
            "downloads": downloads if downloads is not None else [],
        },
    }


def library_block(rows: list[dict[str, Any]], *, page: int = 1, pages: int = 1) -> dict[str, Any]:
    """Build the block the library action answers with."""
    return {
        "requestId": "1",
        "bundlesCount": 0,
        "pagination": {"page": page, "totalDocs": 128, "totalPages": pages},
        "results": rows,
        "success": True,
    }


def bundle_row(
    item_id: str = BUNDLE_ID,
    title: str = "Humble LEGO Built To Bundle",
    *,
    item_type: str = "content-entitlement",
    content_type: str = "bundle",
) -> dict[str, Any]:
    """Build one entry of the library page's ``bundleItems`` list."""
    row = library_row(item_id=item_id, title=title, content_type=content_type)
    row["itemType"] = item_type
    row["subTitle"] = None
    return row


def bundle_page(*rows: dict[str, Any], vault_visible: bool = False) -> str:
    """Build the library page payload that carries the Bundles tab."""
    return make_page(
        [
            {
                "bundleItems": list(rows),
                "vaultItems": [],
                "vaultTabVisible": vault_visible,
                "membershipState": None,
            }
        ]
    )


def key_entry(material: str = "SECRET-123", *, redeemable: bool = True) -> dict[str, Any]:
    """Build one ``entitlements.keys`` entry."""
    return {
        "gameKey": material,
        "title": "Steam",
        "type": "steam",
        "redeemable": redeemable,
        "redemptionData": {"keyFormatted": material},
        "instructionsHtml": "<p>Redeem it in Steam.</p>",
    }


def download_entry(
    key: str = "projectwinter_windows",
    *,
    platform: str = "windows",
    filename: str = "ProjectWinter.zip",
    size: str = "156.9 MB",
    size_bytes: int = 164_522_393,
) -> dict[str, Any]:
    """Build one ``entitlements.downloads`` entry with a single file."""
    return {
        "id": f"download-{key}",
        "key": key,
        "title": "Windows",
        "type": "direct",
        "platform": platform,
        "deliveryMethods": ["direct"],
        "notes": None,
        "downloadStruct": [
            {
                "id": f"file-{key}",
                "name": "ZIP",
                "fileSize": size_bytes,
                "size": size,
                "md5": "d41d8cd98f00b204e9800998ecf8427e",
                "sha1": "da39a3ee5e6b4b0d3255bfef95601890afd80709",
                "arch": None,
                "uploadedAt": "2024-05-01T00:00:00.000Z",
                "url": {"web": filename, "bittorrent": f"{filename}.torrent"},
            }
        ],
    }


def subproduct_entry(
    key: str = "projectwinter_soundtrack_audio",
    *,
    machine: str = "projectwinter_soundtrack",
    platform: str = "audio",
    files: tuple[str, ...] = ("track-mp3.zip", "track-flac.zip"),
) -> dict[str, Any]:
    """Build an ``entitlements.downloads`` entry shaped like the live item page.

    The site nests the real download groups inside a subproduct (which also
    carries the signed URLs), and library listings publish ``downloads: null``
    for the same subproduct.
    """
    return {
        "id": f"subproduct-{machine}",
        "title": "Project Winter Soundtrack",
        "type": "download_drm_free",
        "redemptionData": {},
        "downloads": [
            {
                "id": f"group-{key}",
                "key": key,
                "platform": platform,
                "deliveryMethods": ["audio-download"],
                "downloadStruct": [
                    {
                        "id": f"file-{name}",
                        "name": "ZIP",
                        "fileSize": 42_277_513,
                        "size": "40.3 MB",
                        "md5": "24a52e92faddb1d9279dd3a0f078eb2a",
                        "sha1": None,
                        "arch": None,
                        "uploadedAt": "2021-12-22T00:51:15.000Z",
                        "url": {"web": name, "bittorrent": f"{name}.torrent"},
                    }
                    for name in files
                ],
            }
        ],
        "signedUrls": {
            "subproductMachineName": machine,
            "signedUrls": {
                machine: {
                    key: {
                        **{name: f"https://cdn.humblebundle.test/{name}" for name in files},
                        **{
                            f"{name}.torrent": f"https://cdn.humblebundle.test/{name}.torrent"
                            for name in files
                        },
                    }
                }
            },
            "expiresAt": "2026-11-25T20:54:43.096Z",
        },
    }


def item_page(row: dict[str, Any]) -> str:
    """Build the server-rendered page of one library item."""
    return make_page([{"showDisclaimer": False, "userLibraryItem": row}])


def order_payload(
    number: str = "TEST000000000000",
    order_id: str = "5c8f6a1e-2b7d-4c3f-9a1e-8d2c4b6f0a3e",
    *,
    total: int = 1800,
    gross: int = 1945,
    created: str = "2024-03-11T09:30:00.000Z",
    title: str = "Covert Operations: Stealth Bundle",
) -> dict[str, Any]:
    """Build one commercetools order object."""
    return {
        "type": "Order",
        "id": order_id,
        "version": 3,
        "createdAt": created,
        "orderNumber": number,
        "customerEmail": "me@example.com",
        "country": "GB",
        "orderState": "Complete",
        "paymentState": "Paid",
        "totalPrice": {"centAmount": total, "fractionDigits": 2, "currencyCode": "USD"},
        "taxedPrice": {
            "totalNet": {"centAmount": total, "fractionDigits": 2, "currencyCode": "USD"},
            "totalGross": {"centAmount": gross, "fractionDigits": 2, "currencyCode": "USD"},
            "totalTax": {"centAmount": gross - total, "fractionDigits": 2, "currencyCode": "USD"},
            "taxPortions": [
                {
                    "name": "VAT",
                    "amount": {
                        "centAmount": gross - total,
                        "fractionDigits": 2,
                        "currencyCode": "USD",
                    },
                }
            ],
        },
        "lineItems": [
            {
                "id": "line-1",
                "productId": "prod-1",
                "productKey": "covertops_bundle",
                "productSlug": {"en": "covert-operations-bundle"},
                "name": {"en": title},
                "variant": {"sku": "covertops_bundle_sku"},
                "price": {"value": {"centAmount": total, "currencyCode": "USD"}},
                "totalPrice": {"centAmount": total, "currencyCode": "USD"},
                "quantity": 1,
                "custom": {"fields": {"productCategory": "bundle"}},
            }
        ],
        "customLineItems": [
            {
                "key": "charity",
                "name": {"en": "Charity donation"},
                "money": {"centAmount": 200, "currencyCode": "USD"},
            }
        ],
    }


class AccountSource(FakeSource):
    """In-memory source that also answers the account's server actions."""

    def __init__(self, pages: Mapping[str, str], answers: Mapping[str, str] | None = None) -> None:
        super().__init__(pages)
        self.answers = dict(answers or {})
        self.posts: list[tuple[str, Any, dict[str, str]]] = []
        self.session = _FakeSession()

    def _answer(self, runner: str) -> str:
        for path, body in self.answers.items():
            if path == runner:
                return body
        raise AssertionError(f"unexpected action request for {runner!r}")

    def post_text(
        self,
        path_or_url: str,
        data: object,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        self.calls.append(path_or_url)
        self.posts.append((path_or_url, list(data), dict(headers or {})))  # type: ignore[call-overload]
        return self._answer(path_or_url)

    def post_body(
        self,
        path_or_url: str,
        body: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        self.calls.append(path_or_url)
        self.posts.append((path_or_url, body, dict(headers or {})))
        return self._answer(path_or_url)


class _FakeSession:
    """The minimum a signed-in session needs: cookies with a length."""

    def __init__(self) -> None:
        self.cookies = {"ory_session_test": "1"}
        self.requests: list[tuple[str, Mapping[str, Any]]] = []

    def get(self, url: str, **options: Any) -> Any:
        self.requests.append((url, options))
        raise AssertionError("tests never download from the CDN")


def account_source(
    *,
    library_rows: list[dict[str, Any]] | None = None,
    item: dict[str, Any] | None = None,
    orders: list[dict[str, Any]] | None = None,
    order_page: str | None = None,
    wallet_minor: int = 1234,
    signed: dict[str, Any] | None = None,
) -> AccountSource:
    """Build a source with a signed-in library page, wallet and purchases."""
    row = item or library_row(keys=[key_entry()], downloads=[download_entry()])
    purchases = orders if orders is not None else [order_payload()]

    pages = {
        "home/library": make_page([{"nav": "library"}]),
        "home/library/content/" + row["id"]: item_page(row),
        "user/settings": make_page(
            [
                {
                    "id": "identity-1",
                    "email": "me@example.com",
                    "emailVerified": True,
                    "createdAt": "2021-02-03T04:05:06.000Z",
                    "traits": {"email": "me@example.com"},
                    "metadata": {
                        "newsletter_optin_shown": True,
                        "registered_location": {"country_code": "GB"},
                        "steam_account_id": "76561198000000000",
                        "registration_method": "oidc",
                    },
                }
            ]
        ),
        "home/purchases": make_page([{"results": purchases}]),
    }
    if order_page is not None:
        pages["home/purchases/" + order_payload()["id"]] = order_page

    registry: dict[str, Any] = {
        "signedUrls": {
            CONTENT_ID: {
                "projectwinter_windows": {
                    "ProjectWinter.zip": "https://cdn.humblebundle.test/ProjectWinter.zip",
                    "ProjectWinter.zip.torrent": "https://cdn.humblebundle.test/t.torrent",
                }
            }
        },
        "expiresAt": "2026-11-25T20:57:17.020Z",
    }
    answers = {
        "home/library": flight({"status": "ok", "totalMinor": wallet_minor, "currency": "USD"}),
        "home/library/content/" + row["id"]: (
            flight(signed if signed is not None else {"ok": True, "data": registry})
            if "home/library/content/" + row["id"] in pages
            else ""
        ),
    }

    source = AccountSource(pages, answers)
    source.library_block = library_block([row])  # type: ignore[attr-defined]
    return source


class LibrarySource(AccountSource):
    """Source that answers the library action with a real listing block."""

    def __init__(self, block: dict[str, Any], pages: Mapping[str, str]) -> None:
        super().__init__(pages, {})
        self.block = block
        self.pages["home/library"] = self.pages.get("home/library") or make_page([])

    def post_text(
        self,
        path_or_url: str,
        data: object,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        self.calls.append(path_or_url)
        self.posts.append((path_or_url, list(data), dict(headers or {})))  # type: ignore[call-overload]
        return flight(self.block)


def signed_client(source: AccountSource, **options: Any) -> HumbleBundleClient:
    """Build a client over ``source`` that looks signed in."""
    return HumbleBundleClient(source=source, actions=ACTIONS, **options)


# -- wallet ----------------------------------------------------------------


def test_wallet_reads_the_balance_action() -> None:
    """The balance comes from the wallet action, not from any page HTML."""
    source = account_source()
    wallet = signed_client(source).wallet()

    assert isinstance(wallet, Wallet)
    assert wallet.currency == "USD"
    assert wallet.total_minor == 1234
    assert str(wallet.balance) == "12.34 USD"

    path, body, headers = source.posts[0]
    assert path == "home/library"
    assert body == "[]"
    assert headers["next-action"] == ACTIONS[WALLET_ACTION]
    assert headers["Accept"] == "text/x-component"


def test_wallet_requires_a_session() -> None:
    """A client with no session says so instead of reporting a parse error."""
    source = AccountSource({"home/library": make_page([])}, {"home/library": flight({})})
    source.session = None  # type: ignore[assignment]

    with pytest.raises(AuthenticationError):
        HumbleBundleClient(source=source, actions=ACTIONS).wallet()


def test_wallet_rejects_a_body_without_a_balance() -> None:
    """A response with no balance block is a page-data error."""
    source = AccountSource(
        {"home/library": make_page([])}, {"home/library": flight({"status": "ok"})}
    )
    with pytest.raises(PageDataError):
        signed_client(source).wallet()


# -- account ---------------------------------------------------------------


def test_account_reads_the_identity_and_attaches_the_wallet() -> None:
    """The profile comes from the settings page, the balance from the action."""
    account = signed_client(account_source()).account()

    assert account.email == "me@example.com"
    assert account.email_verified is True
    assert account.country == "GB"
    assert account.steam_account_id == "76561198000000000"
    assert account.newsletter is True
    assert account.registration_method == "oidc"
    assert account.wallet is not None
    assert account.wallet.total_minor == 1234


def test_account_survives_a_failing_wallet() -> None:
    """A balance the site refuses to send must not hide the profile."""
    source = AccountSource(
        {
            "user/settings": make_page(
                [{"id": "i1", "email": "me@example.com", "emailVerified": True}]
            )
        },
        {"home/library": flight({"status": "ok"})},
    )
    account = signed_client(source).account()

    assert account.email == "me@example.com"
    assert account.wallet is None


# -- library ---------------------------------------------------------------


def test_library_sends_the_filter_fields_in_order() -> None:
    """The action reads positional fields, so the order must not drift."""
    block = library_block([library_row()], page=2, pages=3)
    source = LibrarySource(block, {"home/library": make_page([])})

    library = HumbleBundleClient(source=source, actions=ACTIONS).library(
        page=2, per_page=50, sort="a-z", query="winter", hide_revealed=True, hide_expired=True
    )

    path, fields, headers = source.posts[0]
    assert path == "home/library"
    assert [name for name, _ in fields] == [
        "_1_requestId",
        "_1_query",
        "_1_sort",
        "_1_cursor",
        "_1_page",
        "_1_limit",
        "_1_hideRevealed",
        "_1_hideExpired",
        "_1_dateExpires",
        "0",
    ]
    values = dict(fields)
    assert values["_1_query"] == "winter"
    assert values["_1_sort"] == "aToZ"
    assert values["_1_cursor"] == "50"
    assert values["_1_page"] == "2"
    assert values["_1_limit"] == "50"
    assert values["_1_hideRevealed"] == "true"
    assert values["_1_hideExpired"] == "true"
    assert headers["next-action"] == ACTIONS[LIBRARY_ACTION]

    assert isinstance(library, Library)
    assert library.total == 128
    assert library.page == 2
    assert library.pages == 3
    assert library.has_next is True


def test_library_defaults_to_the_first_page_newest_first() -> None:
    """Callers who pass nothing get page 1 of the newest items."""
    source = LibrarySource(library_block([library_row()]), {"home/library": make_page([])})
    HumbleBundleClient(source=source, actions=ACTIONS).library()

    values = dict(source.posts[0][1])
    assert values["_1_query"] == ""
    assert values["_1_sort"] == LibrarySort.MOST_RECENT.value
    assert values["_1_cursor"] == "0"
    assert values["_1_page"] == "1"
    assert values["_1_limit"] == "100"
    assert values["_1_hideRevealed"] == "false"


@pytest.mark.parametrize(
    ("keyword", "value"),
    [({"per_page": 0}, 0), ({"per_page": 501}, 501), ({"page": 0}, 0)],
)
def test_library_rejects_impossible_paging(keyword: dict[str, int], value: int) -> None:
    """The site cannot answer these, so they fail before any request."""
    source = LibrarySource(library_block([]), {"home/library": make_page([])})
    with pytest.raises(ValueError):
        HumbleBundleClient(source=source, actions=ACTIONS).library(**keyword)  # type: ignore[arg-type]
    assert source.posts == []


def test_library_items_expose_keys_and_files() -> None:
    """A listing row is parsed into a typed item with its keys and files."""
    row = library_row(keys=[key_entry()], downloads=[download_entry()])
    block = library_block([row])
    source = LibrarySource(block, {"home/library": make_page([])})

    item = HumbleBundleClient(source=source, actions=ACTIONS).library().first

    assert isinstance(item, LibraryItem)
    assert item.title == "Project Winter"
    assert item.content_type == "steam"
    assert item.has_keys is True
    assert item.product_keys[0].reveal() == "SECRET-123"
    assert item.has_downloads is True
    assert item.files[0].filename == "ProjectWinter.zip"
    assert item.platforms == ("windows",)
    assert "SECRET-123" not in json.dumps(item.to_dict())
    assert item.product_keys[0].reveal() == "SECRET-123"


def test_library_sort_aliases_are_accepted() -> None:
    """Friendly spellings are mapped to the values the site uses."""
    source = LibrarySource(library_block([]), {"home/library": make_page([])})
    HumbleBundleClient(source=source, actions=ACTIONS).library(sort="z-a")
    assert dict(source.posts[0][1])["_1_sort"] == "zToA"


def test_library_rejects_an_unknown_sort() -> None:
    """An unknown sort is a programming error, not a server error."""
    source = LibrarySource(library_block([]), {"home/library": make_page([])})
    with pytest.raises(ValueError):
        HumbleBundleClient(source=source, actions=ACTIONS).library(sort="by-vibes")


def test_library_reports_a_rejected_request() -> None:
    """``success: false`` is reported with the site's own message."""
    block = {"results": [], "pagination": {}, "success": False, "error": "no such filter"}
    source = LibrarySource(block, {"home/library": make_page([])})

    with pytest.raises(PageDataError, match="no such filter"):
        HumbleBundleClient(source=source, actions=ACTIONS).library()


def test_library_kind_bundle_reads_the_page_payload() -> None:
    """The Bundles tab is part of the page payload, not of the filter action."""
    source = LibrarySource(
        library_block([library_row()]),
        {"home/library": bundle_page(bundle_row())},
    )

    library = signed_client(source).library(kind="bundle")

    assert list(library.titles.values()) == ["Humble LEGO Built To Bundle"]
    assert library.kind == LibraryKind.BUNDLE.value
    assert library.page == 1 and library.pages == 1
    assert library.total == 1
    assert library.entries[BUNDLE_ID].is_bundle is True
    assert [entry.key for entry in library.bundles] == [BUNDLE_ID]
    # The listing action is only for purchases, so it is never called.
    assert source.posts == []


def test_library_kind_purchased_never_reads_the_page() -> None:
    """Asking for purchases only costs the one action request."""
    source = LibrarySource(library_block([library_row()]), {})

    library = signed_client(source).library(kind="purchased")

    assert list(library.titles) == [ITEM_ID]
    assert library.kind == LibraryKind.PURCHASED.value
    assert library.bundles == ()
    assert source.calls == ["home/library"]


def test_library_kind_both_adds_the_bundles_to_the_listing() -> None:
    """The default lists purchases and bundles together."""
    source = LibrarySource(
        library_block([library_row()], pages=3),
        {"home/library": bundle_page(bundle_row())},
    )

    library = signed_client(source).library()

    assert library.kind == LibraryKind.BOTH.value
    assert set(library.titles) == {ITEM_ID, BUNDLE_ID}
    assert library.total == 129
    assert [entry.key for entry in library.bundles] == [BUNDLE_ID]


def test_library_kind_both_lists_bundles_on_the_first_page_only() -> None:
    """Bundles are not paged by the site, so later pages hold purchases."""
    source = LibrarySource(
        library_block([library_row()], page=2, pages=3),
        {"home/library": bundle_page(bundle_row())},
    )

    library = signed_client(source).library(page=2)

    assert set(library.titles) == {ITEM_ID}
    assert library.total == 129
    assert library.bundles[0].key == BUNDLE_ID


def test_library_kind_bundle_matches_the_query_locally() -> None:
    """The site has no search box on the Bundles tab, so the query is applied here."""
    other = bundle_row(item_id="e5f6a7b8-0000-4000-8000-000000000002", title="Covert Bundle")
    source = LibrarySource(
        library_block([]),
        {"home/library": bundle_page(bundle_row(), other)},
    )

    library = signed_client(source).library(kind="bundle", query="lego")

    assert list(library.titles.values()) == ["Humble LEGO Built To Bundle"]


def test_library_bundles_is_cached_between_calls() -> None:
    """The page payload is read once per client unless a refresh is asked for."""
    source = LibrarySource(library_block([]), {"home/library": bundle_page(bundle_row())})
    client = signed_client(source)

    first = client.library_bundles()
    second = client.library_bundles()

    assert first == second
    assert source.calls == ["home/library"]
    assert len(client.library_bundles(refresh=True)) == 1
    assert source.calls == ["home/library", "home/library"]


def test_library_bundles_is_empty_when_the_page_lists_none() -> None:
    """An account without bundles, or a page without the block, gets nothing."""
    source = LibrarySource(library_block([]), {"home/library": make_page([{"nav": "library"}])})

    assert signed_client(source).library_bundles() == ()


def test_library_rejects_an_unknown_kind() -> None:
    """A typo in ``kind`` fails before any request is made."""
    source = LibrarySource(library_block([]), {"home/library": make_page([])})

    with pytest.raises(ValueError, match="library kind"):
        signed_client(source).library(kind="by-vibes")

    assert source.calls == []


def test_entitlement_group_rows_count_as_bundles() -> None:
    """A group row groups other entries, so it is a bundle entry too."""
    row = bundle_row("gr1", "Group Row", item_type="entitlement-group", content_type="steam")

    item = LibraryItem.from_payload(row)

    assert item is not None
    assert item.is_group is True
    assert item.is_bundle is True
    assert item.to_dict()["is_group"] is True


# -- action discovery ------------------------------------------------------


def test_actions_are_discovered_from_the_site_chunks() -> None:
    """Without an override the action ids are read from the JavaScript."""
    chunk = (
        'createServerReference("'
        + ACTIONS[WALLET_ACTION]
        + '",callServer,void 0,findSourceMapURL,"'
        + WALLET_ACTION
        + '")'
    )
    source = AccountSource(
        {
            "home/library": ('<script src="/_next/static/chunks/app.js"></script>' + make_page([])),
            "/_next/static/chunks/app.js": chunk,
        },
        {"home/library": flight({"status": "ok", "totalMinor": 100, "currency": "USD"})},
    )

    wallet = HumbleBundleClient(source=source).wallet()

    assert wallet.total_minor == 100
    assert "/_next/static/chunks/app.js" in source.calls


def test_a_missing_action_explains_the_override() -> None:
    """A deployment that renames the action points at the ``actions`` override."""
    source = AccountSource({"home/library": make_page([])}, {"home/library": flight({})})

    with pytest.raises(PageDataError, match="actions="):
        HumbleBundleClient(source=source).wallet()


# -- library item ----------------------------------------------------------


def test_library_item_reads_the_item_page() -> None:
    """The item's own page carries the keys and files a listing omits."""
    row = library_row(keys=[key_entry()], downloads=[download_entry()])
    item = signed_client(account_source(item=row)).library_item(ITEM_ID)

    assert item.key == ITEM_ID
    assert item.product_keys[0].title == "Steam"
    assert item.downloads[0].key == "projectwinter_windows"
    assert item.downloads[0].files[0].size == "156.9 MB"


def test_library_item_accepts_a_url() -> None:
    """A library URL is enough to name the item."""
    row = library_row()
    item = signed_client(account_source(item=row)).library_item(
        f"https://www.humblebundle.com/home/library/content/{ITEM_ID}?ref=x"
    )
    assert item.key == ITEM_ID


def test_library_item_keeps_the_id_its_page_was_fetched_with() -> None:
    """A detail payload names the product id, which is not the library item id."""
    row = library_row()
    row["id"] = PRODUCT_ID
    source = AccountSource(
        {"home/library/content/" + ITEM_ID: item_page(row)},
        {"home/library/content/" + ITEM_ID: ""},
    )

    item = signed_client(source).library_item(ITEM_ID)

    assert item.key == ITEM_ID
    assert item.library_url is not None
    assert item.library_url.endswith("/home/library/content/" + ITEM_ID)


def test_library_item_reads_a_bundle_from_its_own_route() -> None:
    """Bundle entries are served from ``home/library/<id>``, not ``.../content``."""
    source = AccountSource(
        {
            "home/library/content/" + BUNDLE_ID: make_page([{"showDisclaimer": False}]),
            "home/library/" + BUNDLE_ID: item_page(bundle_row()),
        },
        {},
    )

    item = signed_client(source).library_item(BUNDLE_ID)

    assert item.key == BUNDLE_ID
    assert item.is_bundle is True
    assert source.calls == [
        "home/library/content/" + BUNDLE_ID,
        "home/library/" + BUNDLE_ID,
    ]


def test_library_item_explains_when_neither_route_has_the_item() -> None:
    """Both routes are tried before the item is reported as missing."""
    source = AccountSource(
        {
            "home/library/content/" + BUNDLE_ID: make_page([{"showDisclaimer": False}]),
            "home/library/" + BUNDLE_ID: make_page([{"showDisclaimer": False}]),
        },
        {},
    )

    with pytest.raises(LibraryItemNotFoundError):
        signed_client(source).library_item(BUNDLE_ID)


def test_library_item_resolves_a_title() -> None:
    """A title the library prints is resolved through the listing action."""
    row = library_row(title="Project Winter")
    source = AccountSource(
        {
            "home/library/content/" + ITEM_ID: item_page(row),
        },
        {"home/library/content/" + ITEM_ID: ""},
    )
    source.pages["home/library"] = make_page([])
    client = HumbleBundleClient(source=source, actions=ACTIONS)

    def listing(path: str, data: object, *, headers: dict[str, str] | None = None) -> str:
        source.calls.append(path)
        return flight(library_block([row]))

    source.post_text = listing  # type: ignore[assignment]

    assert client.library_item("project winter").key == ITEM_ID


# -- downloads -------------------------------------------------------------


def test_download_manifest_signs_the_item_files() -> None:
    """The manifest lists each file with the URL the site signed for it."""
    row = library_row(downloads=[download_entry()])
    manifest = signed_client(account_source(item=row)).download_manifest(ITEM_ID)

    assert isinstance(manifest, DownloadManifest)
    assert manifest.item_id == ITEM_ID
    assert manifest.title == "Project Winter"
    assert len(manifest) == 1
    entry = manifest[0]
    assert entry.filename == "ProjectWinter.zip"
    assert entry.url == "https://cdn.humblebundle.test/ProjectWinter.zip"
    assert entry.torrent_url == "https://cdn.humblebundle.test/t.torrent"
    assert entry.size == "156.9 MB"
    assert entry.size_bytes == 164_522_393
    assert manifest.expires_at is not None
    assert manifest.urls == {"ProjectWinter.zip": "https://cdn.humblebundle.test/ProjectWinter.zip"}
    assert manifest.file("zip") is entry


def test_download_manifest_posts_the_entitlement_ids() -> None:
    """The action takes an array of arrays of entitlement ids."""
    row = library_row(downloads=[download_entry()])
    source = account_source(item=row)
    signed_client(source).download_manifest(ITEM_ID)

    path, body, headers = source.posts[-1]
    assert path == "home/library/content/" + ITEM_ID
    assert json.loads(body) == [["download-projectwinter_windows"]]
    assert headers["next-action"] == ACTIONS[SIGNED_URLS_ACTION]


def test_download_manifest_posts_the_owning_subproduct_id() -> None:
    """A nested group is signed by its subproduct, not by the item or product id."""
    row = library_row(content_type="download_drm_free", downloads=[subproduct_entry()])
    row["id"] = PRODUCT_ID
    source = AccountSource(
        {"home/library/content/" + ITEM_ID: item_page(row)},
        {
            "home/library/content/" + ITEM_ID: flight(
                {"ok": True, "data": {"signedUrls": {}, "expiresAt": None}}
            )
        },
    )

    signed_client(source).download_manifest(ITEM_ID)

    path, body, _ = source.posts[-1]
    assert path == "home/library/content/" + ITEM_ID
    assert json.loads(body) == [["subproduct-projectwinter_soundtrack"]]


def test_download_manifest_filters_by_platform() -> None:
    """Only the requested platform's files are signed and returned."""
    row = library_row(
        downloads=[
            download_entry(key="audio", platform="audio", filename="Soundtrack.zip"),
            download_entry(key="windows", platform="windows", filename="Game.zip"),
        ]
    )
    manifest = signed_client(account_source(item=row)).download_manifest(ITEM_ID, platform="audio")

    assert [entry.filename for entry in manifest] == ["Soundtrack.zip"]


def test_download_manifest_explains_a_wrong_platform() -> None:
    """An unknown platform lists the ones the item actually has."""
    row = library_row(downloads=[download_entry()])
    with pytest.raises(HumbleBundleError, match="projectwinter_windows"):
        signed_client(account_source(item=row)).download_manifest(ITEM_ID, platform="linux")


def test_download_manifest_rejects_a_key_only_item() -> None:
    """Key-only items say so instead of returning an empty manifest."""
    row = library_row(keys=[key_entry()], downloads=[])
    with pytest.raises(HumbleBundleError, match="product key"):
        signed_client(account_source(item=row)).download_manifest(ITEM_ID)


def test_download_manifest_reports_a_failed_signature() -> None:
    """A refused signature is reported with the site's code."""
    row = library_row(downloads=[download_entry()])
    source = account_source(item=row, signed={"ok": False, "code": "upstream_error"})

    with pytest.raises(PageDataError, match="upstream_error"):
        signed_client(source).download_manifest(ITEM_ID)


def test_download_manifest_falls_back_to_the_pages_own_links() -> None:
    """A refused refresh still yields the links the item page published."""
    row = library_row(content_type="download_drm_free", downloads=[subproduct_entry()])
    source = account_source(item=row, signed={"ok": False, "code": "upstream_error"})

    manifest = signed_client(source).download_manifest(ITEM_ID)

    assert [entry.filename for entry in manifest] == ["track-mp3.zip", "track-flac.zip"]
    assert all(entry.url for entry in manifest)
    assert manifest.expires_at is None


def test_item_page_flattens_nested_subproduct_downloads() -> None:
    """The live item page nests the download groups inside their subproduct."""
    row = library_row(content_type="download_drm_free", downloads=[subproduct_entry()])
    item = signed_client(account_source(item=row)).library_item(ITEM_ID)

    assert len(item.downloads) == 1
    group = item.downloads[0]
    assert group.key == "projectwinter_soundtrack_audio"
    assert group.entitlement_id == "subproduct-projectwinter_soundtrack"
    assert group.platform == "audio"
    assert group.subproduct == "projectwinter_soundtrack"
    assert group.title == "Project Winter Soundtrack"
    assert [entry.filename for entry in item.files] == ["track-mp3.zip", "track-flac.zip"]
    assert item.has_downloads
    assert item.platforms == ("audio",)


def test_item_page_uses_the_signed_urls_it_publishes() -> None:
    """The item page already signs its own URLs, so no extra request is needed."""
    row = library_row(content_type="download_drm_free", downloads=[subproduct_entry()])
    source = account_source(item=row)
    item = signed_client(source).library_item(ITEM_ID)

    assert [entry.url for entry in item.files] == [
        "https://cdn.humblebundle.test/track-mp3.zip",
        "https://cdn.humblebundle.test/track-flac.zip",
    ]
    assert item.files[0].torrent_url == "https://cdn.humblebundle.test/track-mp3.zip.torrent"
    assert source.posts == []


def test_download_manifest_handles_nested_subproduct_downloads() -> None:
    """A list-style item yields one manifest entry per file, all signed."""
    row = library_row(content_type="download_drm_free", downloads=[subproduct_entry()])
    manifest = signed_client(account_source(item=row)).download_manifest(ITEM_ID)

    assert [entry.filename for entry in manifest] == ["track-mp3.zip", "track-flac.zip"]
    assert all(entry.url for entry in manifest)
    assert manifest.expires_at is not None


def test_download_manifest_can_pick_one_nested_group() -> None:
    """A download key selects one group when an item has several."""
    row = library_row(
        content_type="download_drm_free",
        downloads=[
            subproduct_entry(files=("track-mp3.zip",)),
            subproduct_entry(
                key="projectwinter_windows",
                machine="projectwinter",
                platform="windows",
                files=("ProjectWinter.zip",),
            ),
        ],
    )
    manifest = signed_client(account_source(item=row)).download_manifest(
        ITEM_ID, download_key="projectwinter_windows"
    )

    assert [entry.filename for entry in manifest] == ["ProjectWinter.zip"]


# -- orders ----------------------------------------------------------------


def test_orders_lists_the_history() -> None:
    """The order history comes from the purchases page."""
    history = signed_client(account_source()).orders()

    assert isinstance(history, OrderHistory)
    assert history.total == 1
    first = history.first
    assert isinstance(first, Order)
    assert first.key == "TEST000000000000"
    assert first.status == "Complete"
    assert str(first.total) == "19.45 USD"
    assert str(first.subtotal) == "18.00 USD"
    assert str(first.tax_total) == "1.45 USD"
    assert first.items[0].title == "Covert Operations: Stealth Bundle"
    assert first.donations[0][0] == "Charity donation"


def test_orders_sort_by_total() -> None:
    """Sorting happens locally, since the site publishes a fixed order."""
    cheap = order_payload(number="A1", order_id="id-1", total=500, gross=500)
    dear = order_payload(number="B2", order_id="id-2", total=9000, gross=9000)
    source = account_source(orders=[cheap, dear])

    numbers = list(signed_client(source).orders(sort=OrderSort.TOTAL).titles)
    assert numbers == ["B2", "A1"]

    oldest = signed_client(account_source(orders=[cheap, dear])).orders(sort="oldest")
    assert oldest.sort == OrderSort.OLDEST.value


def test_orders_accepts_an_empty_history() -> None:
    """An account with no orders yields an empty mapping, not an error."""
    history = signed_client(account_source(orders=[])).orders()
    assert history.total == 0
    assert len(history) == 0


def test_order_uses_the_listing_when_it_has_line_items() -> None:
    """The listing carries the whole order, so no extra page request is made."""
    order = order_payload()
    source = account_source(orders=[order])

    detail = signed_client(source).order("#TEST000000000000")

    assert detail.key == order["orderNumber"]
    assert detail.order_id == order["id"]
    assert len(detail.items) == 1
    assert source.calls == ["home/purchases"]


def test_order_falls_back_to_the_order_page() -> None:
    """A listing row without line items is completed from the order's own page."""
    order = order_payload()
    page = make_page([{"items": order["lineItems"], "cart": order, "hideAlerts": False}])
    truncated = {**order, "lineItems": []}
    source = account_source(orders=[truncated], order_page=page)

    detail = signed_client(source).order("#TEST000000000000")

    assert detail.key == order["orderNumber"]
    assert len(detail.items) == 1
    assert "home/purchases/" + order["id"] in source.calls


def test_order_accepts_the_order_id() -> None:
    """An order UUID loads the order's own page directly."""
    order = order_payload()
    page = make_page([{"items": order["lineItems"], "cart": order, "hideAlerts": False}])
    source = account_source(orders=[order], order_page=page)

    detail = signed_client(source).order(order["id"])

    assert detail.key == order["orderNumber"]
    assert len(detail.items) == 1
    assert "home/purchases/" + order["id"] in source.calls


def test_order_explains_an_unknown_number() -> None:
    """A wrong order number points at the command that lists them."""
    with pytest.raises(HumbleBundleError, match="orders"):
        signed_client(account_source()).order("NOPE")


def test_order_drops_a_zero_tax_breakdown() -> None:
    """Some orders publish tax portions that are all zero; the total is used."""
    order = order_payload()
    order["taxedPrice"]["taxPortions"] = [
        {"name": "LOCAL TAX", "amount": {"centAmount": 0, "currencyCode": "USD"}}
    ]
    detail = signed_client(account_source(orders=[order])).order(order["orderNumber"])

    assert detail.tax_total is not None
    assert detail.tax_total.amount == 1.45
    assert detail.taxes == (("Tax", detail.tax_total),)


def test_order_keeps_a_real_tax_breakdown() -> None:
    """When the portions carry amounts, they are reported line by line."""
    detail = signed_client(account_source()).order("TEST000000000000")

    assert [name for name, _ in detail.taxes] == ["VAT"]
    assert detail.taxes[0][1].amount == 1.45


def test_orders_reports_the_pagination() -> None:
    """The history knows its page count and can walk to the next page."""
    history = signed_client(account_source()).orders()

    assert history.page == 1
    assert history.pages == 0
    assert history.has_next is False
    assert "page 1/1" in repr(history)


def test_orders_page_two_asks_for_the_second_page() -> None:
    """A page other than the first is requested with the page query."""
    source = account_source()
    source.pages["home/purchases?page=2"] = make_page([{"results": [order_payload()]}])
    history = signed_client(source).orders(page=2)

    assert history.page == 2
    assert "home/purchases?page=2" in source.calls


def test_orders_rejects_a_bad_page() -> None:
    """Page numbers start at 1."""
    with pytest.raises(ValueError, match="page"):
        signed_client(account_source()).orders(page=0)


# -- wishlist --------------------------------------------------------------


def test_wishlist_reports_that_the_site_switched_it_off() -> None:
    """There is no data to read, so the call raises with an explanation."""
    with pytest.raises(WishlistUnavailableError, match="unavailable"):
        signed_client(account_source()).wishlist()
