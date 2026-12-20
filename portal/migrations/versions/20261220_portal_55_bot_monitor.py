"""Store first-party NumerologicsBot heartbeat and retired-instance markers."""
import sqlalchemy as sa
from alembic import op

revision = "20261220_portal_55_bot_monitor"
down_revision = "20261220_portal_54_pdf_price"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_numerologics_monitor_instances",
        sa.Column("instance_id", sa.String(32), primary_key=True),
        sa.Column("active_slot", sa.Integer(), unique=True),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("polling_ok", sa.Boolean(), nullable=False),
        sa.Column("pdf_delivered", sa.Integer(), nullable=False),
        sa.Column("pdf_failed", sa.Integer(), nullable=False),
        sa.Column("received_epoch", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("active_slot IS NULL OR active_slot = 1", name="ck_num_monitor_slot"),
    )


def downgrade():
    op.drop_table("portal_numerologics_monitor_instances")
