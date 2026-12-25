"""Isolated short-lived mobile control browser challenges and bearer sessions."""
import sqlalchemy as sa
from alembic import op

revision = "20261225_portal_59_control"
down_revision = "20261225_portal_58_mobile"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_mobile_control_challenges",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("proof_hash", sa.String(64), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.String(36)),
        sa.Column("browser_session_hash", sa.String(64)),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "portal_mobile_control_sessions",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.String(36), nullable=False),
        sa.Column("browser_session_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_mobile_control_sessions_owner_id", "portal_mobile_control_sessions", ["owner_id"])


def downgrade():
    op.drop_table("portal_mobile_control_sessions")
    op.drop_table("portal_mobile_control_challenges")
