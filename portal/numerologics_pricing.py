"""Versioned first-party PDF tariff. Revisions are also its immutable audit log."""

import os
import re
from datetime import datetime
from secrets import compare_digest
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, String, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import utcnow

OWNER_ENV = "OMNI_NUMEROLOGY_PRICING_OWNER_ID"
TOKEN_ENV = "NUMEROLOGY_PRICING_TOKEN"
MAX_STARS = 10_000
DEFAULT_AMOUNT = 10


class PricingConfig(BaseModel):
    enabled: bool = False
    currency: Literal["XTR"] = "XTR"
    amount: int = Field(default=DEFAULT_AMOUNT, ge=1, le=MAX_STARS)


class PricingRevision(Base):
    __tablename__ = "portal_numerologics_pdf_pricing"
    __table_args__ = (
        CheckConstraint("revision >= 1", name="ck_numerologics_pricing_revision"),
        CheckConstraint("amount >= 1 AND amount <= 10000", name="ck_numerologics_pricing_amount"),
    )

    revision: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_id: Mapped[str] = mapped_column(String(36), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(), nullable=False, default=utcnow)


class StalePricing(Exception):
    """A different tab or operator already changed the tariff."""


def can_edit(operator_id: str) -> bool:
    owner_id = os.getenv(OWNER_ENV, "").strip().lower()
    return bool(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", owner_id)) and (
        operator_id.lower() == owner_id
    )


def token_configured() -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", os.getenv(TOKEN_ENV, "")))


def token_allowed(authorization: str) -> bool:
    scheme, separator, credential = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token_configured():
        return False
    return compare_digest(credential.encode(), os.environ[TOKEN_ENV].encode())


def current(db):
    row = db.scalar(select(PricingRevision).order_by(PricingRevision.revision.desc()).limit(1))
    if row is None:
        return PricingConfig(), 0
    return PricingConfig(enabled=row.enabled, amount=row.amount), row.revision


def save(db, *, expected_revision: int, settings: PricingConfig, actor_id: str):
    existing, revision = current(db)
    if revision != expected_revision:
        raise StalePricing()
    if settings == existing:
        return
    db.add(PricingRevision(
        revision=revision + 1, enabled=settings.enabled, amount=settings.amount, actor_id=actor_id,
    ))
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise StalePricing() from exc
