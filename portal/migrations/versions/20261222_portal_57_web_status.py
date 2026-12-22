"""Separate last observations for managed first-party web products."""

import sqlalchemy as sa
from alembic import op

revision = "20261222_portal_57_web_status"
down_revision = "20261222_portal_56_genos"
branch_labels = None
depends_on = None

TABLE = "portal_managed_web_observations"


def upgrade():
    table = op.create_table(
        TABLE, sa.Column("product_key", sa.String(24), primary_key=True),
        sa.Column("checked_at", sa.DateTime(), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=True),
    )
    op.bulk_insert(table, [{"product_key": "gen-os"}, {"product_key": "numerology"}])


def downgrade():
    op.drop_table(TABLE)
