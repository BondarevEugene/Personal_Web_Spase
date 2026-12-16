"""Project-specific calendar and optional assignee leveling."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_30_cal"
down_revision = "20261216_portal_29_plan"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_client_project_calendars",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id"), primary_key=True),
        sa.Column("closed_json", sa.Text(), nullable=False),
        sa.Column("extra_json", sa.Text(), nullable=False),
        sa.Column("level_assignees", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("portal_client_project_calendars")
