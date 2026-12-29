"""Cash planning register, separate from actual accounting entries."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_portal_66_treasury"
down_revision = "20261228_portal_65_marketing"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_cash_accounts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("book_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("currency IN ('UAH','USD','EUR')", name="ck_cash_currency"),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["portal_customers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["book_id"],
            ["portal_accounting_books.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("book_id", "label", "currency", name="uq_cash_account"),
    )
    op.create_table(
        "portal_cash_snapshots",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("proof", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["portal_cash_accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["portal_customers.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_cash_snapshot",
        "portal_cash_snapshots",
        ["account_id", "day", "created_at"],
        unique=False,
    )
    op.create_table(
        "portal_cash_plans",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.String(length=36), nullable=False),
        sa.Column("direction", sa.String(length=3), nullable=False),
        sa.Column("due", sa.Date(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=False),
        sa.Column("state", sa.String(length=12), nullable=False),
        sa.Column("actual_day", sa.Date(), nullable=True),
        sa.Column("actual_minor", sa.BigInteger(), nullable=True),
        sa.Column("actual_ref", sa.String(length=120), nullable=True),
        sa.Column("resolved_by", sa.String(length=36), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("resolution_note", sa.String(length=120), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("direction IN ('in','out')", name="ck_cash_plan_direction"),
        sa.CheckConstraint(
            "state IN ('open','settled','cancelled')", name="ck_cash_plan_state"
        ),
        sa.CheckConstraint("amount_minor > 0", name="ck_cash_plan_amount"),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["portal_cash_accounts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["portal_customers.id"],
        ),
        sa.ForeignKeyConstraint(
            ["resolved_by"],
            ["portal_customers.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "account_id", "actual_ref", name="uq_cash_actual_reference"
        ),
        sa.UniqueConstraint("account_id", "reference", name="uq_cash_plan_reference"),
    )
    op.create_index(
        "ix_cash_plan_account", "portal_cash_plans", ["account_id", "due"], unique=False
    )


def downgrade():
    for name in ("portal_cash_plans", "portal_cash_snapshots", "portal_cash_accounts"):
        table = sa.table(name, sa.column("id", sa.String))
        if op.get_bind().scalar(sa.select(sa.func.count()).select_from(table)):
            raise RuntimeError("Export treasury records before destructive downgrade")
    op.drop_table("portal_cash_plans")
    op.drop_table("portal_cash_snapshots")
    op.drop_table("portal_cash_accounts")
