from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlmodel import Session, col, select

from app.models.product_source import ProductSource
from app.models.source import Source
from app.scrapers.base import (
    ProductAvailability,
    ScrapedVariant,
    summarize_variants,
    variant_records,
)
from app.services.sizes import SizeSystem, normalize_size
from app.services.variant_index import sync_offer

BARE_NUMBER_RE = re.compile(r"^\d+(?:[.,]\d+)?$")


@dataclass(slots=True)
class VariantBackfillReport:
    scanned: int = 0
    updated: int = 0
    skipped: int = 0
    variants_indexed: int = 0
    attributes_indexed: int = 0
    dry_run: bool = False


def backfill_product_variants(
    session: Session,
    *,
    dry_run: bool = True,
) -> VariantBackfillReport:
    """Rebuild normalized variants and price ranges from stored raw data.

    This lets existing offers gain per-size prices without re-scraping. Offers
    whose raw data cannot be interpreted are left untouched.
    """
    statement = (
        select(ProductSource, Source)
        .join(Source, col(ProductSource.source_id) == col(Source.id))
        .order_by(col(Source.slug), col(ProductSource.id))
    )
    report = VariantBackfillReport(dry_run=dry_run)

    try:
        for link, source in session.exec(statement).all():
            report.scanned += 1
            variants = _variants_from_raw(source.adapter, link.raw_data or {})
            if variants:
                price, price_max = summarize_variants(
                    variants,
                    fallback_price=link.price,
                )
                link.variants = variant_records(variants)
                link.price = price
                link.price_max = price_max
                session.add(link)
                report.updated += 1
            else:
                report.skipped += 1

            indexed_variants, indexed_attributes = sync_offer(session, link)
            report.variants_indexed += indexed_variants
            report.attributes_indexed += indexed_attributes

        if dry_run:
            session.rollback()
        else:
            session.commit()
    except Exception:
        session.rollback()
        raise

    return report


def _variants_from_raw(
    adapter: str,
    raw_data: dict[str, Any],
) -> list[ScrapedVariant]:
    raw_variants = raw_data.get("variants")
    if not isinstance(raw_variants, list):
        return []

    if adapter in {"tradeinn_html", "epictv_html", "varuste_html"}:
        return _simple_variants(raw_variants, raw_data, system="EU")
    if adapter == "hardloop_html":
        return _simple_variants(
            raw_variants,
            raw_data,
            system="EU",
            list_price_key="old_price",
        )
    if adapter == "bergfreunde_html":
        return _simple_variants(
            raw_variants,
            raw_data,
            system=_infer_size_system(raw_variants),
            list_price_key="list_price",
        )
    if adapter == "aminoporssi_shopify":
        return _shopify_variants(raw_variants, raw_data)
    return []


def _simple_variants(
    raw_variants: list[Any],
    raw_data: dict[str, Any],
    *,
    system: SizeSystem,
    list_price_key: str = "list_price",
) -> list[ScrapedVariant]:
    default_currency = _as_str(raw_data.get("currency")) or "EUR"
    result: list[ScrapedVariant] = []
    for entry in raw_variants:
        if not isinstance(entry, dict):
            continue
        size = _as_str(entry.get("size"))
        if size is None:
            continue
        result.append(
            ScrapedVariant(
                size=normalize_size(size, system=system) or size,
                color=_as_str(entry.get("color")),
                price=_to_decimal(entry.get("price")),
                currency=_as_str(entry.get("currency")) or default_currency,
                availability=_availability(entry.get("availability")),
                list_price=_to_decimal(entry.get(list_price_key)),
            )
        )
    return result


def _shopify_variants(
    raw_variants: list[Any],
    raw_data: dict[str, Any],
) -> list[ScrapedVariant]:
    options = raw_data.get("options")
    if not isinstance(options, list):
        return []

    size_index: int | None = None
    color_index: int | None = None
    for index, option in enumerate(options):
        if not isinstance(option, dict):
            continue
        name = _as_str(option.get("name"))
        if name is None:
            continue
        if size_index is None and _is_size_option(name):
            size_index = index
        if color_index is None and _is_color_option(name):
            color_index = index
    if size_index is None:
        return []

    default_currency = _as_str(raw_data.get("currency")) or "EUR"
    result: list[ScrapedVariant] = []
    for variant in raw_variants:
        if not isinstance(variant, dict):
            continue
        values = variant.get("options")
        size = None
        color = None
        if isinstance(values, list) and size_index < len(values):
            size = _as_str(values[size_index])
        if (
            color_index is not None
            and isinstance(values, list)
            and color_index < len(values)
        ):
            color = _as_str(values[color_index])
        if size is None:
            size = _as_str(variant.get("title"))
        if size is None:
            continue

        available = variant.get("available")
        if available is True:
            availability: ProductAvailability | None = "in_stock"
        elif available is False:
            availability = "out_of_stock"
        else:
            availability = None

        result.append(
            ScrapedVariant(
                size=normalize_size(size, system="EU") or size,
                color=color,
                price=_to_decimal(variant.get("price")),
                currency=default_currency,
                availability=availability,
                list_price=_to_decimal(variant.get("compare_at_price")),
            )
        )
    return result


def _infer_size_system(raw_variants: list[Any]) -> SizeSystem:
    numbers: list[float] = []
    for entry in raw_variants:
        if not isinstance(entry, dict):
            continue
        size = _as_str(entry.get("size"))
        if size is None:
            continue
        text = size.strip()
        if not BARE_NUMBER_RE.fullmatch(text):
            continue
        try:
            numbers.append(float(text.replace(",", ".")))
        except ValueError:
            continue
    if numbers and max(numbers) <= 20:
        return "UK"
    return "EU"


def _is_size_option(name: str) -> bool:
    normalized = name.casefold()
    return any(token in normalized for token in ("koko", "size", "pituus", "length"))


def _is_color_option(name: str) -> bool:
    normalized = name.casefold()
    return any(token in normalized for token in ("väri", "vari", "color", "colour"))


def _availability(value: Any) -> ProductAvailability | None:
    if value == "in_stock":
        return "in_stock"
    if value == "out_of_stock":
        return "out_of_stock"
    if value == "unknown":
        return "unknown"
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    return result if result.is_finite() else None


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
