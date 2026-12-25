"""Separate closed Control release records and monotonic channel."""
import sqlalchemy as sa
from alembic import op

revision = "20261225_portal_60_ctl_release"
down_revision = "20261225_portal_59_control"
branch_labels = None
depends_on = None


def upgrade():
    channels = sa.table("portal_mobile_release_channels", sa.column("app", sa.String),
                        sa.column("revision", sa.BigInteger), sa.column("high_water", sa.Integer),
                        sa.column("active_code", sa.Integer))
    op.bulk_insert(channels, [{"app": "omni-control", "revision": 0, "high_water": 0, "active_code": None}])
    op.create_table(
        "portal_control_releases",
        sa.Column("version_code", sa.Integer, primary_key=True),
        sa.Column("version_name", sa.String(40), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("signer_sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("url", sa.String(320), nullable=False),
        sa.Column("build_at", sa.String(40), nullable=False),
        sa.Column("notes", sa.Text, nullable=False),
        sa.Column("source_commit", sa.String(40), nullable=False),
        sa.Column("release_commit", sa.String(40), nullable=False),
        sa.Column("run_id", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("staged_at", sa.DateTime, nullable=False),
        sa.Column("published_at", sa.DateTime),
        sa.Column("visibility", sa.String(16)),
        sa.Column("asset_verified_at", sa.DateTime),
    )
    op.create_table(
        "portal_control_release_audit",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("version_code", sa.Integer, nullable=False),
        sa.Column("revision", sa.BigInteger, nullable=False),
        sa.Column("result", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )


def downgrade():
    op.drop_table("portal_control_release_audit")
    op.drop_table("portal_control_releases")
    channels = sa.table("portal_mobile_release_channels", sa.column("app", sa.String))
    op.execute(channels.delete().where(channels.c.app == "omni-control"))
