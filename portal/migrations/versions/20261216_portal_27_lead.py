"""Link one Growth lead to one explicitly created client project."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_27_lead"
down_revision = "20261215_portal_26"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_growth_lead_projects",
        sa.Column("lead_id", sa.String(36), sa.ForeignKey("portal_growth_leads.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id"),
                  nullable=False, unique=True),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("portal_growth_lead_projects")
