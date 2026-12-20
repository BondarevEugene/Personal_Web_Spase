"""Bounded, aggregate-only health snapshots for the first-party NumerologicsBot."""

import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from secrets import compare_digest

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Integer,
    String,
    select,
    update,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, lead_intake_configured, session_factory

BOT_KEY = "numerologicsbot"
USERNAME = "NumerologicsBot"
TOKEN_ENV = "NUMEROLOGY_MONITOR_TOKEN"
BOT_ID_ENV = "NUMEROLOGY_MONITOR_TELEGRAM_ID"
MAX_TELEGRAM_ID = (1 << 53) - 1
MAX_COUNT = (1 << 31) - 1
MAX_BODY = 1024
STALE_AFTER_SECONDS = 180

LABELS = {
    "unconfigured": "Мониторинг не настроен",
    "awaiting_signal": "Первый сигнал ещё не получен",
    "fresh": "Сигнал получен",
    "stale": "Нет свежего сигнала",
    "degraded": "Бот сообщает о проблеме с Telegram",
    "unavailable": "Хранилище сигнала недоступно",
}


class Pulse(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    telegram_id: int = Field(gt=0, le=MAX_TELEGRAM_ID)
    instance_id: str = Field(pattern=r"^[0-9a-f]{32}$", min_length=32, max_length=32)
    sequence: int = Field(gt=0, le=MAX_COUNT)
    polling_ok: bool
    pdf_delivered: int = Field(ge=0, le=MAX_COUNT)
    pdf_failed: int = Field(ge=0, le=MAX_COUNT)


class Instance(Base):
    __tablename__ = "portal_numerologics_monitor_instances"
    __table_args__ = (CheckConstraint("active_slot IS NULL OR active_slot = 1", name="ck_num_monitor_slot"),)

    instance_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    active_slot: Mapped[int | None] = mapped_column(Integer, unique=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger(), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    polling_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    pdf_delivered: Mapped[int] = mapped_column(Integer, nullable=False)
    pdf_failed: Mapped[int] = mapped_column(Integer, nullable=False)
    received_epoch: Mapped[int] = mapped_column(BigInteger(), nullable=False)


@dataclass(frozen=True)
class Snapshot:
    state: str
    telegram_id: int | None = None
    last_seen: str = ""
    pdf_delivered: int | None = None
    pdf_failed: int | None = None

    @property
    def status(self) -> str:
        return LABELS[self.state]


def configuration() -> tuple[str, int] | None:
    token = os.getenv(TOKEN_ENV, "")
    target_id = os.getenv(BOT_ID_ENV, "").strip()
    if (
        not re.fullmatch(r"[A-Za-z0-9._~-]{32,256}", token)
        or not re.fullmatch(r"[1-9][0-9]{0,15}", target_id)
        or int(target_id) > MAX_TELEGRAM_ID
    ):
        return None
    return token, int(target_id)


def authorized_id(headers: list[str]) -> int | None:
    config = configuration()
    if not config or len(headers) != 1:
        return None
    scheme, separator, credential = headers[0].partition(" ")
    if scheme.lower() != "bearer" or not separator or not compare_digest(credential.encode(), config[0].encode()):
        return None
    return config[1]


def epoch() -> int:
    return int(datetime.now(UTC).timestamp())


def store(pulse: Pulse, received_epoch: int) -> None:
    """Replay/old boot is a no-op. A competing first write may retry on its next pulse."""
    with session_factory()() as db:
        active = db.scalar(select(Instance).where(Instance.active_slot == 1).with_for_update())
        if active and active.instance_id == pulse.instance_id:
            if (
                pulse.sequence <= active.sequence or pulse.telegram_id != active.telegram_id
                or pulse.pdf_delivered < active.pdf_delivered or pulse.pdf_failed < active.pdf_failed
                or received_epoch < active.received_epoch
            ):
                return
            db.execute(update(Instance).where(
                Instance.instance_id == active.instance_id, Instance.active_slot == 1,
                Instance.sequence == active.sequence,
            ).values(
                sequence=pulse.sequence, polling_ok=pulse.polling_ok, pdf_delivered=pulse.pdf_delivered,
                pdf_failed=pulse.pdf_failed, received_epoch=received_epoch,
            ))
        else:
            # Permanent retired-instance markers prevent delayed older workers restoring stale state.
            if db.get(Instance, pulse.instance_id) is not None:
                return
            if active:
                active.active_slot = None
                db.flush()
            db.add(Instance(**pulse.model_dump(), active_slot=1, received_epoch=received_epoch))
        db.commit()


def snapshot() -> Snapshot:
    config = configuration()
    if not config:
        return Snapshot("unconfigured")
    if not lead_intake_configured():
        return Snapshot("unavailable")
    try:
        with session_factory()() as db:
            row = db.scalar(select(Instance).where(Instance.active_slot == 1))
    except SQLAlchemyError:
        return Snapshot("unavailable")
    if row is None or row.telegram_id != config[1]:
        return Snapshot("awaiting_signal")
    age = epoch() - row.received_epoch
    if age < 0:
        return Snapshot("unavailable")
    state = "stale" if age >= STALE_AFTER_SECONDS else ("fresh" if row.polling_ok else "degraded")
    return Snapshot(
        state=state, telegram_id=row.telegram_id,
        last_seen=datetime.fromtimestamp(row.received_epoch, UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
        pdf_delivered=row.pdf_delivered, pdf_failed=row.pdf_failed,
    )
