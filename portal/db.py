"""Isolated customer-portal DB. Use Neon URL from environment, never commit it."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, sessionmaker

ROOT = Path(__file__).resolve().parent.parent


class Base(DeclarativeBase):
    pass


def has_portal_postgres() -> bool:
    """Only an explicit PostgreSQL target is durable on Railway."""
    value = os.getenv("OMNI_PORTAL_DATABASE_URL", "").strip()
    if not value:
        return False
    try:
        url = make_url(value)
    except ArgumentError:
        return False
    return url.get_backend_name() == "postgresql" and bool(url.host and url.database)


def lead_intake_configured() -> bool:
    """Keep local SQLite development; never accept leads on ephemeral Railway SQLite."""
    return not os.getenv("RAILWAY_ENVIRONMENT_ID") or has_portal_postgres()


def _with_installed_postgres_driver(value: str) -> str:
    """Keep the bare provider URL stable across SQLAlchemy versions."""
    if value.startswith("postgresql://"):
        return value.replace("postgresql://", "postgresql+psycopg2://", 1)
    return value


def database_url() -> str:
    return _with_installed_postgres_driver(os.getenv("OMNI_PORTAL_DATABASE_URL") or
            f"sqlite:///{(ROOT / 'portal_dev.sqlite3').as_posix()}")


def migration_url() -> str:
    url = os.getenv("OMNI_PORTAL_MIGRATION_URL") or database_url()
    if "-pooler." in url and url.startswith("postgresql"):
        raise RuntimeError("Use a DIRECT Neon URL for schema migrations (OMNI_PORTAL_MIGRATION_URL)")
    return _with_installed_postgres_driver(url)


@lru_cache(maxsize=1)
def engine():
    url = database_url()
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


@lru_cache(maxsize=1)
def session_factory():
    return sessionmaker(bind=engine(), autoflush=False, expire_on_commit=False)
