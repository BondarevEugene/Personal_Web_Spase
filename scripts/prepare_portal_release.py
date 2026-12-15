"""Migrate an explicitly configured Railway portal DB before the release starts."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import make_url

from portal.db import has_portal_postgres, migration_url

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    runtime = os.getenv("OMNI_PORTAL_DATABASE_URL", "").strip()
    migration = os.getenv("OMNI_PORTAL_MIGRATION_URL", "").strip()
    if not runtime and not migration:
        print("Portal PostgreSQL is not configured; no migration run. Public lead intake stays disabled.")
        return 0

    try:
        if not has_portal_postgres():
            raise ValueError("The portal runtime must have an explicit PostgreSQL target")
        direct = make_url(migration_url())
        if direct.get_backend_name() != "postgresql" or not direct.host or not direct.database:
            raise ValueError("The migration target must be PostgreSQL")
        if direct.database != make_url(runtime).database:
            raise ValueError("Runtime and migration targets must use the same database")
        command.upgrade(Config(str(ROOT / "portal_alembic.ini")), "head")
    except Exception as exc:  # noqa: BLE001 (sanitize all failure paths)
        # No connection URLs, passwords or SQL parameters in release logs.
        print(f"Portal release migration failed ({type(exc).__name__}); deployment stopped.")
        return 1
    print("Portal migrations completed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
