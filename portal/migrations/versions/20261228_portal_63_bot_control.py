"""Versioned bot presentation contract and delivery receipts."""
import sqlalchemy as sa
from alembic import op

revision = "20261228_portal_63_bot_control"
down_revision = "20261227_portal_62_footer"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_bot_control",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("latest", sa.Integer(), nullable=False),
        sa.Column("draft_json", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
    )
    op.create_table(
        "portal_bot_control_release",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
    )
    op.create_table(
        "portal_bot_control_delivery",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("nonce", sa.String(32), nullable=False),
        sa.Column("pulled_version", sa.Integer(), nullable=False),
        sa.Column("pulled_digest", sa.String(64), nullable=False),
        sa.Column("pulled_at", sa.Integer(), nullable=False),
        sa.Column("received_version", sa.Integer(), nullable=True),
        sa.Column("received_digest", sa.String(64), nullable=True),
        sa.Column("received_at", sa.Integer(), nullable=True),
        sa.Column("provider_status", sa.Text(), nullable=True),
    )


def downgrade():
    op.drop_table("portal_bot_control_delivery")
    op.drop_table("portal_bot_control_release")
    op.drop_table("portal_bot_control")
