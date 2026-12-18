"""Record when the authenticated Food_Porn step adapter requested a release."""
import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_45_food_steps"
down_revision = "20261218_portal_44_managed_bots"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("fleet_direct_signals", sa.Column("menu_graph_epoch", sa.BigInteger(), nullable=True))


def downgrade():
    with op.batch_alter_table("fleet_direct_signals") as batch:
        batch.drop_column("menu_graph_epoch")
