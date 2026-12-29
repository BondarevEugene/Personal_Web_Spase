"""Device-bound control sessions with independently revocable public keys."""
import sqlalchemy as sa
from alembic import op

revision = "20261229_portal_67_devices"
down_revision = "20261229_portal_66_treasury"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("portal_mobile_control_challenges", sa.Column("device_key", sa.String(180)))
    op.add_column("portal_mobile_control_challenges", sa.Column("device_label", sa.String(80)))
    op.add_column("portal_mobile_control_sessions", sa.Column("device_id", sa.String(64)))
    op.create_index("ix_portal_mobile_control_sessions_device_id", "portal_mobile_control_sessions", ["device_id"])
    op.create_table(
        "portal_mobile_control_devices",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.String(36), nullable=False),
        sa.Column("public_key", sa.String(180), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("browser_session_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=False),
        sa.Column("renewal_nonce", sa.String(32)),
        sa.Column("renewal_expires_at", sa.DateTime()),
    )
    op.create_index("ix_portal_mobile_control_devices_owner_id", "portal_mobile_control_devices", ["owner_id"])


def downgrade():
    op.drop_table("portal_mobile_control_devices")
    op.drop_index("ix_portal_mobile_control_sessions_device_id", table_name="portal_mobile_control_sessions")
    # Device-bound sessions must not become legacy sessions on downgrade.
    op.execute("DELETE FROM portal_mobile_control_sessions WHERE device_id IS NOT NULL")
    op.execute("DELETE FROM portal_mobile_control_challenges WHERE device_key IS NOT NULL")
    op.drop_column("portal_mobile_control_sessions", "device_id")
    op.drop_column("portal_mobile_control_challenges", "device_label")
    op.drop_column("portal_mobile_control_challenges", "device_key")
