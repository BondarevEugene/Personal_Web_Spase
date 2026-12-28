"""Seed the editable public footer link to the protected bot API documentation."""
import sqlalchemy as sa
from alembic import op

revision = "20261228_portal_64_api_footer"
down_revision = "20261228_portal_63_bot_control"
branch_labels = None
depends_on = None


def upgrade():
    links = sa.table(
        "portal_footer_links",
        sa.column("section", sa.String), sa.column("label", sa.String),
        sa.column("href", sa.String), sa.column("position", sa.Integer),
        sa.column("visible", sa.Boolean),
    )
    # Preserve existing links, including intentionally hidden custom links.
    existing = sa.select(sa.literal(1)).select_from(links).where(links.c.href == "/admin/bots/api")
    op.execute(links.insert().from_select(
        ["section", "label", "href", "position", "visible"],
        sa.select(sa.literal("information"), sa.literal("API ботов · документация"),
                  sa.literal("/admin/bots/api"), sa.literal(40), sa.literal(True)).where(~existing.exists()),
    ))


def downgrade():
    # This is editable CMS content, not a schema change. Preserve any owner edits
    # (including a hidden link); v1 already supports this URL.
    pass
