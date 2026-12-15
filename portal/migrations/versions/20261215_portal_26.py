"""Add private Growth CRM records, priority and final deadline."""

import sqlalchemy as sa
from alembic import op

revision = "20261215_portal_26"
down_revision = "20261215_portal_25"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("portal_growth_leads", sa.Column("priority", sa.String(12), server_default="normal", nullable=False))
    op.add_column("portal_growth_leads", sa.Column("deadline", sa.Date(), nullable=True))
    op.create_table(
        "portal_growth_lead_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("lead_id", sa.String(36), sa.ForeignKey("portal_growth_leads.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(15), nullable=False),
        sa.Column("label", sa.String(240), nullable=False),
        sa.Column("url", sa.String(2048)),
        sa.Column("payload", sa.LargeBinary()),
        sa.Column("size", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_growth_lead_records_lead_id", "portal_growth_lead_records", ["lead_id"])


def downgrade():
    op.drop_table("portal_growth_lead_records")
    op.drop_column("portal_growth_leads", "deadline")
    op.drop_column("portal_growth_leads", "priority")
