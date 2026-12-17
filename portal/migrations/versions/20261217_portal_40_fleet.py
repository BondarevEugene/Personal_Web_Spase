"""Store the latest directly connected bot heartbeat."""
import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_40_fleet"
down_revision = "20261217_portal_39_signal"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "fleet_direct_signals",
        sa.Column("bot_key", sa.String(64), primary_key=True),
        sa.Column("telegram_bot_id", sa.BigInteger(), nullable=False),
        sa.Column("observed_epoch", sa.BigInteger(), nullable=False),
    )


def downgrade():
    op.drop_table("fleet_direct_signals")
