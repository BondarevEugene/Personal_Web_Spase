"""Track the Food_Porn adapter that supports the complete menu intake graph."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_46_menu_intake"
down_revision = "20261218_portal_45_food_steps"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fleet_direct_signals", sa.Column("menu_graph_v2_epoch", sa.BigInteger(), nullable=True))


def downgrade():
    with op.batch_alter_table("fleet_direct_signals") as batch:
        batch.drop_column("menu_graph_v2_epoch")
