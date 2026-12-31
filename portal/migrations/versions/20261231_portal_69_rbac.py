"""Delegated, operation- and product-scoped platform grants."""
import sqlalchemy as sa
from alembic import op

revision = "20261231_portal_69_rbac"
down_revision = "20261231_portal_68_stars"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_delegated_grants",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("role", sa.String(24), primary_key=True),
        sa.Column("product", sa.String(24), primary_key=True),
        sa.Column("operations", sa.String(64), nullable=False),
    )


def downgrade():
    op.drop_table("portal_delegated_grants")
