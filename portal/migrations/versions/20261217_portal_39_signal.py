"""Add opt-in application signals for Bot Lab Railway bindings."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_39_signal"
down_revision = "20261217_portal_38_botlab"
branch_labels = None
depends_on = None

TABLE = "portal_cloud_runtime_signals"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column(
            "binding_id", sa.String(36),
            sa.ForeignKey("portal_cloud_railway_bindings.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("token_digest", sa.String(64), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime()),
        sa.Column("reported_state", sa.String(16)),
    )


def downgrade():
    op.drop_table(TABLE)
