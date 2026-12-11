from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Column, DateTime, Index, Numeric, Text, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.common import utcnow


class ProductSourceVariant(SQLModel, table=True):
    __tablename__: ClassVar[Any] = "product_source_variants"
    __table_args__ = (
        UniqueConstraint(
            "product_source_id",
            "kind",
            "value",
            "color",
            name="uq_product_source_variants_offer_kind_value_color",
        ),
        Index(
            "ix_product_source_variants_kind_value_availability",
            "kind",
            "value",
            "availability",
        ),
        Index(
            "ix_product_source_variants_product_source_id",
            "product_source_id",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    product_source_id: int = Field(
        foreign_key="product_sources.id",
        ondelete="CASCADE",
    )
    kind: str = Field(max_length=32)
    value: str = Field(max_length=128)
    unit: str = Field(default="", max_length=16)
    label: str = Field(default="", max_length=255)
    color: str = Field(default="", max_length=128)
    price: Decimal | None = Field(
        default=None,
        sa_column=Column(Numeric(10, 2), nullable=True),
    )
    currency: str | None = Field(default=None, max_length=8)
    availability: str | None = Field(default=None, max_length=32)
    list_price: Decimal | None = Field(
        default=None,
        sa_column=Column(Numeric(10, 2), nullable=True),
    )
    external_id: str | None = Field(default=None, sa_column=Column(Text))
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
