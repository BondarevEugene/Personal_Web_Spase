"""Add private project financial plans and append-only actual records."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_28"
down_revision = "20261216_portal_27_lead"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_project_finance_plans",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id"), primary_key=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("revenue_minor", sa.BigInteger(), nullable=False),
        sa.Column("cost_minor", sa.BigInteger(), nullable=False),
        sa.Column("updated_by_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("currency IN ('UAH','USD','EUR')", name="ck_project_finance_currency"),
        sa.CheckConstraint("revenue_minor >= 0 AND cost_minor >= 0", name="ck_project_finance_plan_nonnegative"),
    )
    op.create_table(
        "portal_project_finance_entries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_project_finance_plans.project_id"), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("note", sa.String(240), nullable=False),
        sa.Column("reversal_of_id", sa.String(36), sa.ForeignKey("portal_project_finance_entries.id")),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "request_id", name="uq_project_finance_request"),
        sa.UniqueConstraint("reversal_of_id", name="uq_project_finance_single_reversal"),
        sa.CheckConstraint("kind IN ('revenue','direct_cost','labor')", name="ck_project_finance_kind"),
        sa.CheckConstraint(
            "(amount_minor > 0 AND reversal_of_id IS NULL) OR (amount_minor < 0 AND reversal_of_id IS NOT NULL)",
            name="ck_project_finance_entry_sign",
        ),
    )
    op.create_index(
        "ix_portal_project_finance_entries_project_id", "portal_project_finance_entries", ["project_id"],
    )


def downgrade():
    op.drop_index("ix_portal_project_finance_entries_project_id", table_name="portal_project_finance_entries")
    op.drop_table("portal_project_finance_entries")
    op.drop_table("portal_project_finance_plans")
