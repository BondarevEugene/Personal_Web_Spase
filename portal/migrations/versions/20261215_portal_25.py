"""Optional next steps for the Growth CRM queue."""

import sqlalchemy as sa
from alembic import op

revision = "20261215_portal_25"
down_revision = "20261214_portal_24"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("portal_growth_leads", sa.Column("next_step", sa.String(240), nullable=True))
    op.add_column("portal_growth_leads", sa.Column("next_step_due", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("portal_growth_leads", "next_step_due")
    op.drop_column("portal_growth_leads", "next_step")
