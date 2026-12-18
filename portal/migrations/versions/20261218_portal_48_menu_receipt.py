"""Persist the Food_Porn runtime's verified route receipt."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_48_menu_receipt"
down_revision = "20261218_portal_47_meal_routes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fleet_direct_signals", sa.Column("menu_receipt_epoch", sa.BigInteger(), nullable=True))
    op.add_column("fleet_direct_signals", sa.Column("menu_receipt_version", sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table("fleet_direct_signals") as batch:
        batch.drop_column("menu_receipt_version")
        batch.drop_column("menu_receipt_epoch")
