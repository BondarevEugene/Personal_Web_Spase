"""Use a direct Neon endpoint for migrations, not a transaction pooler."""
from alembic import context
from sqlalchemy import create_engine, pool

from portal.db import Base, migration_url
import portal.models  # noqa: F401
import omni_site.footer_store  # noqa: F401
import portal.managed_web_observation  # noqa: F401
import portal.mobile_releases  # noqa: F401
import portal.control_mobile  # noqa: F401
import portal.control_releases  # noqa: F401
import portal.numerologics_monitor  # noqa: F401
import portal.numerologics_pricing  # noqa: F401
import portal.cloud_hub  # noqa: F401
import portal.client_cloud_access  # noqa: F401
import portal.platform_roles  # noqa: F401
import portal.managed_bot_graphs  # noqa: F401
import portal.accounting_register  # noqa: F401
import portal.reporting_treasury  # noqa: F401
import portal.stars_settings  # noqa: F401
import portal.marketing_campaigns  # noqa: F401
import portal.fleet_direct  # noqa: F401
import portal.bot_control_store  # noqa: F401
import portal.project_finance  # noqa: F401
import portal.project_github  # noqa: F401
import portal.project_team  # noqa: F401
import portal.telegram_service_models  # noqa: F401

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
