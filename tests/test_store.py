"""Tests for the store page, store product and store search support.

Everything here is hermetic: pages are built with :func:`conftest.make_page` and
the store search server action is answered by an in-memory source, so no test
touches the network.
"""

from __future__ import annotations

import json

import pytest

from humblebundle import (
    AgeVerificationError,
    HumbleBundleClient,
    HumbleBundleError,
    PageDataError,
    Store,
    StoreProduct,
    StoreProductDetail,
    StoreProductNotFoundError,
    StoreSearch,
    StoreSort,
)

from conftest import FakeSource, make_page


def _section(
    title: str,
    feeds: list[dict[str, object]],
    *,
    key: str = "section-1",
) -> dict[str, object]:
    """Build one store section block (header + feedItems)."""
    return {"id": key, "header": {"title": title}, "feedItems": feeds}


def _product(
    key: str,
    title: str,
    *,
    slug: str | None = None,
    price: int = 1250,
    base: int = 2499,
    sale: bool = True,
) -> dict[str, object]:
    """Build one store product listing entry."""
    slug = slug or key
    return {
        "productKey": key,
        "title": title,
        "slug": slug,
        "url": f"/store/{slug}",
        "productType": "storefront-game-product",
        "platforms": ["windows"],
        "deliveryMethods": ["steam"],
        "displayPrice": {
            "sku": f"{key}_storefront_steam",
            "currentPrice": {
                "type": "centPrecision",
                "currencyCode": "USD",
                "centAmount": price,
                "fractionDigits": 2,
            },
            "basePrice": {
                "type": "centPrecision",
                "currencyCode": "USD",
                "centAmount": base,
                "fractionDigits": 2,
            },
            "isSale": sale,
            "validUntil": "2026-12-03T18:00:00.000Z",
            "choiceDiscountEligible": True,
            "choiceDiscountReductionPct": 5,
        },
    }


FEATURED = _product(
    "cultofthelamb_storefront_steam", "Cult of the Lamb", slug="cult-of-the-lamb"
)
DISCOUNTED = _product(
    "hades_storefront_steam", "Hades", slug="hades", price=999, base=2499
)

STORE_PAGE = make_page(
    [
        _section("Featured Deals", [{"relationTo": "products", "value": FEATURED}]),
        _section("Under $10", [{"relationTo": "products", "value": DISCOUNTED}], key="s2"),
    ]
)


# -- store landing page ----------------------------------------------------


def test_store_reads_sections_and_products(source_factory: type[FakeSource]) -> None:
    """The store page exposes its sections in order and merges the products."""
    client = HumbleBundleClient(source=source_factory({"store": STORE_PAGE}))

    store = client.store()

    assert isinstance(store, Store)
    assert [section.title for section in store.sections] == ["Featured Deals", "Under $10"]
    assert [section.key for section in store.sections] == ["featured-deals", "under-10"]
    assert list(store) == ["cultofthelamb_storefront_steam", "hades_storefront_steam"]
    assert store["hades_storefront_steam"].title == "Hades"


def test_store_product_price_and_discount(source_factory: type[FakeSource]) -> None:
    """Listing prices are read from ``displayPrice`` and the discount computed."""
    client = HumbleBundleClient(source=source_factory({"store": STORE_PAGE}))

    product = client.store()["hades_storefront_steam"]

    assert isinstance(product, StoreProduct)
    assert product.price is not None and product.price.amount == 9.99
    assert product.base_price is not None and product.base_price.amount == 24.99
    assert product.currency == "USD"
    assert product.discount_percent == 60
    assert product.on_sale is True
    assert product.choice_discount_percent == 5
    assert product.platforms == ("windows",)
    assert product.delivery_methods == ("steam",)
    assert product.url == "https://www.humblebundle.com/store/hades"


def test_store_section_lookup_is_case_insensitive(source_factory: type[FakeSource]) -> None:
    """``Store.section`` accepts a key, a title or a hyphenated title."""
    client = HumbleBundleClient(source=source_factory({"store": STORE_PAGE}))

    store = client.store()

    assert store.section("Featured Deals") is not None
    assert store.section("featured-deals") is not None
    assert store.section("UNDER-10") is not None
    assert store.section("nope") is None


def test_store_promotions(source_factory: type[FakeSource]) -> None:
    """Promotion cards linked from the landing block are exposed."""
    promo = {
        "title": "Summer Sale",
        "url": "/store/page/summer-sale",
        "slug": "summer-sale",
        "pageType": "store-promo",
    }
    page = make_page(
        [
            {
                "storeLayout": "featured",
                "feedItems": [
                    {"relationTo": "pages", "value": promo},
                    {"relationTo": "products", "value": FEATURED},
                ],
                "header": {"title": "Featured"},
            }
        ]
    )
    client = HumbleBundleClient(source=source_factory({"store": page}))

    store = client.store()

    assert [promotion.title for promotion in store.promotions] == ["Summer Sale"]
    assert store.promotions[0].url == "https://www.humblebundle.com/store/page/summer-sale"


def test_store_accepts_paths_and_urls(source_factory: type[FakeSource]) -> None:
    """Slugs and promotion paths are normalised before fetching."""
    page = make_page([_section("Promo", [{"value": FEATURED}])])
    source = source_factory(
        {
            "store/page/summer-sale": page,
            "store/cult-of-the-lamb": page,
        }
    )
    client = HumbleBundleClient(source=source)

    client.store("store/page/summer-sale")
    client.store("/cult-of-the-lamb")

    assert source.calls == ["store/page/summer-sale", "store/cult-of-the-lamb"]


def test_store_without_products_raises(source_factory: type[FakeSource]) -> None:
    """A page with no product data raises instead of returning an empty store."""
    client = HumbleBundleClient(source=source_factory({"store": make_page([])}))

    with pytest.raises(PageDataError):
        client.store()


def test_store_requires_a_path() -> None:
    """An empty path is rejected before any request is made."""
    with pytest.raises(ValueError):
        HumbleBundleClient(source=FakeSource({})).store("  ")


# -- store product page ----------------------------------------------------

PRODUCT_DETAIL = {
    "key": "cultofthelamb",
    "slug": "cult-of-the-lamb",
    "title": "Cult of the Lamb",
    "sku": "cultofthelamb_storefront_steam",
    "productType": "storefront-game-product",
    "description": "<p>Start a cult.</p><p>In a land of false prophets.</p>",
    "developers": [{"name": "Massive Monster"}],
    "publishers": [{"name": "Devolver Digital"}],
    "operatingSystems": [{"name": "Windows"}],
    "platforms": ["windows"],
    "heroImageUrl": "https://img.example/hero.jpg",
    "distributions": [
        {
            "key": "steam",
            "sku": "cultofthelamb_storefront_steam",
            "platforms": ["windows"],
            "via": "steam",
            "operatingSystems": ["windows"],
            "inventoryState": "available",
            "isRegionBlocked": False,
            "isDefault": True,
        }
    ],
    "editions": [
        {
            "key": "deluxe",
            "name": "Deluxe Edition",
            "sku": "cultofthelamb_deluxe_steam",
            "price": {"centAmount": 1999, "fractionDigits": 2, "currencyCode": "USD"},
        }
    ],
    "criticReviews": [
        {"source": "IGN", "score": "9/10", "reviewer": "Someone", "text": "Great"}
    ],
    "otherLinks": [{"title": "Official site", "url": "https://example.com"}],
    "carousel": [
        {"imageUrl": "https://img.example/one.jpg"},
        {"youtubeId": "abc123"},
    ],
    "genres": ["roguelike"],
    "storefrontProduct": {"genres": ["roguelike", "action"], "category": "games"},
    "esrbRating": "T",
    "esrbRatingDetails": ["Violence"],
    "minimumAge": 12,
    "systemRequirements": "<ul><li>OS: Windows 10</li></ul>",
    "legalDisclaimer": "Cult of the Lamb is a trademark.",
    "purchaseLimit": 5,
    "releaseTag": None,
    "dlc": False,
    "outOfKeys": False,
    "lowOnKeys": True,
    "isAvailableInThisCountry": True,
    "unavailable": False,
    "requiresSteamLinking": True,
}

PRICE_BLOCK = {
    "sku": "cultofthelamb_storefront_steam",
    "currentPrice": {
        "type": "centPrecision",
        "currencyCode": "USD",
        "centAmount": 1250,
        "fractionDigits": 2,
    },
    "basePrice": {
        "type": "centPrecision",
        "currencyCode": "USD",
        "centAmount": 2499,
        "fractionDigits": 2,
    },
    "isSale": True,
    "validUntil": "2026-12-03T18:00:00.000Z",
    "choiceDiscountEligible": True,
    "choiceDiscountReductionPct": 5,
}

PRODUCT_PAGE = make_page([PRODUCT_DETAIL, PRICE_BLOCK])


def test_store_product_reads_the_detail_page(
    source_factory: type[FakeSource],
) -> None:
    """The product page yields description, credits, media, ratings and editions."""
    client = HumbleBundleClient(
        source=source_factory({"store/cult-of-the-lamb": PRODUCT_PAGE})
    )

    product = client.store_product("cult-of-the-lamb")

    assert isinstance(product, StoreProductDetail)
    assert product.title == "Cult of the Lamb"
    assert product.slug == "cult-of-the-lamb"
    assert product.developers == ("Massive Monster",)
    assert product.publishers == ("Devolver Digital",)
    assert product.genres == ("roguelike", "action")
    assert product.operating_systems == ("Windows",)
    assert product.description_text == "Start a cult.\nIn a land of false prophets."
    assert "https://www.youtube.com/watch?v=abc123" in product.media
    assert product.esrb_rating == "T"
    assert product.esrb_descriptors == ("Violence",)
    assert product.minimum_age == 12
    assert product.purchase_limit == 5
    assert product.low_on_keys is True
    assert product.out_of_keys is False
    assert product.requires_steam_linking is True
    assert product.available is True
    assert product.legal_disclaimer == "Cult of the Lamb is a trademark."
    assert product.system_requirements_text == "OS: Windows 10"


def test_store_product_uses_the_matching_price_block(
    source_factory: type[FakeSource],
) -> None:
    """Prices live in a separate object, matched on the product's SKU."""
    other = dict(PRICE_BLOCK, sku="something-else", currentPrice=None)
    page = make_page([PRODUCT_DETAIL, other, PRICE_BLOCK])
    client = HumbleBundleClient(source=source_factory({"store/cult-of-the-lamb": page}))

    product = client.store_product("cult-of-the-lamb")

    assert product.price is not None and product.price.amount == 12.5
    assert product.base_price is not None and product.base_price.amount == 24.99
    assert product.discount_percent == 50
    assert product.on_sale is True
    assert product.sku == "cultofthelamb_storefront_steam"


def test_store_product_reads_editions_and_links(
    source_factory: type[FakeSource],
) -> None:
    """Editions, distributions, critic reviews and outbound links are parsed."""
    client = HumbleBundleClient(
        source=source_factory({"store/cult-of-the-lamb": PRODUCT_PAGE})
    )

    product = client.store_product("cult-of-the-lamb")

    assert [edition.name for edition in product.editions] == ["Deluxe Edition"]
    assert product.editions[0].price is not None
    assert product.distributions[0].via == "steam"
    assert product.delivery_methods == ("steam",)
    assert product.critic_reviews[0].source == "IGN"
    assert product.links[0].url == "https://example.com"


def test_store_product_missing_detail_raises(
    source_factory: type[FakeSource],
) -> None:
    """A page without product data raises a store-specific error."""
    client = HumbleBundleClient(
        source=source_factory({"store/ghost": make_page([{"notAProduct": True}])})
    )

    with pytest.raises(StoreProductNotFoundError):
        client.store_product("ghost")


def test_store_product_requires_a_slug() -> None:
    """An empty slug is rejected before any request is made."""
    with pytest.raises(ValueError):
        HumbleBundleClient(source=FakeSource({})).store_product(" ")


# -- age gate --------------------------------------------------------------

AGE_GATE_PAGE = (
    "<!doctype html><html><head><title>Age Verification</title></head>"
    "<body><form action='/store/monster-hunter-wilds/age-gate'></form></body></html>"
)


def test_age_gate_is_answered_with_the_default_birthdate() -> None:
    """The client sets the verification cookie and re-fetches the page."""

    class GateSource(FakeSource):
        def __init__(self) -> None:
            super().__init__({"store/monster-hunter-wilds": AGE_GATE_PAGE})
            self.cookies: dict[str, str] = {}

        def set_cookie(self, name: str, value: str, *, domain: str = "") -> None:
            self.cookies[name] = value
            self.pages["store/monster-hunter-wilds"] = PRODUCT_PAGE

    source = GateSource()
    client = HumbleBundleClient(source=source)

    product = client.store_product("monster-hunter-wilds")

    assert product.title == "Cult of the Lamb"
    assert source.cookies == {"age_gate_verified_birthdate": "1990-01-01"}
    assert source.calls == ["store/monster-hunter-wilds", "store/monster-hunter-wilds"]


def test_age_gate_accepts_a_per_call_birthdate() -> None:
    """``birthdate`` overrides the client default for one call."""

    class GateSource(FakeSource):
        def __init__(self) -> None:
            super().__init__({"store/monster-hunter-wilds": AGE_GATE_PAGE})
            self.cookies: dict[str, str] = {}

        def set_cookie(self, name: str, value: str, *, domain: str = "") -> None:
            self.cookies[name] = value
            self.pages["store/monster-hunter-wilds"] = PRODUCT_PAGE

    source = GateSource()
    client = HumbleBundleClient(source=source)

    client.store_product("monster-hunter-wilds", birthdate="2001-02-03")

    assert source.cookies == {"age_gate_verified_birthdate": "2001-02-03"}


def test_age_gate_can_be_disabled() -> None:
    """With ``age_gate_birthdate=None`` the client refuses to guess."""
    client = HumbleBundleClient(
        source=FakeSource({"store/monster-hunter-wilds": AGE_GATE_PAGE}),
        age_gate_birthdate=None,
    )

    with pytest.raises(AgeVerificationError):
        client.store_product("monster-hunter-wilds")


def test_age_gate_without_cookie_support_raises() -> None:
    """A transport without ``set_cookie`` cannot answer the gate."""
    client = HumbleBundleClient(
        source=FakeSource({"store/monster-hunter-wilds": AGE_GATE_PAGE})
    )

    with pytest.raises(AgeVerificationError):
        client.store_product("monster-hunter-wilds")


def test_invalid_birthdate_is_rejected() -> None:
    """The birthdate must be a ``YYYY-MM-DD`` string."""
    with pytest.raises(ValueError):
        HumbleBundleClient(source=FakeSource({}), age_gate_birthdate="1990/01/01")


# -- search ----------------------------------------------------------------

SEARCH_BLOCK = {
    "products": [FEATURED, DISCOUNTED],
    "pagination": {"page": 1, "totalPages": 3, "total": 61},
    "facets": {"genres": {"rpg": 14, "action": 17}, "platforms": {"windows": 61}},
    "success": True,
}

SEARCH_FLIGHT = "1:" + json.dumps(SEARCH_BLOCK) + "\n"

CHUNK_HTML = '<script src="/_next/static/chunks/app.js"></script>'
CHUNK_JS = (
    'createServerReference("601e13d796e53af0152703311184cbdbdf3c15f225",'
    'callServer,"searchProducts",null)'
)


class SearchSource(FakeSource):
    """Source that records POSTs and answers the store search action."""

    def __init__(self, pages: dict[str, str]) -> None:
        super().__init__(pages)
        self.posts: list[tuple[str, dict[str, str], dict[str, str]]] = []

    def post_text(
        self,
        path_or_url: str,
        data: object,
        *,
        headers: dict[str, str] | None = None,
    ) -> str:
        self.calls.append(path_or_url)
        self.posts.append((path_or_url, dict(data), dict(headers or {})))  # type: ignore[arg-type]
        return SEARCH_FLIGHT


def _search_source() -> SearchSource:
    return SearchSource({"search": CHUNK_HTML, "/_next/static/chunks/app.js": CHUNK_JS})


def test_store_search_discovers_the_action_and_parses_results() -> None:
    """The action id is read from the site's chunks, then used for the POST."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    results = client.store_search("cult")

    assert isinstance(results, StoreSearch)
    assert results.total == 61
    assert results.pages == 3
    assert results.page == 1
    assert results.has_next is True
    assert results.has_previous is False
    assert list(results) == ["cultofthelamb_storefront_steam", "hades_storefront_steam"]
    assert results.facets["genres"] == {"rpg": 14, "action": 17}

    path, fields, headers = source.posts[0]
    assert path == "search?query=cult"
    assert fields["_1_query"] == "cult"
    assert fields["_1_page"] == "1"
    assert fields["_1_hitsPerPage"] == "25"
    assert fields["0"].startswith("[")
    assert headers["next-action"] == "601e13d796e53af0152703311184cbdbdf3c15f225"
    assert headers["Accept"] == "text/x-component"


def test_store_search_caches_the_action_id() -> None:
    """The chunk is only scanned once per client."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    client.store_search("a")
    client.store_search("b")

    assert source.calls.count("search") == 1
    assert len(source.posts) == 2


def test_store_search_accepts_an_action_override() -> None:
    """``store_search_action`` skips discovery entirely."""
    source = SearchSource({})
    client = HumbleBundleClient(source=source, store_search_action="a" * 40)

    client.store_search("cult")

    assert source.calls == ["search?query=cult"]


def test_store_search_sends_sort_and_filters() -> None:
    """Sort order and refinements are encoded for the server action."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    results = client.store_search(
        "cult",
        page=2,
        per_page=50,
        sort="top-discounts",
        genres=["rpg"],
        platforms="windows",
    )

    _, fields, _ = source.posts[0]
    assert fields["_1_page"] == "2"
    assert fields["_1_hitsPerPage"] == "50"
    assert fields["_1_sort"] == "top-discounts"
    filters = json.loads(fields["_1_filters"])
    assert filters == {
        "refinementList": {"genres": ["rpg"], "platforms": ["windows"]}
    }
    assert results.sort == "top-discounts"
    assert results.refinements == {"genres": ("rpg",), "platforms": ("windows",)}


def test_store_search_omits_relevance_sort() -> None:
    """Relevance is the site default, so no ``_1_sort`` field is sent."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    results = client.store_search("cult", sort=StoreSort.RELEVANCE)

    _, fields, _ = source.posts[0]
    assert "_1_sort" not in fields
    assert results.sort is None


def test_store_search_without_query_browses_the_store() -> None:
    """An empty query posts to ``search`` and sends an empty ``_1_query``."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    client.store_search()

    path, fields, _ = source.posts[0]
    assert path == "search"
    assert fields["_1_query"] == ""


def test_store_search_validates_arguments() -> None:
    """Invalid paging and sort values are rejected before any request."""
    client = HumbleBundleClient(source=SearchSource({}))

    with pytest.raises(ValueError):
        client.store_search("x", page=0)
    with pytest.raises(ValueError):
        client.store_search("x", per_page=0)
    with pytest.raises(ValueError):
        client.store_search("x", per_page=101)
    with pytest.raises(ValueError):
        client.store_search("x", sort="cheapest")


def test_store_search_requires_a_transport_that_can_post() -> None:
    """A ``get_text``-only source cannot run a search."""
    client = HumbleBundleClient(
        source=FakeSource({"search": CHUNK_HTML, "/_next/static/chunks/app.js": CHUNK_JS}),
        store_search_action="a" * 40,
    )

    with pytest.raises(HumbleBundleError):
        client.store_search("cult")


def test_store_search_reports_a_failed_search() -> None:
    """A ``success: false`` response raises instead of returning no results."""
    failure = {"products": [], "pagination": {}, "success": False, "error": "boom"}

    class FailingSource(SearchSource):
        def post_text(self, *args: object, **kwargs: object) -> str:
            return "1:" + json.dumps(failure) + "\n"

    client = HumbleBundleClient(
        source=FailingSource({}), store_search_action="a" * 40
    )

    with pytest.raises(PageDataError, match="boom"):
        client.store_search("cult")


def test_store_search_without_action_raises() -> None:
    """When no chunk registers the action, the error explains the override."""
    client = HumbleBundleClient(
        source=FakeSource({"search": CHUNK_HTML, "/_next/static/chunks/app.js": "noop"})
    )

    with pytest.raises(PageDataError, match="store_search_action"):
        client.store_search("cult")


def test_store_search_paging_helpers() -> None:
    """``next_page`` and ``previous_page`` re-run the search with new paging."""
    source = _search_source()
    client = HumbleBundleClient(source=source)

    results = client.store_search("cult")

    results.next_page()

    path, fields, _ = source.posts[1]
    assert path == "search?query=cult"
    assert fields["_1_page"] == "2"
    assert fields["_1_hitsPerPage"] == "25"

    with pytest.raises(ValueError):
        results.previous_page()


def test_store_sort_coercion() -> None:
    """Sort sorts accept canonical values and friendly aliases."""
    assert StoreSort.coerce("a-z") is StoreSort.ALPHABETICAL
    assert StoreSort.coerce("discounts") is StoreSort.TOP_DISCOUNTS
    assert StoreSort.coerce("new") is StoreSort.NEWEST
    assert StoreSort.coerce(None) is StoreSort.RELEVANCE
    assert StoreSort.coerce(StoreSort.NEWEST) is StoreSort.NEWEST
    assert StoreSort.RELEVANCE.request_value == ""
    assert StoreSort.NEWEST.request_value == "newest"


# -- serialisation ---------------------------------------------------------


def test_store_to_dict_is_json_safe(source_factory: type[FakeSource]) -> None:
    """The store page serialises its sections, promotions and products."""
    client = HumbleBundleClient(source=source_factory({"store": STORE_PAGE}))

    payload = client.store().to_dict()

    assert payload["url"] == "https://www.humblebundle.com/store"
    assert [section["title"] for section in payload["sections"]] == [
        "Featured Deals",
        "Under $10",
    ]
    assert payload["products"]["hades_storefront_steam"]["price"]["amount"] == 9.99
    assert "raw" not in payload
    json.dumps(payload)


def test_store_product_to_dict_is_json_safe(
    source_factory: type[FakeSource],
) -> None:
    """The product detail serialises nested editions, links and reviews."""
    client = HumbleBundleClient(
        source=source_factory({"store/cult-of-the-lamb": PRODUCT_PAGE})
    )

    payload = client.store_product("cult-of-the-lamb").to_dict()

    assert payload["developers"] == ["Massive Monster"]
    assert payload["editions"][0]["name"] == "Deluxe Edition"
    assert payload["links"][0]["url"] == "https://example.com"
    json.dumps(payload)


def test_store_search_to_dict_is_json_safe() -> None:
    """The search page serialises its query, paging and facets."""
    client = HumbleBundleClient(source=_search_source(), store_search_action="a" * 40)

    payload = client.store_search("cult", genres=["rpg"]).to_dict()

    assert payload["query"] == "cult"
    assert payload["total"] == 61
    assert payload["refinements"] == {"genres": ["rpg"]}
    assert payload["facets"]["genres"]["rpg"] == 14
    assert len(payload["products"]) == 2
    json.dumps(payload)


def test_store_repr_mentions_sections_and_counts(
    source_factory: type[FakeSource],
) -> None:
    """Repr stays short and informative."""
    client = HumbleBundleClient(source=source_factory({"store": STORE_PAGE}))

    assert repr(client.store()) == "Store(2 sections, 2 products)"
