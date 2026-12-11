from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.security import create_access_token
from app.models.category import Category
from app.models.manufacturer import Manufacturer
from app.models.product import Product
from app.models.source import Source
from app.scrapers.base import ScrapedProduct, ScrapedVariant
from app.services.products import ProductRepository


@pytest.fixture
def api_headers(app_password: None) -> dict[str, str]:
    token, _ = create_access_token()
    return {"Authorization": f"Bearer {token}"}


def _shop(session: Session) -> Source:
    source = Source(
        slug="bergfreunde",
        kind="products",
        adapter="fake-product",
        enabled=True,
    )
    session.add(source)
    session.commit()
    session.refresh(source)
    return source


def _seed_product(
    session: Session,
    source: Source,
    *,
    title: str,
    url_slug: str,
    manufacturer: Manufacturer | None = None,
    category: Category | None = None,
    price: Decimal | None = None,
    price_max: Decimal | None = None,
    variants: list[ScrapedVariant] | None = None,
) -> Product:
    repository = ProductRepository(session)
    product = repository.create_product(
        title=title,
        manufacturer_id=manufacturer.id if manufacturer is not None else None,
        category_id=category.id if category is not None else None,
    )
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url=f"https://example.test/{url_slug}",
    )
    if price is not None:
        repository.update_scraped_source(
            link,
            ScrapedProduct(
                external_id=f"external-{url_slug}",
                title=title,
                price=price,
                price_max=price_max,
                currency="EUR",
                availability="in_stock",
                sizes=["40", "41"],
                variants=variants or [],
            ),
            scraped_at=link.created_at,
        )
    session.commit()
    return product


def test_list_products_returns_paginated_summary(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    shop = _shop(session)
    manufacturer = Manufacturer(name="La Sportiva", slug="la-sportiva")
    category = Category(name="Climbing shoes", slug="climbing-shoes")
    session.add(manufacturer)
    session.add(category)
    session.commit()
    session.refresh(manufacturer)
    session.refresh(category)
    _seed_product(
        session,
        shop,
        title="La Sportiva Solution",
        url_slug="solution",
        manufacturer=manufacturer,
        category=category,
        price=Decimal("99.90"),
    )

    response = client.get("/api/v1/products", headers=api_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["page"] == 1
    assert payload["per_page"] == 24
    assert payload["pages"] == 1
    item = payload["items"][0]
    assert item["title"] == "La Sportiva Solution"
    assert item["manufacturer"] == {
        "id": manufacturer.id,
        "name": "La Sportiva",
        "slug": "la-sportiva",
    }
    assert item["category"] == {
        "id": category.id,
        "name": "Climbing shoes",
        "slug": "climbing-shoes",
    }
    assert item["source_count"] == 1
    assert item["price_min"] == "99.90"
    assert item["price_max"] == "99.90"
    assert item["currency"] == "EUR"
    assert item["last_scraped_at"] is not None
    assert "sources" not in item


def test_list_products_filters_and_paginates(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    shop = _shop(session)
    la_sportiva = Manufacturer(name="La Sportiva", slug="la-sportiva")
    scarpa = Manufacturer(name="Scarpa", slug="scarpa")
    shoes = Category(name="Climbing shoes", slug="climbing-shoes")
    session.add(la_sportiva)
    session.add(scarpa)
    session.add(shoes)
    session.commit()
    for model in (la_sportiva, scarpa, shoes):
        session.refresh(model)

    _seed_product(
        session,
        shop,
        title="La Sportiva Solution",
        url_slug="solution",
        manufacturer=la_sportiva,
        category=shoes,
    )
    _seed_product(
        session,
        shop,
        title="Scarpa Instinct",
        url_slug="instinct",
        manufacturer=scarpa,
        category=shoes,
    )

    search = client.get(
        "/api/v1/products",
        params={"q": "solution"},
        headers=api_headers,
    ).json()
    assert search["total"] == 1
    assert search["items"][0]["title"] == "La Sportiva Solution"

    by_category = client.get(
        "/api/v1/products",
        params={"category": "climbing-shoes"},
        headers=api_headers,
    ).json()
    assert by_category["total"] == 2

    by_manufacturer = client.get(
        "/api/v1/products",
        params={"manufacturer": "scarpa"},
        headers=api_headers,
    ).json()
    assert by_manufacturer["total"] == 1
    assert by_manufacturer["items"][0]["title"] == "Scarpa Instinct"

    paged = client.get(
        "/api/v1/products",
        params={"page": 2, "per_page": 1},
        headers=api_headers,
    ).json()
    assert paged["total"] == 2
    assert paged["page"] == 2
    assert paged["pages"] == 2
    assert len(paged["items"]) == 1

    missing = client.get(
        "/api/v1/products",
        params={"category": "unknown"},
        headers=api_headers,
    ).json()
    assert missing["total"] == 0
    assert missing["items"] == []


def test_product_detail_returns_summary_and_sizes(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    shop = _shop(session)
    manufacturer = Manufacturer(name="La Sportiva", slug="la-sportiva")
    category = Category(name="Climbing shoes", slug="climbing-shoes")
    session.add(manufacturer)
    session.add(category)
    session.commit()
    session.refresh(manufacturer)
    session.refresh(category)
    product = _seed_product(
        session,
        shop,
        title="La Sportiva Solution",
        url_slug="solution",
        manufacturer=manufacturer,
        category=category,
        price=Decimal("99.90"),
        price_max=Decimal("119.90"),
        variants=[
            ScrapedVariant(
                size="40",
                price=Decimal("99.90"),
                currency="EUR",
                availability="in_stock",
            ),
            ScrapedVariant(
                size="41",
                price=Decimal("119.90"),
                currency="EUR",
                availability="in_stock",
            ),
        ],
    )

    response = client.get(
        f"/api/v1/products/{product.id}",
        headers=api_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == product.id
    assert payload["title"] == "La Sportiva Solution"
    assert payload["source_count"] == 1
    assert payload["sizes"] == ["40", "41"]
    assert payload["price_min"] == "99.90"
    assert payload["price_max"] == "119.90"
    assert payload["size_prices"] == [
        {
            "size": "40",
            "price": "99.90",
            "currency": "EUR",
            "source_slug": "bergfreunde",
        },
        {
            "size": "41",
            "price": "119.90",
            "currency": "EUR",
            "source_slug": "bergfreunde",
        },
    ]
    assert payload["manufacturer"]["slug"] == "la-sportiva"
    assert payload["category"]["slug"] == "climbing-shoes"
    assert len(payload["sources"]) == 1
    offer = payload["sources"][0]
    assert offer["source"]["slug"] == "bergfreunde"
    assert offer["url"] == "https://example.test/solution"
    assert offer["price_min"] == "99.90"
    assert offer["price_max"] == "119.90"
    assert offer["currency"] == "EUR"
    assert offer["sizes"] == ["40", "41"]
    assert offer["variants"] == [
        {
            "size": "40",
            "kind": "size",
            "value": "40",
            "unit": "EU",
            "label": "40",
            "color": None,
            "price": "99.90",
            "currency": "EUR",
            "availability": "in_stock",
            "list_price": None,
        },
        {
            "size": "41",
            "kind": "size",
            "value": "41",
            "unit": "EU",
            "label": "41",
            "color": None,
            "price": "119.90",
            "currency": "EUR",
            "availability": "in_stock",
            "list_price": None,
        },
    ]


def test_product_detail_without_sources_returns_empty_list(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    product = ProductRepository(session).create_product(title="Unlinked product")

    response = client.get(
        f"/api/v1/products/{product.id}",
        headers=api_headers,
    )

    assert response.status_code == 200
    assert response.json()["sources"] == []


def test_product_detail_unknown_returns_404(
    client: TestClient,
    api_headers: dict[str, str],
) -> None:
    response = client.get("/api/v1/products/9999", headers=api_headers)

    assert response.status_code == 404


def test_product_sources_returns_shop_offers(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    shop = _shop(session)
    product = _seed_product(
        session,
        shop,
        title="La Sportiva Solution",
        url_slug="solution",
        price=Decimal("99.90"),
    )

    response = client.get(
        f"/api/v1/products/{product.id}/sources",
        headers=api_headers,
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    offer = payload["items"][0]
    assert offer["source"] == {"id": shop.id, "slug": "bergfreunde"}
    assert offer["url"] == "https://example.test/solution"
    assert offer["price_min"] == "99.90"
    assert offer["price_max"] == "99.90"
    assert offer["currency"] == "EUR"
    assert offer["availability"] == "in_stock"
    assert offer["sizes"] == ["40", "41"]
    assert offer["variants"] == []
    assert offer["last_error"] is None


def test_product_sources_unknown_product_returns_404(
    client: TestClient,
    api_headers: dict[str, str],
) -> None:
    response = client.get("/api/v1/products/9999/sources", headers=api_headers)

    assert response.status_code == 404


def test_product_categories_include_product_counts(
    client: TestClient,
    session: Session,
    api_headers: dict[str, str],
) -> None:
    shop = _shop(session)
    shoes = Category(name="Climbing shoes", slug="climbing-shoes")
    unused = Category(name="Boots", slug="boots")
    session.add(shoes)
    session.add(unused)
    session.commit()
    session.refresh(shoes)
    session.refresh(unused)
    _seed_product(
        session,
        shop,
        title="La Sportiva Solution",
        url_slug="solution",
        category=shoes,
    )

    response = client.get("/api/v1/product-categories", headers=api_headers)

    assert response.status_code == 200
    items = {item["slug"]: item for item in response.json()["items"]}
    assert items["climbing-shoes"]["product_count"] == 1
    assert items["boots"]["product_count"] == 0
