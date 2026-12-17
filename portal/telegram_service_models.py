"""Persistent intake, case links, and delivery records for the studio Telegram bot."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import utcnow, uuid


class TelegramIntake(Base):
    __tablename__ = "portal_telegram_intake"
    chat_id: Mapped[str] = mapped_column(String(19), primary_key=True)
    bot_id: Mapped[str] = mapped_column(String(19), nullable=False)
    last_message_id: Mapped[int] = mapped_column(default=0)
    kind: Mapped[str | None] = mapped_column(String(16))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(254))
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)
    last_request_at: Mapped[datetime | None] = mapped_column(DateTime())


class TelegramCase(Base):
    __tablename__ = "portal_telegram_cases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    chat_id: Mapped[str] = mapped_column(String(19), nullable=False)
    bot_id: Mapped[str] = mapped_column(String(19), nullable=False)
    ticket_id: Mapped[str | None] = mapped_column(ForeignKey("portal_support_tickets.id"), unique=True)
    lead_id: Mapped[str | None] = mapped_column(ForeignKey("portal_growth_leads.id"), unique=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    phone: Mapped[str] = mapped_column(String(32), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)
    first_reply_at: Mapped[datetime | None] = mapped_column(DateTime())


class TelegramCaseMessage(Base):
    __tablename__ = "portal_telegram_case_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("portal_telegram_cases.id"), index=True)
    operator_id: Mapped[str | None] = mapped_column(ForeignKey("portal_customers.id"))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    telegram_message_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)
