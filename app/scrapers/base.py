from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, field_validator

from app.models.source import Source
from app.services.sizes import normalize_sizes, validate_sizes

ProductAvailability = Literal["in_stock", "out_of_stock", "unknown"]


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
    currency: str | None = None
    availability: ProductAvailability | None = None
    image_url: str | None = None
    sizes: list[str] = Field(default_factory=list)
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
