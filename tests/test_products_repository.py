from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlmodel import Session, select

from app.models.category import Category
from app.models.manufacturer import Manufacturer
from app.models.product import Product
from app.models.product_attribute import ProductAttribute
from app.models.product_source import ProductSource
from app.models.source import Source
from app.scrapers.base import ScrapedProduct, ScrapedVariant
from app.services.products import ProductRepository


def _shop(session: Session, slug: str = "bergfreunde") -> Source:
    source = Source(
        slug=slug,
        kind="products",
        adapter="bergfreunde_html",
        enabled=True,
    )
    session.add(source)
    session.commit()
    session.refresh(source)
    return source


def _manufacturer(session: Session) -> Manufacturer:
    manufacturer = Manufacturer(name="La Sportiva", slug="la-sportiva")
    session.add(manufacturer)
    session.commit()
    session.refresh(manufacturer)
    return manufacturer


def _category(session: Session) -> Category:
    category = Category(name="Climbing shoes", slug="climbing-shoes")
    session.add(category)
    session.commit()
    session.refresh(category)
    return category


def test_create_product_requires_title(session: Session) -> None:
    with pytest.raises(ValueError, match="title is required"):
        ProductRepository(session).create_product(title="   ")


def test_add_product_source_validates_shop_and_duplicates(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="La Sportiva Solution")
    shop = _shop(session)
    url = "https://www.bergfreunde.fi/la-sportiva-solution-kiipeilykengaet/"

    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url=url,
    )

    assert link.product_id == product.id
    assert link.source_id == shop.id
    assert link.sizes == []

    with pytest.raises(ValueError, match="already linked"):
        repository.add_product_source(
            product_id=product.id or 0,
            source_id=shop.id or 0,
            url=url,
        )

    job_shop = Source(
        slug="job-shop",
        kind="jobs",
        adapter="jobly_html",
        url="https://example.test/jobs",
    )
    session.add(job_shop)
    session.commit()
    session.refresh(job_shop)

    with pytest.raises(ValueError, match="Product source not found"):
        repository.add_product_source(
            product_id=product.id or 0,
            source_id=job_shop.id or 0,
            url="https://example.test/product",
        )


def test_update_scraped_source_and_product_detail(session: Session) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="La Sportiva Solution")
    shop = _shop(session)
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url="https://www.bergfreunde.fi/la-sportiva-solution-kiipeilykengaet/",
    )
    scraped_at = datetime(2026, 11, 12, 12, 0, tzinfo=UTC)
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="301-0448",
            title="La Sportiva - Solution - Kiipeilykengät",
            url=link.url,
            price=Decimal("131.96"),
            currency="EUR",
            availability="in_stock",
            image_url="https://example.test/large.jpg",
            sizes=["34", "34,5", "35"],
            raw_data={"link": link.url},
        ),
        scraped_at=scraped_at,
    )
    session.commit()

    detail = repository.get_product_detail(product.id or 0)

    assert detail is not None
    assert detail.price_min == Decimal("131.96")
    assert detail.price_max == Decimal("131.96")
    assert detail.size_prices == []
    assert detail.currency == "EUR"
    assert detail.last_scraped_at == scraped_at
    assert detail.image_url == "https://example.test/large.jpg"
    assert detail.sizes == ["34", "34.5", "35"]
    assert detail.sources[0].sizes == ["34", "34.5", "35"]
    assert detail.sources[0].source.slug == "bergfreunde"
    assert detail.sources[0].link.external_id == "301-0448"


def test_price_range_and_size_prices_ignore_out_of_stock_variants(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="Ocun Havoc")
    bergfreunde = _shop(session)
    hardloop = _shop(session, "hardloop")
    scraped_at = datetime(2026, 11, 12, 8, 0, tzinfo=UTC)

    bergfreunde_link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=bergfreunde.id or 0,
        url="https://example.test/havoc-bergfreunde",
    )
    hardloop_link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=hardloop.id or 0,
        url="https://example.test/havoc-hardloop",
    )

    repository.update_scraped_source(
        bergfreunde_link,
        ScrapedProduct(
            external_id="bergfreunde",
            title="Ocun Havoc",
            price=Decimal("103.00"),
            price_max=Decimal("114.99"),
            currency="EUR",
            availability="in_stock",
            variants=[
                ScrapedVariant(
                    size="43",
                    price=Decimal("103.00"),
                    currency="EUR",
                    availability="in_stock",
                ),
                ScrapedVariant(
                    size="37",
                    price=Decimal("114.99"),
                    currency="EUR",
                    availability="in_stock",
                ),
                ScrapedVariant(
                    size="38",
                    price=Decimal("99.00"),
                    currency="EUR",
                    availability="out_of_stock",
                ),
            ],
        ),
        scraped_at=scraped_at,
    )
    repository.update_scraped_source(
        hardloop_link,
        ScrapedProduct(
            external_id="hardloop",
            title="Ocun Havoc",
            price=Decimal("104.99"),
            price_max=Decimal("120.00"),
            currency="EUR",
            availability="in_stock",
            variants=[
                ScrapedVariant(
                    size="37",
                    price=Decimal("104.99"),
                    currency="EUR",
                    availability="in_stock",
                ),
                ScrapedVariant(
                    size="43",
                    price=Decimal("120.00"),
                    currency="EUR",
                    availability="in_stock",
                ),
            ],
        ),
        scraped_at=scraped_at,
    )
    session.commit()

    page = repository.list_products()
    detail = repository.get_product_detail(product.id or 0)

    assert page.products[0].price_min == Decimal("103.00")
    assert page.products[0].price_max == Decimal("120.00")
    assert detail is not None
    assert detail.price_min == Decimal("103.00")
    assert detail.price_max == Decimal("120.00")
    assert [
        (item.size, item.price, item.source_slug) for item in detail.size_prices
    ] == [
        ("37", Decimal("104.99"), "hardloop"),
        ("43", Decimal("103.00"), "bergfreunde"),
    ]


def test_list_products_aggregates_offers(session: Session) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="La Sportiva Solution")
    shop = _shop(session)
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url="https://example.test/solution",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="1",
            title="Solution",
            price=Decimal("99.90"),
            currency="EUR",
            sizes=["40"],
        ),
        scraped_at=datetime(2026, 11, 12, 8, 0, tzinfo=UTC),
    )
    session.commit()

    page = repository.list_products()

    assert page.total == 1
    assert page.products[0].product.title == "La Sportiva Solution"
    assert page.products[0].source_count == 1
    assert page.products[0].price_min == Decimal("99.90")
    assert page.products[0].price_max == Decimal("99.90")
    assert page.products[0].currency == "EUR"


def test_lowest_price_ignores_out_of_stock_sources(session: Session) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="Scarpa Drago")
    in_stock_shop = _shop(session)
    out_of_stock_shop = _shop(session, "hardloop")

    in_stock_link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=in_stock_shop.id or 0,
        url="https://example.test/drago-in-stock",
    )
    out_of_stock_link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=out_of_stock_shop.id or 0,
        url="https://example.test/drago-out-of-stock",
    )
    scraped_at = datetime(2026, 11, 12, 8, 0, tzinfo=UTC)
    repository.update_scraped_source(
        in_stock_link,
        ScrapedProduct(
            external_id="in-stock",
            title="Scarpa Drago",
            price=Decimal("131.21"),
            currency="EUR",
            availability="in_stock",
        ),
        scraped_at=scraped_at,
    )
    repository.update_scraped_source(
        out_of_stock_link,
        ScrapedProduct(
            external_id="out-of-stock",
            title="Scarpa Drago",
            price=Decimal("41.03"),
            currency="EUR",
            availability="out_of_stock",
        ),
        scraped_at=scraped_at,
    )
    session.commit()

    page = repository.list_products()
    detail = repository.get_product_detail(product.id or 0)

    assert page.products[0].price_min == Decimal("131.21")
    assert page.products[0].price_max == Decimal("131.21")
    assert detail is not None
    assert detail.price_min == Decimal("131.21")
    assert detail.price_max == Decimal("131.21")


def test_lowest_price_is_none_when_all_sources_are_out_of_stock(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="Scarpa Drago")
    shop = _shop(session)
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url="https://example.test/drago",
    )
    repository.update_scraped_source(
        link,
        ScrapedProduct(
            external_id="out-of-stock",
            title="Scarpa Drago",
            price=Decimal("41.03"),
            currency="EUR",
            availability="out_of_stock",
        ),
        scraped_at=datetime(2026, 11, 12, 8, 0, tzinfo=UTC),
    )
    session.commit()

    page = repository.list_products()
    detail = repository.get_product_detail(product.id or 0)

    assert page.products[0].price_min is None
    assert page.products[0].price_max is None
    assert detail is not None
    assert detail.price_min is None
    assert detail.price_max is None
    assert detail.size_prices == []


def test_remove_product_source(session: Session) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="La Sportiva Solution")
    shop = _shop(session)
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url="https://example.test/solution",
    )

    assert repository.remove_product_source(
        product_id=product.id or 0, link_id=link.id or 0
    )
    assert session.exec(select(ProductSource)).all() == []
    assert session.exec(select(Product)).all() != []


def test_manufacturer_and_category_are_exposed_in_list_and_detail(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    manufacturer = _manufacturer(session)
    category = _category(session)
    product = repository.create_product(
        title="La Sportiva Solution",
        manufacturer_id=manufacturer.id,
        category_id=category.id,
    )
    shop = _shop(session)
    repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
        url="https://example.test/solution",
    )

    page = repository.list_products()
    detail = repository.get_product_detail(product.id or 0)

    assert page.products[0].manufacturer == manufacturer
    assert page.products[0].category == category
    assert detail is not None
    assert detail.manufacturer == manufacturer
    assert detail.category == category


def test_create_product_rejects_unknown_manufacturer(session: Session) -> None:
    with pytest.raises(ValueError, match="Manufacturer not found"):
        ProductRepository(session).create_product(
            title="Solution",
            manufacturer_id=999,
        )


def test_create_product_rejects_unknown_category(session: Session) -> None:
    with pytest.raises(ValueError, match="Category not found"):
        ProductRepository(session).create_product(
            title="Solution",
            category_id=999,
        )


def test_update_product_classification_creates_manufacturer_and_category(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="Mammut Crag Classic Rope")
    category = Category(name="Ropes", slug="ropes")
    session.add(category)
    session.commit()
    session.refresh(category)

    updated = repository.update_product_classification(
        product.id or 0,
        manufacturer_name="  Mammut  ",
        category_id=category.id,
    )

    assert updated.manufacturer_id is not None
    assert updated.category_id == category.id
    manufacturer = session.get(Manufacturer, updated.manufacturer_id)
    assert manufacturer is not None
    assert (manufacturer.name, manufacturer.slug) == ("Mammut", "mammut")


def test_update_product_classification_reuses_manufacturer_case_insensitively(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    existing = Manufacturer(name="Mammut", slug="mammut")
    session.add(existing)
    session.commit()
    session.refresh(existing)
    product = repository.create_product(title="Mammut Crag")

    updated = repository.update_product_classification(
        product.id or 0,
        manufacturer_name="mammut",
        category_id=None,
    )

    assert updated.manufacturer_id == existing.id
    assert len(session.exec(select(Manufacturer)).all()) == 1


def test_update_product_classification_generates_unique_slug(session: Session) -> None:
    repository = ProductRepository(session)
    session.add(Manufacturer(name="Mammut", slug="mammut"))
    session.commit()
    product = repository.create_product(title="Mammut Crag")

    updated = repository.update_product_classification(
        product.id or 0,
        manufacturer_name="Mammut!",
        category_id=None,
    )

    manufacturer = session.get(Manufacturer, updated.manufacturer_id)
    assert manufacturer is not None
    assert (manufacturer.name, manufacturer.slug) == ("Mammut!", "mammut-2")


def test_update_product_classification_can_clear_fields(session: Session) -> None:
    repository = ProductRepository(session)
    manufacturer = Manufacturer(name="Mammut", slug="mammut")
    category = Category(name="Ropes", slug="ropes")
    session.add(manufacturer)
    session.add(category)
    session.commit()
    session.refresh(manufacturer)
    session.refresh(category)
    product = repository.create_product(
        title="Mammut Crag",
        manufacturer_id=manufacturer.id,
        category_id=category.id,
    )

    updated = repository.update_product_classification(
        product.id or 0,
        manufacturer_name="",
        category_id=None,
    )

    assert updated.manufacturer_id is None
    assert updated.category_id is None


def test_update_product_classification_rejects_unknown_category(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    product = repository.create_product(title="Mammut Crag")

    with pytest.raises(ValueError, match="Category not found"):
        repository.update_product_classification(
            product.id or 0,
            manufacturer_name="Mammut",
            category_id=999,
        )


def test_update_product_classification_rebuilds_attributes(
    session: Session,
) -> None:
    repository = ProductRepository(session)
    shop = _shop(session)
    category = Category(name="Ropes", slug="ropes")
    session.add(category)
    session.commit()
    session.refresh(category)
    product = repository.create_product(title="Beal Rope 80 m")
    link = repository.add_product_source(
        product_id=product.id or 0,
        source_id=shop.id or 0,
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
    assert session.exec(select(ProductAttribute)).all() == []

    repository.update_product_classification(
        product.id or 0,
        manufacturer_name="Beal",
        category_id=category.id,
    )

    attributes = session.exec(select(ProductAttribute)).all()
    assert [(item.kind, item.value) for item in attributes] == [("length", "80")]
