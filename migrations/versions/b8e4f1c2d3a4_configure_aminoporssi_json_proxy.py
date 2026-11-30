"""configure aminoporssi json curl_cffi proxy

Revision ID: b8e4f1c2d3a4
Revises: 9d2f4a7c1b3e
Create Date: 2026-11-30 18:00:00.000000

"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8e4f1c2d3a4"
down_revision: str | None = "9d2f4a7c1b3e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AMINOPORSSI_CONFIG = {
    "http": {
        "client": "curl_cffi",
        "impersonate": "chrome",
        "proxy_env": "SCRAPER_HTML_PROXY_URL",
        "timeout_seconds": 30,
    }
}


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE sources "
            "SET config = COALESCE(config, '{}'::jsonb) || CAST(:config AS jsonb), "
            "updated_at = now() "
            "WHERE slug = 'aminoporssi'"
        ),
        {"config": json.dumps(AMINOPORSSI_CONFIG)},
    )


def downgrade() -> None:
    # Config is source data; keep it in place if the migration is rolled back.
    pass
