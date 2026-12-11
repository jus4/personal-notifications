"""add product variant index tables

Revision ID: e7f8a9b0c1d2
Revises: d5e6f7a8b9c0
Create Date: 2026-12-10 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7f8a9b0c1d2"
down_revision: str | None = "d5e6f7a8b9c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "product_source_variants",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_source_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=False),
        sa.Column(
            "unit",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "label",
            sa.String(length=255),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column(
            "color",
            sa.String(length=128),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("availability", sa.String(length=32), nullable=True),
        sa.Column("list_price", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("external_id", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_source_id"],
            ["product_sources.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "product_source_id",
            "kind",
            "value",
            "color",
            name="uq_product_source_variants_offer_kind_value_color",
        ),
    )
    op.alter_column("product_source_variants", "unit", server_default=None)
    op.alter_column("product_source_variants", "label", server_default=None)
    op.alter_column("product_source_variants", "color", server_default=None)
    op.create_index(
        "ix_product_source_variants_kind_value_availability",
        "product_source_variants",
        ["kind", "value", "availability"],
    )
    op.create_index(
        "ix_product_source_variants_product_source_id",
        "product_source_variants",
        ["product_source_id"],
    )

    op.create_table(
        "product_attributes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=False),
        sa.Column(
            "unit",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column("source_slug", sa.String(length=255), nullable=True),
        sa.Column("price_min", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "product_id",
            "kind",
            "value",
            "unit",
            name="uq_product_attributes_product_kind_value_unit",
        ),
    )
    op.alter_column("product_attributes", "unit", server_default=None)
    op.create_index(
        "ix_product_attributes_kind_value",
        "product_attributes",
        ["kind", "value"],
    )
    op.create_index(
        "ix_product_attributes_product_id",
        "product_attributes",
        ["product_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_product_attributes_product_id",
        table_name="product_attributes",
    )
    op.drop_index(
        "ix_product_attributes_kind_value",
        table_name="product_attributes",
    )
    op.drop_table("product_attributes")
    op.drop_index(
        "ix_product_source_variants_product_source_id",
        table_name="product_source_variants",
    )
    op.drop_index(
        "ix_product_source_variants_kind_value_availability",
        table_name="product_source_variants",
    )
    op.drop_table("product_source_variants")
