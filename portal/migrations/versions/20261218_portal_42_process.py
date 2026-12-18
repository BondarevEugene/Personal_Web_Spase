"""Store isolated runs of the visual process canvas."""
import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_42_process"
down_revision = "20261217_portal_41_pilot"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_process_pilot_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("portal_customers.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("canvas_json", sa.Text(), nullable=False),
        sa.Column("state_json", sa.Text(), nullable=False),
        sa.Column("file_data", sa.LargeBinary()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_portal_process_pilot_runs_customer_id", "portal_process_pilot_runs", ["customer_id"])


def downgrade():
    op.drop_index("ix_portal_process_pilot_runs_customer_id", table_name="portal_process_pilot_runs")
    op.drop_table("portal_process_pilot_runs")
