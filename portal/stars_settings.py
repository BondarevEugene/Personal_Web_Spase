"""Owner-managed per-bot conversion scenarios, not payment instructions."""
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import DateTime, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.reporting_stars import RATE_USD, decimal


class StarsScenario(Base):
    __tablename__ = "portal_stars_scenarios"

    bot_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    reward_usd: Mapped[Decimal] = mapped_column(Numeric(15, 6), nullable=False)
    usd_uah: Mapped[Decimal | None] = mapped_column(Numeric(15, 6))
    fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(15, 6))
    fixed_uah: Mapped[Decimal | None] = mapped_column(Numeric(15, 6))
    target_stars: Mapped[Decimal | None] = mapped_column(Numeric(15, 6))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[str] = mapped_column(String(36), nullable=False)


def number(raw, low, high, precision=6, *, required=False):
    if not raw and not required:
        return None
    if len(raw) > 24:
        raise ValueError("Некорректное число")
    value = decimal(raw.replace(',', '.'))
    if not low <= value <= high or value != value.quantize(Decimal(10) ** -precision):
        raise ValueError("Проверьте диапазон и точность")
    return value


def params(reward, rate, fee, fixed, target):
    return {
        "reward_usd": number(reward, Decimal("0.000001"), 1, required=True),
        "usd_uah": number(rate, 1, 1000),
        "fee_pct": number(fee, 0, 100),
        "fixed_uah": number(fixed, 0, 1000000, 2),
        "target_stars": number(target, 1, 100000000, 0),
    }


def defaults():
    return StarsScenario(reward_usd=RATE_USD)


def quote(stars, settings):
    if not settings.usd_uah:
        return None
    gross = stars * settings.reward_usd * settings.usd_uah
    cents = Decimal("0.01")
    result = {"gross": gross.quantize(cents, rounding=ROUND_HALF_UP), "fee": None, "net": None}
    if settings.fee_pct is not None and settings.fixed_uah is not None:
        fee = gross * settings.fee_pct / 100 + settings.fixed_uah
        result["fee"] = fee.quantize(cents, rounding=ROUND_HALF_UP)
        result["net"] = max(Decimal(0), gross-fee).quantize(cents, rounding=ROUND_HALF_UP)
    return result
