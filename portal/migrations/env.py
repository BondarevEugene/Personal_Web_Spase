"""Use a direct Neon endpoint for migrations, not a transaction pooler."""
from alembic import context
from sqlalchemy import create_engine, pool

import omni_site.footer_store  # noqa: F401
import portal.accounting_register
import portal.bot_control_store
import portal.client_cloud_access
import portal.cloud_hub
import portal.control_mobile
import portal.control_releases
import portal.fleet_direct
import portal.managed_bot_graphs
import portal.managed_web_observation
import portal.marketing_campaigns
import portal.mobile_releases
import portal.models
import portal.numerologics_monitor
import portal.numerologics_pricing
import portal.platform_roles
import portal.project_finance
import portal.project_github
import portal.project_team
import portal.rbac
import portal.reporting_treasury
import portal.stars_settings
import portal.telegram_service_models  # noqa: F401
from portal.db import Base, migration_url

target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(url=migration_url(), target_metadata=target_metadata,
                      literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = create_engine(migration_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
