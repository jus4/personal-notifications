from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, field_validator

from app.models.source import Source
from app.services.sizes import normalize_sizes, validate_sizes

ProductAvailability = Literal["in_stock", "out_of_stock", "unknown"]


class ScrapedVariant(BaseModel):
    """A normalized, size-specific offer parsed from a shop product page."""

    size: str
    color: str | None = None
    price: Decimal | None = None
    currency: str | None = None
    availability: ProductAvailability | None = None
    list_price: Decimal | None = None


def summarize_variants(
    variants: list[ScrapedVariant],
    *,
    fallback_price: Decimal | None = None,
) -> tuple[Decimal | None, Decimal | None]:
    """Return ``(price_min, price_max)`` for the variants.

    Only in-stock variants are considered. When every variant is out of stock
    the last known prices are still returned so the offer can show them; the
    offer-level availability marks it as unavailable. ``fallback_price`` is
    used when the variants carry no prices at all, in which case the minimum
    and maximum are the same single price.
    """
    in_stock = [
        variant.price
        for variant in variants
        if variant.price is not None and variant.availability != "out_of_stock"
    ]
    prices = in_stock or [
        variant.price for variant in variants if variant.price is not None
    ]
    if prices:
        return min(prices), max(prices)
    return fallback_price, fallback_price


def variant_records(variants: list[ScrapedVariant]) -> list[dict[str, Any]]:
    """Serialize variants for JSON storage."""
    return [variant.model_dump(mode="json", exclude_none=True) for variant in variants]


class ScrapedJob(BaseModel):
    external_id: str
    title: str
    date_posted: datetime | None = None
    raw_data: dict[str, Any] | None = None


class ScrapedProduct(BaseModel):
    external_id: str
    title: str
    url: str | None = None
    price: Decimal | None = None
    price_max: Decimal | None = None
    currency: str | None = None
    availability: ProductAvailability | None = None
    image_url: str | None = None
    sizes: list[str] = Field(default_factory=list)
    variants: list[ScrapedVariant] = Field(default_factory=list)
    raw_data: dict[str, Any] | None = None

    @field_validator("sizes", mode="before")
    @classmethod
    def _normalize_sizes(cls, value: object) -> object:
        if value is None:
            return []
        if not isinstance(value, list | tuple):
            return value
        return normalize_sizes(value)

    @field_validator("sizes")
    @classmethod
    def _validate_sizes(cls, value: list[str]) -> list[str]:
        return validate_sizes(value)


class JobSourceAdapter(Protocol):
    key: str

    async def fetch(self, source: Source) -> list[ScrapedJob]: ...


class ProductSourceAdapter(Protocol):
    key: str

    async def fetch(self, source: Source, url: str) -> list[ScrapedProduct]: ...
