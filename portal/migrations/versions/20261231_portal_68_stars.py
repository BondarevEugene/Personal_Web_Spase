"""Per-bot, non-secret Stars conversion scenarios."""
import sqlalchemy as sa
from alembic import op

revision = "20261231_portal_68_stars"
down_revision = "20261229_portal_67_devices"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_stars_scenarios",
        sa.Column("bot_key", sa.String(64), primary_key=True),
        sa.Column("reward_usd", sa.Numeric(15, 6), nullable=False),
        sa.Column("usd_uah", sa.Numeric(15, 6)),
        sa.Column("fee_pct", sa.Numeric(15, 6)),
        sa.Column("fixed_uah", sa.Numeric(15, 6)),
        sa.Column("target_stars", sa.Numeric(15, 6)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(36), nullable=False),
    )


def downgrade():
    op.drop_table("portal_stars_scenarios")
