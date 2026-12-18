"""Reserve unique test export rows for the Google Sheets node."""
import sqlalchemy as sa
from alembic import op

revision = "20261218_portal_43_sheets"
down_revision = "20261218_portal_42_process"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "portal_process_sheets_exports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(36), nullable=False, unique=True),
        sa.Column("target_hash", sa.String(64), nullable=False),
        sqlite_autoincrement=True,
    )


def downgrade():
    op.drop_table("portal_process_sheets_exports")
