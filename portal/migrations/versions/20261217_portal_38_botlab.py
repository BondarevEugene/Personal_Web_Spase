"""Record sanitized Bot Lab service observations."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_38_botlab"
down_revision = "20261217_portal_37_register"
branch_labels = None
depends_on = None

TABLE = "portal_cloud_railway_checks"
INDEX = "ix_railway_checks_binding_time"


def upgrade():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "binding_id", sa.String(36),
            sa.ForeignKey("portal_cloud_railway_bindings.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.Column("code", sa.String(32), nullable=False),
    )
    op.create_index(INDEX, TABLE, ["binding_id", "checked_at", "id"])


def downgrade():
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_table(TABLE)
