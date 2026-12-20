"""Audit and persist first-party NumerologicsBot PDF pricing."""
import sqlalchemy as sa
from alembic import op

revision = "20261220_portal_54_pdf_price"
down_revision = "20261219_portal_53_roles"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_numerologics_pdf_pricing",
        sa.Column("revision", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("revision >= 1", name="ck_numerologics_pricing_revision"),
        sa.CheckConstraint("amount >= 1 AND amount <= 10000", name="ck_numerologics_pricing_amount"),
    )


def downgrade():
    op.drop_table("portal_numerologics_pdf_pricing")
