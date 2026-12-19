"""Create cloud resource inventory, bot links and operator audit trail."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "20261219_portal_51_cloud"
down_revision = "20261219_portal_50_flexible"
branch_labels = None
depends_on = None
RESOURCE = "portal_ops_cloud_resources"
LINK = "portal_ops_cloud_bot_links"
AUDIT = "portal_ops_cloud_audit"
FOOD_RESOURCE = "5873848c-3d0e-4265-ad15-70fd90761c46"


def upgrade():
    resources = op.create_table(
        RESOURCE,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("provider", sa.String(15), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("target_json", sa.Text(), nullable=False),
        sa.Column("target_digest", sa.String(64), nullable=False),
        sa.Column("purpose", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("snapshot_json", sa.Text()),
        sa.Column("checked_at", sa.DateTime()),
        sa.Column("planned_level", sa.String(10)),
        sa.Column("sent_level", sa.String(10)),
        sa.Column("write_state", sa.String(16)),
        sa.UniqueConstraint("target_digest", name="uq_ops_cloud_target"),
    )
    links = op.create_table(
        LINK,
        sa.Column("resource_id", sa.String(36), sa.ForeignKey(f"{RESOURCE}.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("bot_key", sa.String(40), primary_key=True),
    )
    op.create_table(
        AUDIT,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("resource_id", sa.String(36), sa.ForeignKey(f"{RESOURCE}.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_ops_cloud_audit_resource_id", AUDIT, ["resource_id"])
    target = {
        "project_id": "2bfc3b91-9f9d-411b-ae91-97ad062b77bc",
        "environment_id": "28f96361-d5ce-41c2-8e7b-0e7151d3a160",
        "service_id": "98e015e2-408f-4dd8-af5c-1e082fb4cb7a",
    }
    canonical = json.dumps(["railway", target], sort_keys=True, separators=(",", ":")).encode()
    op.bulk_insert(resources, [{
        "id": FOOD_RESOURCE, "provider": "railway", "label": "Food_Porn · production",
        "target_json": json.dumps(target), "target_digest": hashlib.sha256(canonical).hexdigest(),
        "purpose": "worker", "mode": "monitor", "enabled": True, "revision": 1,
    }])
    op.bulk_insert(links, [{"resource_id": FOOD_RESOURCE, "bot_key": "food_porn"}])


def downgrade():
    op.drop_index("ix_portal_ops_cloud_audit_resource_id", table_name=AUDIT)
    op.drop_table(AUDIT)
    op.drop_table(LINK)
    op.drop_table(RESOURCE)
