"""Independent verified-email account recovery and data requests."""
import sqlalchemy as sa
from alembic import op

revision = "20261227_portal_61_identity"
down_revision = "20261225_portal_60_ctl_release"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_account_challenges",
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("purpose", sa.String(16), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("nonce", sa.String(32), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime, nullable=False),
        sa.Column("remaining", sa.Integer, nullable=False),
    )
    op.create_table(
        "portal_account_mail_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_portal_account_mail_events_customer_id","portal_account_mail_events",["customer_id"])
    op.create_index("ix_portal_account_mail_events_created_at","portal_account_mail_events",["created_at"])
    op.create_table(
        "portal_account_data_requests",
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_table(
        "portal_technical_accounts",
        sa.Column("id",sa.String(16),primary_key=True),
        sa.Column("name",sa.String(64),nullable=False),
        sa.Column("digest",sa.String(64),nullable=False),
        sa.Column("scopes",sa.String(100),nullable=False),
        sa.Column("expires_at",sa.DateTime,nullable=False),
        sa.Column("revoked",sa.Boolean,nullable=False),
        sa.Column("created_at",sa.DateTime,nullable=False),
        sa.Column("last_used",sa.DateTime),
        sa.Column("rate_minute",sa.Integer,nullable=False),
        sa.Column("rate_hits",sa.Integer,nullable=False),
    )


def downgrade():
    op.drop_table("portal_technical_accounts")
    op.drop_table("portal_account_data_requests")
    op.drop_table("portal_account_mail_events")
    op.drop_table("portal_account_challenges")
