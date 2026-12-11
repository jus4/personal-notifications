from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.security import create_access_token
from app.models.category import Category
from app.models.manufacturer import Manufacturer
from app.models.product_attribute import ProductAttribute
from app.models.product_variant import ProductSourceVariant
from app.models.source import Source
from app.scrapers.base import ScrapedProduct, ScrapedVariant
from app.services.products import ProductRepository


@pytest.fixture
def api_headers(app_password: None) -> dict[str, str]:
    token, _ = create_access_token()
    return {"Authorization": f"Bearer {token}"}


def _setup(session: Session) -> tuple[Source, Category, Manufacturer, Manufacturer]:
    source = Source(
        slug="tradeinn",
        kind="products",
        adapter="tradeinn_html",
        enabled=True,
    )
    ropes = Category(name="Ropes", slug="ropes")
    mammut = Manufacturer(name="Mammut", slug="mammut")
    beal = Manufacturer(name="Beal", slug="beal")
    session.add_all([source, ropes, mammut, beal])
    session.commit()
    for model in (source, ropes, mammut, beal):
        session.refresh(model)
    return source, ropes, mammut, beal


def _add_rope(
    session: Session,
    source: Source,
    category: Category,
    manufacturer: Manufacturer | None,
    *,
    title: str,
    url_slug: str,
    variants: list[ScrapedVariant],
    price: Decimal,
    price_max: Decimal,
) -> int:
    repository = ProductRepository(session)
    product = repository.create_product(
        title=title,
        manufacturer_id=manufacturer.id if manufacturer is not None else None,
        category_id=category.id,
    )
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url=f"https://example.test/{url_slug}",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id=url_slug,
            title=title,
            price=price,
            price_max=price_max,
            currency="EUR",
            availability="in_stock",
            sizes=[variant.size for variant in variants],
            variants=variants,
        ),
        scraped_at=link.created_at,
    )
    session.commit()
    return product.id or 0


def _two_length_products(
    session: Session,
) -> tuple[Source, Category, Manufacturer, Manufacturer, int, int]:
    source, ropes, mammut, beal = _setup(session)
    first = _add_rope(
        session,
        source,
        ropes,
        mammut,
        title="Mammut Crag 9.8",
        url_slug="mammut-crag",
        variants=[
            ScrapedVariant(
                size="50 m",
                price=Decimal("200.00"),
                currency="EUR",
                availability="in_stock",
            ),
            ScrapedVariant(
                size="70 m",
                price=Decimal("100.00"),
                currency="EUR",
                availability="in_stock",
            ),
        ],
        price=Decimal("100.00"),
        price_max=Decimal("200.00"),
    )
    second = _add_rope(
        session,
        source,
        ropes,
        beal,
        title="Beal Opera 8.5",
        url_slug="beal-opera",
        variants=[
            ScrapedVariant(
                size="50 m",
                price=Decimal("150.00"),
                currency="EUR",
                availability="in_stock",
            ),
            ScrapedVariant(
                size="70 m",
                price=Decimal("300.00"),
                currency="EUR",
                availability="in_stock",
            ),
        ],
        price=Decimal("150.00"),
        price_max=Decimal("300.00"),
    )
    return source, ropes, mammut, beal, first, second


def test_update_indexes_length_variants_and_attributes(session: Session) -> None:
    source, ropes, mammut, _ = _setup(session)
    _add_rope(
        session,
        source,
        ropes,
        mammut,
        title="Mammut Crag 9.8",
        url_slug="mammut-crag",
        variants=[
            ScrapedVariant(
                size="50 m",
                price=Decimal("129.99"),
                currency="EUR",
                availability="in_stock",
            ),
            ScrapedVariant(
                size="70 m",
                price=Decimal("151.99"),
                currency="EUR",
                availability="in_stock",
            ),
        ],
        price=Decimal("129.99"),
        price_max=Decimal("151.99"),
    )

    variants = session.exec(
        select(ProductSourceVariant).order_by(ProductSourceVariant.value)
    ).all()
    attributes = session.exec(
        select(ProductAttribute).order_by(ProductAttribute.value)
    ).all()

    assert [(item.kind, item.value, item.unit) for item in variants] == [
        ("length", "50", "m"),
        ("length", "70", "m"),
    ]
    assert [(item.kind, item.value, item.price_min) for item in attributes] == [
        ("length", "50", Decimal("129.99")),
        ("length", "70", Decimal("151.99")),
    ]


def test_out_of_stock_length_is_not_an_attribute(session: Session) -> None:
    source, ropes, mammut, _ = _setup(session)
    _add_rope(
        session,
        source,
        ropes,
        mammut,
        title="Mammut Crag 9.8",
        url_slug="mammut-crag",
        variants=[
            ScrapedVariant(
                size="50 m",
                price=Decimal("129.99"),
                currency="EUR",
                availability="out_of_stock",
            ),
            ScrapedVariant(
                size="70 m",
                price=Decimal("151.99"),
                currency="EUR",
                availability="in_stock",
            ),
        ],
        price=Decimal("151.99"),
        price_max=Decimal("151.99"),
    )

    attributes = session.exec(select(ProductAttribute)).all()
    page = ProductRepository(session).list_products(
        category_slug="ropes",
        variant_filters={"length": ["50"]},
    )

    assert [(item.kind, item.value) for item in attributes] == [("length", "70")]
    assert page.total == 0


def test_filter_and_sort_by_matched_variant_price(session: Session) -> None:
    _, _, _, _, first, second = _two_length_products(session)
    repository = ProductRepository(session)

    by_product_price = repository.list_products(category_slug="ropes", sort="price")
    assert [card.product.id for card in by_product_price.products] == [first, second]

    filtered = repository.list_products(
        category_slug="ropes",
        variant_filters={"length": ["50"]},
        sort="price",
    )

    assert [card.product.id for card in filtered.products] == [second, first]
    assert [card.matched.price_min for card in filtered.products if card.matched] == [
        Decimal("150.00"),
        Decimal("200.00"),
    ]
    assert all(card.available_lengths == ["50", "70"] for card in filtered.products)


def test_length_filter_matches_title_fallback(session: Session) -> None:
    source, ropes, beal, _ = _setup(session)
    repository = ProductRepository(session)
    product = repository.create_product(
        title="Beal Rope 80 m",
        category_id=ropes.id,
        manufacturer_id=beal.id,
    )
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url="https://example.test/beal-80",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="beal-80",
            title="Beal Rope 80 m",
            price=Decimal("120.00"),
            currency="EUR",
            availability="in_stock",
        ),
        scraped_at=link.created_at,
    )
    session.commit()

    page = repository.list_products(
        category_slug="ropes",
        variant_filters={"length": ["80"]},
        sort="price",
    )

    assert page.total == 1
    card = page.products[0]
    assert card.matched is not None
    assert card.matched.value == "80"
    assert card.matched.price_min == Decimal("120.00")
    assert card.matched.source_slug == "tradeinn"
    assert card.matched.url == "https://example.test/beal-80"
    assert card.available_lengths == ["80"]


def test_length_without_variant_price_uses_offer_price(session: Session) -> None:
    source, ropes, beal, _ = _setup(session)
    repository = ProductRepository(session)
    product = repository.create_product(
        title="Beal Opera 8.5",
        category_id=ropes.id,
        manufacturer_id=beal.id,
    )
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url="https://example.test/beal-opera",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="beal-opera",
            title="Beal Opera 8.5",
            price=Decimal("139.00"),
            currency="EUR",
            availability="in_stock",
            variants=[
                ScrapedVariant(size="70 m", availability="in_stock"),
            ],
        ),
        scraped_at=link.created_at,
    )
    session.commit()

    page = repository.list_products(
        category_slug="ropes",
        variant_filters={"length": ["70"]},
    )

    assert page.total == 1
    card = page.products[0]
    assert card.matched is not None
    assert card.matched.price_min == Decimal("139.00")
    assert card.matched.url == "https://example.test/beal-opera"


def test_in_stock_filter_excludes_unavailable_products(session: Session) -> None:
    source, ropes, beal, _ = _setup(session)
    repository = ProductRepository(session)
    product = repository.create_product(
        title="Beal Opera 8.5",
        category_id=ropes.id,
        manufacturer_id=beal.id,
    )
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url="https://example.test/beal-opera",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="beal-opera",
            title="Beal Opera 8.5",
            price=Decimal("150.00"),
            currency="EUR",
            availability="out_of_stock",
        ),
        scraped_at=link.created_at,
    )
    session.commit()

    assert repository.list_products().total == 1
    assert repository.list_products(in_stock=True).total == 0


def test_product_filters_include_length_and_manufacturer_counts(
    session: Session,
) -> None:
    _two_length_products(session)
    repository = ProductRepository(session)

    filters = repository.list_product_filters(category_slug="ropes")

    assert filters.length is not None
    assert filters.length.unit == "m"
    assert [(item.value, item.count) for item in filters.length.values] == [
        ("50", 2),
        ("70", 2),
    ]
    assert [(item.slug, item.count) for item in filters.manufacturer] == [
        ("beal", 1),
        ("mammut", 1),
    ]

    filtered = repository.list_product_filters(
        category_slug="ropes",
        manufacturer_slug="mammut",
    )
    assert filtered.length is not None
    assert [(item.value, item.count) for item in filtered.length.values] == [
        ("50", 1),
        ("70", 1),
    ]


def test_api_filters_sort_and_matched_block(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    _, _, _, _, first, second = _two_length_products(session)

    response = client.get(
        "/api/v1/products",
        params={"category": "ropes", "length": "50 m", "sort": "price"},
        headers=api_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert [item["id"] for item in payload["items"]] == [second, first]
    matched = payload["items"][0]["matched"]
    assert matched == {
        "kind": "length",
        "value": "50",
        "unit": "m",
        "price_min": "150.00",
        "currency": "EUR",
        "source_slug": "tradeinn",
        "url": "https://example.test/beal-opera",
    }
    assert payload["items"][0]["available_lengths"] == ["50", "70"]


def test_api_rejects_invalid_length_and_sort(
    client: TestClient,
    api_headers: dict[str, str],
) -> None:
    length_response = client.get(
        "/api/v1/products",
        params={"length": "wide"},
        headers=api_headers,
    )
    sort_response = client.get(
        "/api/v1/products",
        params={"sort": "newest"},
        headers=api_headers,
    )

    assert length_response.status_code == 400
    assert sort_response.status_code == 400


def test_api_product_filters(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    _two_length_products(session)

    response = client.get(
        "/api/v1/product-filters",
        params={"category": "ropes"},
        headers=api_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["length"] == {
        "unit": "m",
        "values": [
            {"value": "50", "count": 2},
            {"value": "70", "count": 2},
        ],
    }
    assert payload["manufacturer"] == [
        {"slug": "beal", "name": "Beal", "count": 1},
        {"slug": "mammut", "name": "Mammut", "count": 1},
    ]
