"""Keep private Graph Studio publication history and pilot conversations."""
import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_41_pilot"
down_revision = "20261217_portal_40_fleet"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_graph_pilot_releases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_builder_projects.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("outcome_node", sa.String(40), nullable=False),
        sa.Column("operation", sa.String(10), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "sequence", name="uq_graph_pilot_release_sequence"),
    )
    op.create_table(
        "portal_graph_pilot_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("release_id", sa.String(36), sa.ForeignKey("portal_graph_pilot_releases.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("state_json", sa.Text(), nullable=False),
        sa.Column("receipt_topic", sa.String(300)),
        sa.Column("received_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_graph_pilot_runs_release", "portal_graph_pilot_runs", ["release_id"])


def downgrade():
    op.drop_index("ix_graph_pilot_runs_release", table_name="portal_graph_pilot_runs")
    op.drop_table("portal_graph_pilot_runs")
    op.drop_table("portal_graph_pilot_releases")
