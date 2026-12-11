from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.common import utcnow
from app.services.sizes import normalize_sizes

SCHEMA_VERSION = 5


class SourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    kind: str = "products"
    adapter: str
    url: str | None = None


class ManufacturerSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str


class CategorySnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str


class ProductVariantSnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    size: str | None = None
    kind: str | None = None
    value: str | None = None
    unit: str | None = None
    label: str | None = None
    color: str | None = None
    external_id: str | None = None
    price: Decimal | None = None
    currency: str | None = None
    availability: str | None = None
    list_price: Decimal | None = None


class ProductSourceSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_slug: str
    url: str
    external_id: str | None = None
    title: str | None = None
    image_url: str | None = None
    price: Decimal | None = None
    price_max: Decimal | None = None
    currency: str | None = None
    availability: str | None = None
    sizes: list[str] = Field(default_factory=list)
    variants: list[ProductVariantSnapshot] = Field(default_factory=list)
    raw_data: dict[str, Any] | None = None
    last_scraped_at: datetime | None = None
    last_error: str | None = None

    @field_validator("sizes", mode="before")
    @classmethod
    def _normalize_sizes(cls, value: object) -> object:
        if value is None:
            return []
        if not isinstance(value, list | tuple):
            return value
        return normalize_sizes(value)


class ProductSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    image_url: str | None = None
    manufacturer_slug: str | None = None
    category_slug: str | None = None
    offers: list[ProductSourceSnapshot] = Field(default_factory=list)


class ProductSnapshotFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = SCHEMA_VERSION
    exported_at: datetime = Field(default_factory=utcnow)
    sources: list[SourceSnapshot] = Field(default_factory=list)
    source: SourceSnapshot | None = Field(default=None, exclude=True)
    manufacturers: list[ManufacturerSnapshot] = Field(default_factory=list)
    categories: list[CategorySnapshot] = Field(default_factory=list)
    products: list[ProductSnapshot] = Field(default_factory=list)
