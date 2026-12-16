"""Store project scheduling data and finish-to-start dependencies."""

import sqlalchemy as sa
from alembic import op

revision = "20261216_portal_29_plan"
down_revision = "20261216_portal_28"
branch_labels = None
depends_on = None


def upgrade():
    ref = "portal_client_project_tasks.id"
    op.create_table(
        "portal_client_project_task_timing",
        sa.Column("task_id", sa.String(36), sa.ForeignKey(ref, ondelete="CASCADE"), primary_key=True),
        sa.Column("duration_days", sa.Integer()),
        sa.Column("remaining_days", sa.Integer()),
        sa.Column("actual_start", sa.Date()),
        sa.Column("actual_finish", sa.Date()),
        sa.CheckConstraint("duration_days BETWEEN 1 AND 3650", name="ck_task_duration_days"),
        sa.CheckConstraint("remaining_days BETWEEN 1 AND 3650", name="ck_task_remaining_days"),
    )
    op.create_table(
        "portal_client_project_task_links",
        sa.Column("task_id", sa.String(36), sa.ForeignKey(ref, ondelete="CASCADE"), primary_key=True),
        sa.Column("predecessor_id", sa.String(36), sa.ForeignKey(ref, ondelete="CASCADE"), primary_key=True),
        sa.CheckConstraint("task_id <> predecessor_id", name="ck_task_distinct_dependency"),
    )

    op.create_table(
        "portal_client_project_baselines",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("portal_client_projects.id"), nullable=False),
        sa.Column("actor_id", sa.String(36), sa.ForeignKey("portal_customers.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("finish", sa.Date(), nullable=False),
        sa.Column("task_dates_json", sa.Text(), nullable=False),
        sa.Column("estimated_minutes", sa.Integer(), nullable=False),
        sa.Column("estimated_tasks", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("project_id", "version", name="uq_project_baseline_version"),
    )
    op.create_index("ix_portal_client_project_baselines_project_id", "portal_client_project_baselines", ["project_id"])


def downgrade():
    op.drop_table("portal_client_project_baselines")
    op.drop_table("portal_client_project_task_links")
    op.drop_table("portal_client_project_task_timing")
