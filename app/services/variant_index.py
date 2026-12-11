from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import delete
from sqlmodel import Session, col, select

from app.models.category import Category
from app.models.common import utcnow
from app.models.product import Product
from app.models.product_attribute import ProductAttribute
from app.models.product_source import ProductSource
from app.models.product_variant import ProductSourceVariant
from app.models.source import Source
from app.services.variant_values import (
    category_variant_schema,
    extract_title_lengths,
    normalize_variant_label,
)


def sync_offer(session: Session, link: ProductSource) -> tuple[int, int]:
    """Refresh the queryable index for one shop offer and its product."""
    if link.id is None:
        session.flush()
    variant_count = sync_source_variants(session, link)
    session.flush()
    attribute_count = sync_product_attributes(session, link.product_id)
    return variant_count, attribute_count


def sync_source_variants(session: Session, link: ProductSource) -> int:
    """Replace the normalized variant rows for one product source offer."""
    if link.id is None:
        session.flush()

    category_slug = _product_category_slug(session, link.product_id)
    normalized: list[dict[str, Any]] = []
    for record in link.variants or []:
        if not isinstance(record, dict):
            continue
        enriched = normalize_variant_record(record, category_slug=category_slug)
        if enriched is not None:
            normalized.append(enriched)

    deduplicated: dict[tuple[str, str, str], dict[str, Any]] = {}
    for record in normalized:
        key = (
            str(record["kind"]),
            str(record["value"]),
            str(record.get("color") or ""),
        )
        existing = deduplicated.get(key)
        if existing is not None and not _prefer_variant(record, existing):
            continue
        deduplicated[key] = record
    normalized = list(deduplicated.values())

    link.variants = normalized
    session.add(link)
    session.exec(
        delete(ProductSourceVariant).where(
            col(ProductSourceVariant.product_source_id) == link.id
        )
    )

    now = utcnow()
    for record in normalized:
        session.add(
            ProductSourceVariant(
                product_source_id=link.id or 0,
                kind=str(record["kind"]),
                value=str(record["value"]),
                unit=str(record.get("unit") or ""),
                label=str(record.get("label") or record.get("value") or ""),
                color=str(record.get("color") or ""),
                price=_to_decimal(record.get("price")),
                currency=_optional_str(record.get("currency")),
                availability=_optional_str(record.get("availability")),
                list_price=_to_decimal(record.get("list_price")),
                external_id=_external_id(record),
                updated_at=now,
            )
        )
    return len(normalized)


def sync_product_attributes(session: Session, product_id: int) -> int:
    """Rebuild product-level filter attributes from in-stock offers."""
    product = session.get(Product, product_id)
    if product is None:
        return 0

    category_slug = _product_category_slug(session, product_id)
    schema = category_variant_schema(category_slug)
    attribute_kinds = set(schema.attribute_kinds if schema is not None else ())
    # Length is the first supported filterable attribute. Indexing it for every
    # category is safe because shoe variants never carry a length label.
    attribute_kinds.add("length")

    session.exec(
        delete(ProductAttribute).where(col(ProductAttribute.product_id) == product_id)
    )

    offers = session.exec(
        select(ProductSource, Source)
        .join(Source, col(ProductSource.source_id) == col(Source.id))
        .where(col(ProductSource.product_id) == product_id)
    ).all()

    candidates: dict[tuple[str, str, str], tuple[Decimal | None, str | None]] = {}
    for link, source in offers:
        if link.availability == "out_of_stock":
            continue

        has_length_variant = False
        for variant in link.variants or []:
            if not isinstance(variant, dict):
                continue
            enriched = normalize_variant_record(variant, category_slug=category_slug)
            if enriched is None:
                continue
            kind = str(enriched["kind"])
            if kind not in attribute_kinds:
                continue
            if kind == "length":
                has_length_variant = True
            if enriched.get("availability") == "out_of_stock":
                continue
            value = enriched.get("value")
            if not isinstance(value, str) or not value:
                continue
            price = _to_decimal(enriched.get("price"))
            if price is None:
                price = _to_decimal(link.price)
            _add_candidate(
                candidates,
                (kind, value, str(enriched.get("unit") or "")),
                price,
                source.slug,
            )

        if category_slug == "ropes" and not has_length_variant and product.title:
            for value in extract_title_lengths(product.title):
                _add_candidate(
                    candidates,
                    ("length", value, "m"),
                    _to_decimal(link.price),
                    source.slug,
                )

    now = utcnow()
    for (kind, value, unit), (price, source_slug) in candidates.items():
        session.add(
            ProductAttribute(
                product_id=product_id,
                kind=kind,
                value=value,
                unit=unit,
                source_slug=source_slug,
                price_min=price,
                updated_at=now,
            )
        )
    return len(candidates)


def normalize_variant_record(
    record: dict[str, Any],
    *,
    category_slug: str | None,
) -> dict[str, Any] | None:
    """Add normalized kind/value/unit fields to one stored variant record."""
    size = record.get("size")
    if isinstance(size, str) and size.strip():
        normalized = normalize_variant_label(size, category_slug=category_slug)
        if normalized is None:
            return None
        result = dict(record)
        result["kind"] = normalized.kind
        result["value"] = normalized.value
        result["unit"] = normalized.unit or ""
        result["label"] = normalized.label
        color = record.get("color")
        if isinstance(color, str) and color.strip():
            result["color"] = color.strip()
        external_id = _external_id(record)
        if external_id is not None:
            result["external_id"] = external_id
        return result

    kind = record.get("kind")
    value = record.get("value")
    if isinstance(kind, str) and kind and isinstance(value, str) and value:
        result = dict(record)
        result["unit"] = str(record.get("unit") or "")
        result["label"] = str(record.get("label") or value)
        result["color"] = str(record.get("color") or "")
        external_id = _external_id(record)
        if external_id is not None:
            result["external_id"] = external_id
        return result
    return None


def _prefer_variant(candidate: dict[str, Any], existing: dict[str, Any]) -> bool:
    """Prefer an in-stock and priced duplicate over an unavailable one."""
    candidate_available = candidate.get("availability") != "out_of_stock"
    existing_available = existing.get("availability") != "out_of_stock"
    if candidate_available != existing_available:
        return candidate_available
    candidate_price = _to_decimal(candidate.get("price"))
    existing_price = _to_decimal(existing.get("price"))
    return candidate_price is not None and existing_price is None


def _add_candidate(
    candidates: dict[tuple[str, str, str], tuple[Decimal | None, str | None]],
    key: tuple[str, str, str],
    price: Decimal | None,
    source_slug: str,
) -> None:
    current = candidates.get(key)
    if current is None:
        candidates[key] = (price, source_slug)
        return
    current_price, current_source = current
    if price is None:
        return
    if current_price is None or price < current_price:
        candidates[key] = (price, source_slug)
        return
    if current_price == price and current_source is None:
        candidates[key] = (price, source_slug)


def _product_category_slug(session: Session, product_id: int) -> str | None:
    product = session.get(Product, product_id)
    if product is None or product.category_id is None:
        return None
    category = session.get(Category, product.category_id)
    return category.slug if category is not None else None


def _external_id(record: dict[str, Any]) -> str | None:
    for key in ("external_id", "variant_id", "sku", "gtin13", "gtin", "ean"):
        value = record.get(key)
        if value is None or isinstance(value, bool):
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None
