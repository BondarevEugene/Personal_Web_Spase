"""Store bot-scoped drafts and published versions independently of sandbox workflows."""
import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_44_managed_bots"
down_revision = "20261218_portal_43_sheets"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_managed_bot_graphs",
        sa.Column("key", sa.String(80), primary_key=True),
        sa.Column("draft_json", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("latest", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
    )
    op.create_table(
        "portal_managed_bot_graph_releases",
        sa.Column("key", sa.String(80), sa.ForeignKey("portal_managed_bot_graphs.key"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("canvas_json", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
    )


def downgrade():
    op.drop_table("portal_managed_bot_graph_releases")
    op.drop_table("portal_managed_bot_graphs")
