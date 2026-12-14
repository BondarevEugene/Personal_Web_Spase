"""Operator-managed project groups."""
import sqlalchemy as sa
from alembic import op

revision = "20261214_portal_24"
down_revision = "20261121_portal_23"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_fleet_swarms",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
    )
    op.create_table(
        "portal_fleet_memberships",
        sa.Column("project_id", sa.String(36), sa.ForeignKey(
            "portal_builder_projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("swarm_id", sa.String(36), sa.ForeignKey(
            "portal_fleet_swarms.id", ondelete="CASCADE"), nullable=False),
    )
    op.create_index("ix_portal_fleet_memberships_swarm_id", "portal_fleet_memberships", ["swarm_id"])


def downgrade():
    op.drop_index("ix_portal_fleet_memberships_swarm_id", table_name="portal_fleet_memberships")
    op.drop_table("portal_fleet_memberships")
    op.drop_table("portal_fleet_swarms")
