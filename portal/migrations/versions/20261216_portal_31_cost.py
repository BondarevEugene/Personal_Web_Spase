"""Project rates, direct budget, and immutable valuations of logged work."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_31_cost"
down_revision = "20261216_portal_30_cal"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_project_labor_rates",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_project_finance_plans.project_id"), primary_key=True),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id"), primary_key=True),
        sa.Column("hourly_minor", sa.BigInteger(), nullable=False),
        sa.Column("updated_by_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("hourly_minor >= 0", name="ck_project_labor_rate"),
    )
    op.create_table(
        "portal_project_direct_budgets",
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_project_finance_plans.project_id"), primary_key=True),
        sa.Column("direct_minor", sa.BigInteger(), nullable=False),
        sa.Column("updated_by_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("direct_minor >= 0", name="ck_project_direct_budget"),
    )
    op.create_table(
        "portal_project_time_valuations",
        sa.Column(
            "entry_id", sa.String(36), sa.ForeignKey("portal_client_project_time_entries.id"), primary_key=True,
        ),
        sa.Column("hourly_minor", sa.BigInteger(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "hourly_minor >= 0 AND amount_minor >= 0 AND minutes > 0", name="ck_project_time_valuation",
        ),
    )


def downgrade():
    op.drop_table("portal_project_time_valuations")
    op.drop_table("portal_project_direct_budgets")
    op.drop_table("portal_project_labor_rates")
