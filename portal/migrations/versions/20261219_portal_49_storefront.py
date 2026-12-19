"""Persist proof of accepted storefront releases separately from menu intake."""

import sqlalchemy as sa
from alembic import op

revision = "20261219_portal_49_storefront"
down_revision = "20261218_portal_48_menu_receipt"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fleet_direct_signals", sa.Column("storefront_graph_epoch", sa.BigInteger(), nullable=True))
    op.add_column("fleet_direct_signals", sa.Column("storefront_receipt_epoch", sa.BigInteger(), nullable=True))
    op.add_column("fleet_direct_signals", sa.Column("storefront_receipt_version", sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table("fleet_direct_signals") as batch:
        batch.drop_column("storefront_receipt_version")
        batch.drop_column("storefront_receipt_epoch")
        batch.drop_column("storefront_graph_epoch")
