"""Add the isolated management and tax register."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_37_register"
down_revision = "20261217_portal_36_tg"
branch_labels = None
depends_on = None


def _actor(name="actor_id"):
    return sa.Column(name, sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False)


def _book(primary_key=False):
    return sa.Column("book_id", sa.String(36), sa.ForeignKey("portal_accounting_books.id"),
                     nullable=False, primary_key=primary_key)


def _time():
    return sa.Column("created_at", sa.DateTime(), nullable=False)


def upgrade():
    op.create_table(
        "portal_accounting_books",
        sa.Column("id", sa.String(36), primary_key=True), sa.Column("name", sa.String(160), unique=True, nullable=False),
        _actor("creator_id"), _time(),
    )
    op.create_table(
        "portal_accounting_operations",
        sa.Column("id", sa.String(36), primary_key=True), _book(), _actor(), _time(),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("occurred_on", sa.Date(), nullable=False),
        sa.Column("tax_period", sa.Date()),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("direction", sa.String(80), nullable=False),
        sa.Column("document", sa.String(160), nullable=False),
        sa.Column("memo", sa.String(240), nullable=False),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("source_ref", sa.String(180)),
        sa.Column("related_id", sa.String(36), sa.ForeignKey("portal_accounting_operations.id")),
        sa.Column("reverses_id", sa.String(36), sa.ForeignKey("portal_accounting_operations.id")),
        sa.UniqueConstraint("source", "source_ref", name="uq_acc_source_ref"),
        sa.UniqueConstraint("book_id", "request_id", name="uq_acc_book_request"),
        sa.UniqueConstraint("reverses_id", name="uq_acc_reversal"),
        sa.CheckConstraint("currency IN ('UAH','USD','EUR','XTR')", name="ck_acc_currency"),
        sa.CheckConstraint(
            "kind IN ('sale','refund','expense','fee','payout','transfer','tax_paid')", name="ck_acc_kind",
        ),
        sa.CheckConstraint(
            "(amount_minor > 0 AND reverses_id IS NULL) OR (amount_minor < 0 AND reverses_id IS NOT NULL)",
            name="ck_acc_operation_sign",
        ),
    )
    op.create_index("ix_acc_operations_period", "portal_accounting_operations", ["book_id", "occurred_on", "id"])
    op.create_table(
        "portal_accounting_tax_decisions",
        sa.Column("operation_id", sa.String(36), sa.ForeignKey("portal_accounting_operations.id"), primary_key=True),
        _actor(), _time(),
        sa.Column("decision", sa.String(10), nullable=False), sa.Column("reason", sa.String(240), nullable=False),
        sa.CheckConstraint("decision IN ('include','exclude')", name="ck_acc_tax_decision"),
    )
    op.create_table(
        "portal_accounting_month_closes",
        _book(primary_key=True), _actor(), _time(), sa.Column("month", sa.Date(), primary_key=True),
    )


def downgrade():
    op.drop_table("portal_accounting_month_closes")
    op.drop_table("portal_accounting_tax_decisions")
    op.drop_table("portal_accounting_operations")
    op.drop_table("portal_accounting_books")
