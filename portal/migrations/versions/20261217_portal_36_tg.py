"""Telegram support intake and case correspondence."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_portal_36_tg"
down_revision = "20261216_portal_35_checks"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("portal_customers") as batch:
        batch.add_column(sa.Column("telegram_id", sa.String(19), nullable=True))
        batch.create_unique_constraint("uq_portal_customers_telegram_id", ["telegram_id"])
    op.create_table(
        "portal_telegram_intake",
        sa.Column("chat_id", sa.String(19), primary_key=True),
        sa.Column("bot_id", sa.String(19), nullable=False),
        sa.Column("last_message_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16)),
        sa.Column("phone", sa.String(32)),
        sa.Column("email", sa.String(254)),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("last_request_at", sa.DateTime()),
    )
    op.create_table(
        "portal_telegram_cases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("chat_id", sa.String(19), nullable=False),
        sa.Column("bot_id", sa.String(19), nullable=False),
        sa.Column("ticket_id", sa.String(36), sa.ForeignKey("portal_support_tickets.id"), unique=True),
        sa.Column("lead_id", sa.String(36), sa.ForeignKey("portal_growth_leads.id"), unique=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("phone", sa.String(32), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("first_reply_at", sa.DateTime()),
    )
    op.create_table(
        "portal_telegram_case_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("case_id", sa.String(36), sa.ForeignKey("portal_telegram_cases.id"), nullable=False),
        sa.Column("operator_id", sa.String(36), sa.ForeignKey("portal_customers.id")),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("telegram_message_id", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_telegram_case_messages_case_id", "portal_telegram_case_messages", ["case_id"])


def downgrade():
    op.drop_table("portal_telegram_case_messages")
    op.drop_table("portal_telegram_cases")
    op.drop_table("portal_telegram_intake")
    with op.batch_alter_table("portal_customers") as batch:
        batch.drop_constraint("uq_portal_customers_telegram_id", type_="unique")
        batch.drop_column("telegram_id")
