"""Versioned, immutable bot presentation releases. No payment authority."""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Integer, String, Text, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from portal.bot_control_contract import empty_content, encode, validate_content
from portal.db import Base

BOT_KEY = "food_porn"


@dataclass(frozen=True)
class ControlSpec:
    key: str
    blank: Callable
    validate: Callable


PRESENTATION = ControlSpec(BOT_KEY, empty_content, validate_content)


class BotControl(Base):
    __tablename__ = "portal_bot_control"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    active: Mapped[int] = mapped_column(Integer, nullable=False)
    latest: Mapped[int] = mapped_column(Integer, nullable=False)
    draft_json: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(36), nullable=False)


class BotControlRelease(Base):
    __tablename__ = "portal_bot_control_release"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(36), nullable=False)


class BotControlDelivery(Base):
    __tablename__ = "portal_bot_control_delivery"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(32), nullable=False)
    pulled_version: Mapped[int] = mapped_column(Integer, nullable=False)
    pulled_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    pulled_at: Mapped[int] = mapped_column(Integer, nullable=False)
    received_version: Mapped[int | None] = mapped_column(Integer)
    received_digest: Mapped[str | None] = mapped_column(String(64))
    received_at: Mapped[int | None] = mapped_column(Integer)
    provider_status: Mapped[str | None] = mapped_column(Text)


class ConcurrentEdit(ValueError):
    pass


def active_payload(db, version=None, *, spec=PRESENTATION):
    state = db.get(BotControl, spec.key)
    version = (state.active if state else 0) if version is None else version
    if not version:
        return 0, spec.blank()
    release = db.get(BotControlRelease, (spec.key, version))
    if release is None:
        raise LookupError("Release not found")
    return version, spec.validate(json.loads(release.payload))


def state_for(db, *, spec=PRESENTATION):
    row = db.get(BotControl, spec.key)
    versions = db.scalars(select(BotControlRelease.version).where(
        BotControlRelease.key == spec.key,
    ).order_by(BotControlRelease.version.desc()).limit(50)).all()
    return {
        "revision": row.revision if row else 0,
        "active": row.active if row else 0,
        "draft": spec.validate(json.loads(row.draft_json)) if row else spec.blank(),
        "versions": versions,
    }


def save(db, content, *, actor, revision, spec=PRESENTATION):
    payload = encode(spec.validate(content)).decode()
    if revision == 0:
        try:
            db.add(BotControl(key=spec.key, revision=1, active=0, latest=0,
                              draft_json=payload, actor=actor))
            db.commit()
            return
        except IntegrityError:
            db.rollback()
            raise ConcurrentEdit("Refresh the editor") from None
    result = db.execute(update(BotControl).where(
        BotControl.key == spec.key, BotControl.revision == revision,
    ).values(revision=revision + 1, draft_json=payload, actor=actor))
    if result.rowcount != 1:
        db.rollback()
        raise ConcurrentEdit("Refresh the editor")
    db.commit()


def switch(db, *, actor, revision, version=None, spec=PRESENTATION):
    row = db.get(BotControl, spec.key)
    if revision < 1 or row is None or row.revision != revision:
        raise ConcurrentEdit("Refresh the editor")
    latest = row.latest
    if version is None:
        version = latest + 1
        if version >= 2**31:
            raise ValueError("Version limit")
        latest = version
        payload = encode(spec.validate(json.loads(row.draft_json))).decode()
        db.add(BotControlRelease(key=spec.key, version=version, payload=payload, actor=actor))
    else:
        active_payload(db, version, spec=spec)
    try:
        result = db.execute(update(BotControl).where(
            BotControl.key == spec.key, BotControl.revision == revision,
        ).values(revision=revision + 1, active=version, latest=latest, actor=actor))
        if result.rowcount != 1:
            db.rollback()
            raise ConcurrentEdit("Refresh the editor")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConcurrentEdit("Refresh the editor") from None
