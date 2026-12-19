"""Persist revocable client-cloud grants and their action journal."""

import sqlalchemy as sa
from alembic import op

revision = "20261219_portal_52_grants"
down_revision = "20261219_portal_51_cloud"
branch_labels = None
depends_on = None
GRANTS = "portal_client_cloud_grants"
EVENTS = "portal_client_cloud_events"


def upgrade():
    op.create_table(
        GRANTS,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("binding_id", sa.String(36),
                  sa.ForeignKey("portal_cloud_railway_bindings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("active_binding", sa.String(36), unique=True),
        sa.Column("connection_id", sa.String(36), nullable=False),
        sa.Column("connection_subject", sa.String(200), nullable=False),
        sa.Column("target_digest", sa.String(64), nullable=False),
        sa.Column("granted_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime()),
        sa.Column("proposals_allowed", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("snapshot_json", sa.Text()),
        sa.Column("last_check_at", sa.DateTime()),
        sa.Column("check_ok", sa.Boolean()),
        sa.Column("last_success_at", sa.DateTime()),
        sa.Column("proposed_level", sa.String(10)),
        sa.Column("change_state", sa.String(15)),
        sa.Column("sent_at", sa.DateTime()),
    )
    op.create_index("ix_portal_client_cloud_grants_binding_id", GRANTS, ["binding_id"])
    op.create_table(
        EVENTS,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("grant_id", sa.String(36), sa.ForeignKey(f"{GRANTS}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_client_cloud_events_grant_id", EVENTS, ["grant_id"])


def downgrade():
    op.drop_index("ix_portal_client_cloud_events_grant_id", table_name=EVENTS)
    op.drop_table(EVENTS)
    op.drop_index("ix_portal_client_cloud_grants_binding_id", table_name=GRANTS)
    op.drop_table(GRANTS)
