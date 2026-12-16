"""Saved, offline acceptance checks for Graph Studio."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_35_checks"
down_revision = "20261216_portal_34_repo"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_builder_project_checks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_builder_projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("spec_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_builder_project_checks_project_id", "portal_builder_project_checks", ["project_id"])


def downgrade():
    op.drop_table("portal_builder_project_checks")
