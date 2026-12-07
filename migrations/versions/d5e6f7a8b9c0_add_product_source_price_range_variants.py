"""add product source price range and variants

Revision ID: d5e6f7a8b9c0
Revises: b8e4f1c2d3a4
Create Date: 2026-12-05 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d5e6f7a8b9c0"
down_revision: str | None = "b8e4f1c2d3a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "product_sources",
        sa.Column("price_max", sa.Numeric(precision=10, scale=2), nullable=True),
    )
    op.add_column(
        "product_sources",
        sa.Column(
            "variants",
            sa.JSON().with_variant(
                postgresql.JSONB(astext_type=sa.Text()), "postgresql"
            ),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.alter_column("product_sources", "variants", server_default=None)


def downgrade() -> None:
    op.drop_column("product_sources", "variants")
    op.drop_column("product_sources", "price_max")
