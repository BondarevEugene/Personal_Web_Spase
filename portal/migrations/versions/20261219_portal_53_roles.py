"""Add audited platform assignments and private registrations."""
import sqlalchemy as sa
from alembic import op

revision = "20261219_portal_53_roles"
down_revision = "20261219_portal_52_grants"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_platform_roles",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("role", sa.String(24), primary_key=True),
        sa.Column("assigned_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "portal_platform_role_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("subject", sa.String(64), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("role", sa.String(24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "portal_registration_invites",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("username", sa.String(32), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("organization", sa.String(160), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("pending_login", sa.String(32), unique=True),
        sa.Column("pending_email", sa.String(254), unique=True),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime()),
        sa.Column("revoked_at", sa.DateTime()),
    )


def downgrade():
    op.drop_table("portal_registration_invites")
    op.drop_table("portal_platform_role_events")
    op.drop_table("portal_platform_roles")
