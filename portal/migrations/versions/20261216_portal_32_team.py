"""Private project team directory with explicit contact disclosure."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_32_team"
down_revision = "20261216_portal_31_cost"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_project_team_members",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("role", sa.String(120), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("phone", sa.String(40), nullable=False),
        sa.Column("telegram", sa.String(33), nullable=False),
        sa.Column("share_profile", sa.Boolean(), nullable=False),
        sa.Column("share_contacts", sa.Boolean(), nullable=False),
        sa.Column("shared_by_id", sa.String(36), sa.ForeignKey("portal_customers.id")),
        sa.Column("shared_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "NOT share_contacts OR (share_profile AND shared_by_id IS NOT NULL AND shared_at IS NOT NULL)",
            name="ck_project_team_shared_contacts",
        ),
    )
    op.create_index("ix_portal_project_team_members_project_id", "portal_project_team_members", ["project_id"])


def downgrade():
    op.drop_table("portal_project_team_members")
