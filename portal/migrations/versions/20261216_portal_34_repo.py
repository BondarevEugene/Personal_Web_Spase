"""Bind project repositories and store one aggregate snapshot per project."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_34_repo"
down_revision = "20261216_portal_33_graph"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_project_github_bindings",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("owner", sa.String(39), nullable=False),
        sa.Column("repo", sa.String(100), nullable=False),
        sa.Column("share_summary", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("attempted_at", sa.DateTime()),
        sa.Column("provider_repo_id", sa.BigInteger()),
        sa.Column("as_of", sa.DateTime()),
        sa.Column("window_start", sa.Date()),
        sa.Column("window_end", sa.Date()),
        sa.Column("commits", sa.Integer()),
        sa.Column("prs_opened", sa.Integer()),
        sa.Column("issues_opened", sa.Integer()),
        sa.Column("prs_merged", sa.Integer()),
        sa.Column("issues_closed", sa.Integer()),
    )


def downgrade():
    op.drop_table("portal_project_github_bindings")
