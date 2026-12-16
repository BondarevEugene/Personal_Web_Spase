"""Owner-scoped immutable Graph Studio versions."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_33_graph"
down_revision = "20261216_portal_32_team"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_builder_project_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_builder_projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("scenario_json", sa.Text(), nullable=False),
        sa.Column("layout_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "number", name="uq_builder_version_number"),
        sa.UniqueConstraint("project_id", "revision", name="uq_builder_version_revision"),
    )


def downgrade():
    op.drop_table("portal_builder_project_versions")
