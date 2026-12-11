from decimal import Decimal
from typing import Any

from sqlmodel import Session, select

from app.models.product import Product
from app.models.product_attribute import ProductAttribute
from app.models.product_source import ProductSource
from app.models.source import Source
from app.services.product_variants import backfill_product_variants


def _seed_link(
    session: Session,
    *,
    adapter: str,
    raw_data: dict[str, Any],
    price: Decimal,
) -> ProductSource:
    source = Source(
        slug=f"shop-{adapter}",
        kind="products",
        adapter=adapter,
        enabled=True,
    )
    session.add(source)
    session.commit()
    session.refresh(source)

    product = Product(title="Test product")
    session.add(product)
    session.commit()
    session.refresh(product)

    link = ProductSource(
        product_id=product.id or 0,
        source_id=source.id or 0,
        url=f"https://example.test/{adapter}",
        price=price,
        currency="EUR",
        availability="in_stock",
        sizes=[],
        variants=[],
        raw_data=raw_data,
    )
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def test_backfill_builds_price_range_and_variants_from_raw_data(
    session: Session,
) -> None:
    link = _seed_link(
        session,
        adapter="tradeinn_html",
        price=Decimal("99.00"),
        raw_data={
            "currency": "EUR",
            "variants": [
                {
                    "size": "EU 43",
                    "price": 103.0,
                    "currency": "EUR",
                    "availability": "in_stock",
                },
                {
                    "size": "EU 37",
                    "price": 114.99,
                    "currency": "EUR",
                    "availability": "in_stock",
                },
                {
                    "size": "EU 38",
                    "price": 99.0,
                    "currency": "EUR",
                    "availability": "out_of_stock",
                },
            ],
        },
    )

    report = backfill_product_variants(session, dry_run=False)
    session.refresh(link)

    assert report.scanned == 1
    assert report.updated == 1
    assert report.skipped == 0
    assert link.price == Decimal("103.00")
    assert link.price_max == Decimal("114.99")
    assert [variant["size"] for variant in link.variants] == ["43", "37", "38"]
    assert link.variants[2]["availability"] == "out_of_stock"


def test_backfill_dry_run_does_not_write(session: Session) -> None:
    link = _seed_link(
        session,
        adapter="tradeinn_html",
        price=Decimal("99.00"),
        raw_data={
            "currency": "EUR",
            "variants": [
                {
                    "size": "EU 43",
                    "price": 103.0,
                    "currency": "EUR",
                    "availability": "in_stock",
                }
            ],
        },
    )

    report = backfill_product_variants(session, dry_run=True)
    session.refresh(link)

    assert report.dry_run is True
    assert report.updated == 1
    assert link.price == Decimal("99.00")
    assert link.variants == []


def test_backfill_maps_shopify_variants_and_availability(session: Session) -> None:
    link = _seed_link(
        session,
        adapter="aminoporssi_shopify",
        price=Decimal("149.90"),
        raw_data={
            "currency": "EUR",
            "options": [{"name": "Koko", "values": ["39.5", "40"]}],
            "variants": [
                {"options": ["39.5"], "price": 149.9, "available": True},
                {"options": ["40"], "price": 159.9, "available": False},
            ],
        },
    )

    backfill_product_variants(session, dry_run=False)
    session.refresh(link)

    assert link.price == Decimal("149.90")
    assert link.price_max == Decimal("149.90")
    assert [variant["size"] for variant in link.variants] == ["39.5", "40"]
    assert link.variants[1]["availability"] == "out_of_stock"


def test_backfill_converts_bergfreunde_uk_sizes(session: Session) -> None:
    link = _seed_link(
        session,
        adapter="bergfreunde_html",
        price=Decimal("104.97"),
        raw_data={
            "currency": "EUR",
            "variants": [
                {
                    "size": "3",
                    "price": 104.97,
                    "availability": "in_stock",
                }
            ],
        },
    )

    backfill_product_variants(session, dry_run=False)
    session.refresh(link)

    assert [variant["size"] for variant in link.variants] == ["35.5"]


def test_backfill_skips_unknown_adapters(session: Session) -> None:
    link = _seed_link(
        session,
        adapter="unknown_html",
        price=Decimal("99.00"),
        raw_data={"variants": [{"size": "40", "price": 99.0}]},
    )

    report = backfill_product_variants(session, dry_run=False)
    session.refresh(link)

    assert report.updated == 0
    assert report.skipped == 1
    assert link.price == Decimal("99.00")
    assert link.variants == []


def test_backfill_maps_varuste_variants(session: Session) -> None:
    link = _seed_link(
        session,
        adapter="varuste_html",
        price=Decimal("107.28"),
        raw_data={
            "currency": "EUR",
            "variants": [
                {
                    "size": "60 m",
                    "property_value_id": "171439",
                    "color": "Ice Mint-White",
                    "price": 107.28,
                    "availability": "in_stock",
                }
            ],
        },
    )

    backfill_product_variants(session, dry_run=False)
    session.refresh(link)
    attributes = session.exec(select(ProductAttribute)).all()

    assert link.variants == [
        {
            "size": "60 m",
            "color": "Ice Mint-White",
            "price": "107.28",
            "currency": "EUR",
            "availability": "in_stock",
            "kind": "length",
            "value": "60",
            "unit": "m",
            "label": "60 m",
        }
    ]
    assert [(item.kind, item.value) for item in attributes] == [("length", "60")]


def test_backfill_keeps_colour_specific_length_availability(
    session: Session,
) -> None:
    link = _seed_link(
        session,
        adapter="bergfreunde_html",
        price=Decimal("113.36"),
        raw_data={
            "currency": "EUR",
            "variants": [
                {
                    "size": "50 m",
                    "color": "Red",
                    "price": 113.36,
                    "availability": "out_of_stock",
                },
                {
                    "size": "50 m",
                    "color": "Blue",
                    "price": 113.36,
                    "availability": "in_stock",
                },
            ],
        },
    )

    backfill_product_variants(session, dry_run=False)
    session.refresh(link)
    attributes = session.exec(select(ProductAttribute)).all()

    assert [(item["color"], item["availability"]) for item in link.variants] == [
        ("Red", "out_of_stock"),
        ("Blue", "in_stock"),
    ]
    assert link.variants[0]["kind"] == "length"
    assert link.variants[0]["value"] == "50"
    assert [(item.kind, item.value) for item in attributes] == [("length", "50")]
