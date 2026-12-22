"""Register two separate web-product services with existing cloud inventory."""

import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision = "20261222_portal_56_genos"
down_revision = "20261220_portal_55_bot_monitor"
branch_labels = None
depends_on = None

RESOURCE = "portal_ops_cloud_resources"
GENOS_RESOURCE = "8f7eba06-caf8-4bb2-994a-c80bd077ba5c"
NUMEROLOGY_RESOURCE = "3159c975-628a-4b38-bfd9-3fdfb89a8332"


def upgrade():
    target = {
        "project_id": "6fcc8700-232c-4077-8ef9-d53393356d03",
        "environment_id": "e52f898a-7c63-4885-b73f-fa9349c6d105",
        "service_id": "f373562c-8c44-4951-bc14-083a06c88cee",
    }
    table = sa.table(
        RESOURCE, sa.column("id", sa.String), sa.column("provider", sa.String),
        sa.column("label", sa.String), sa.column("target_json", sa.Text),
        sa.column("target_digest", sa.String), sa.column("purpose", sa.String),
        sa.column("mode", sa.String), sa.column("enabled", sa.Boolean), sa.column("revision", sa.Integer),
    )
    products = (
        (GENOS_RESOURCE, "GEN-OS · production", target),
        (NUMEROLOGY_RESOURCE, "NumerologyPortal · production",
         {**target, "service_id": "91a9b95a-8f7c-4996-9fad-bdad15666d7e"}),
    )
    # Reuse a manually registered identical target, without overwriting settings.
    for identifier, name, product_target in products:
        canonical = json.dumps(["railway", product_target], sort_keys=True, separators=(",", ":")).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        if op.get_bind().execute(sa.select(table.c.id).where(table.c.target_digest == digest)).scalar() is None:
            op.bulk_insert(table, [{
                "id": identifier, "provider": "railway", "label": name,
                "target_json": json.dumps(product_target), "target_digest": digest,
                "purpose": "app", "mode": "monitor", "enabled": True, "revision": 1,
            }])


def downgrade():
    # A data seed may have received operator changes and audit history. Retain it.
    pass
