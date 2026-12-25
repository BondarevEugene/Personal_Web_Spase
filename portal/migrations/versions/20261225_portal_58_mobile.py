"""Isolated mobile release authority and append-only administrative audit."""
import sqlalchemy as sa
from alembic import op

revision = "20261225_portal_58_mobile"
down_revision = "20261222_portal_57_web_status"
branch_labels = None
depends_on = None


def upgrade():
    channel = op.create_table(
        "portal_mobile_release_channels",
        sa.Column("app", sa.String(24), primary_key=True),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("high_water", sa.Integer(), nullable=False),
        sa.Column("active_code", sa.Integer(), nullable=True),
    )
    op.bulk_insert(channel, [{"app": "gen-os", "revision": 0, "high_water": 0, "active_code": None}])
    op.create_table(
        "portal_mobile_releases",
        sa.Column("version_code", sa.Integer(), primary_key=True),
        sa.Column("version_name", sa.String(40), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("signer_sha256", sa.String(64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("url", sa.String(320), nullable=False),
        sa.Column("build_at", sa.String(40), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("source_commit", sa.String(40), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("staged_at", sa.DateTime(), nullable=False),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("visibility", sa.String(16), nullable=True),
        sa.Column("asset_verified_at", sa.DateTime(), nullable=True),
    )
    op.create_table(
        "portal_mobile_release_audit",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("operation", sa.String(16), nullable=False),
        sa.Column("version_code", sa.Integer(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("result", sa.String(24), nullable=False),
        sa.Column("actor", sa.String(36), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade():
    op.drop_table("portal_mobile_release_audit")
    op.drop_table("portal_mobile_releases")
    op.drop_table("portal_mobile_release_channels")
