from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Column, DateTime, Index, Numeric, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.common import utcnow


class ProductAttribute(SQLModel, table=True):
    __tablename__: ClassVar[Any] = "product_attributes"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "kind",
            "value",
            "unit",
            name="uq_product_attributes_product_kind_value_unit",
        ),
        Index("ix_product_attributes_kind_value", "kind", "value"),
        Index("ix_product_attributes_product_id", "product_id"),
    )

    id: int | None = Field(default=None, primary_key=True)
    product_id: int = Field(foreign_key="products.id", ondelete="CASCADE")
    kind: str = Field(max_length=32)
    value: str = Field(max_length=128)
    unit: str = Field(default="", max_length=16)
    source_slug: str | None = Field(default=None, max_length=255)
    price_min: Decimal | None = Field(
        default=None,
        sa_column=Column(Numeric(10, 2), nullable=True),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
