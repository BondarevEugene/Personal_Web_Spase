"""Register campaign identities; costs remain in the existing accounting book."""
import sqlalchemy as sa
from alembic import op

revision = "20261228_portal_65_marketing"
down_revision = "20261228_portal_64_api_footer"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_marketing_campaigns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("medium", sa.String(40), nullable=False),
        sa.Column("slug", sa.String(50), nullable=False),
        sa.Column("destination", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("source", "medium", "slug", name="uq_marketing_utm"),
    )
    op.create_table(
        "portal_marketing_daily_clicks",
        sa.Column("campaign_id", sa.String(36), sa.ForeignKey("portal_marketing_campaigns.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("count", sa.BigInteger(), nullable=False),
    )


def downgrade():
    campaigns = sa.table("portal_marketing_campaigns", sa.column("id", sa.String))
    if op.get_bind().scalar(sa.select(sa.func.count()).select_from(campaigns)):
        raise RuntimeError("Export campaign registry before a destructive downgrade")
    op.drop_table("portal_marketing_daily_clicks")
    op.drop_table("portal_marketing_campaigns")
