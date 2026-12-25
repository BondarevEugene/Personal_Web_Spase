"""Owner-only Android control pilot. Separate, expiring, read-only bearer sessions.

A browser owner session approves a six-digit code explicitly. The phone must
prove it originated the challenge. No password, bearer or code travels in URLs.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, Integer, String, delete, func, select, update
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base
from portal.models import Customer, PortalSession, utcnow
from portal.nexus import is_nexus_owner
from portal.support_admin import operator_ids

CHALLENGE_RE = re.compile(r"[A-Za-z0-9_-]{32}\Z", re.ASCII)
PROOF_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z", re.ASCII)
HASH_RE = re.compile(r"[a-f0-9]{64}\Z", re.ASCII)
TOKEN_RE = re.compile(r"ocm_[A-Za-z0-9_-]{43}\Z", re.ASCII)
CODE_RE = re.compile(r"[0-9]{6}\Z", re.ASCII)
CHALLENGE_TTL = timedelta(minutes=5)
TOKEN_TTL = timedelta(hours=1)
MAX_ATTEMPTS = 5
MAX_PENDING = 200
MAX_SESSIONS = 5


class ControlError(Exception):
    def __init__(self, code: str, status: int):
        self.code = code
        self.status = status
        super().__init__(code)


class MobileControlChallenge(Base):
    __tablename__ = "portal_mobile_control_challenges"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    proof_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    owner_id: Mapped[str | None] = mapped_column(String(36))
    browser_session_hash: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class MobileControlSession(Base):
    __tablename__ = "portal_mobile_control_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    browser_session_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def utc_text(value):
    if value is None:
        return None
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def valid_owner(db, owner_id, browser_hash, now):
    if not owner_id or not browser_hash:
        return False
    owner = db.get(Customer, owner_id)
    browser = db.get(PortalSession, browser_hash)
    return (is_nexus_owner(owner) and owner_id.lower() in operator_ids()
            and browser is not None and browser.customer_id == owner_id and browser.expires_at > now)


def start(db, proof_hash):
    if not isinstance(proof_hash, str) or not HASH_RE.fullmatch(proof_hash):
        raise ControlError("invalid", 422)
    now = utcnow()
    db.execute(delete(MobileControlChallenge).where(MobileControlChallenge.expires_at <= now))
    db.execute(delete(MobileControlSession).where(MobileControlSession.expires_at <= now))
    count = db.scalar(select(func.count()).select_from(MobileControlChallenge).where(
        MobileControlChallenge.state.in_(("pending", "approved")),
    ))
    if count >= MAX_PENDING:
        raise ControlError("retry", 429)
    challenge = secrets.token_urlsafe(24)
    code = f"{secrets.randbelow(1_000_000):06}"
    db.add(MobileControlChallenge(
        id=challenge, proof_hash=proof_hash, code_hash=digest(challenge + "." + code),
        state="pending", attempts=0, expires_at=now + CHALLENGE_TTL,
    ))
    db.commit()
    return {"challenge": challenge, "code": code, "expires_in": int(CHALLENGE_TTL.total_seconds())}


def get_challenge(db, challenge):
    if not isinstance(challenge, str) or not CHALLENGE_RE.fullmatch(challenge):
        raise ControlError("invalid", 422)
    row = db.get(MobileControlChallenge, challenge)
    if row is None or row.expires_at <= utcnow():
        raise ControlError("expired", 410)
    return row


def approve(db, challenge, code, owner_id, browser_hash):
    now = utcnow()
    if not valid_owner(db, owner_id, browser_hash, now):
        raise ControlError("forbidden", 403)
    row = get_challenge(db, challenge)
    if row.state != "pending":
        raise ControlError("used", 409)
    if row.attempts >= MAX_ATTEMPTS:
        raise ControlError("locked", 429)
    matches = bool(isinstance(code, str) and CODE_RE.fullmatch(code)
                   and hmac.compare_digest(row.code_hash, digest(challenge + "." + code)))
    attempts = row.attempts
    statement = update(MobileControlChallenge).where(
        MobileControlChallenge.id == challenge, MobileControlChallenge.state == "pending",
        MobileControlChallenge.attempts == attempts, MobileControlChallenge.expires_at > now,
    )
    if not matches:
        changed = db.execute(statement.values(attempts=attempts + 1)).rowcount
        if changed != 1:
            raise ControlError("retry", 409)
        db.commit()
        raise ControlError("locked" if attempts + 1 == MAX_ATTEMPTS else "wrong_code",
                           429 if attempts + 1 == MAX_ATTEMPTS else 400)
    changed = db.execute(statement.values(
        state="approved", owner_id=owner_id, browser_session_hash=browser_hash,
    )).rowcount
    if changed != 1:
        raise ControlError("retry", 409)
    db.commit()


def redeem(db, challenge, proof):
    if not isinstance(proof, str) or not PROOF_RE.fullmatch(proof):
        raise ControlError("invalid", 422)
    row = get_challenge(db, challenge)
    # Check possession before disclosing approval state.
    if not hmac.compare_digest(row.proof_hash, digest(proof)):
        raise ControlError("forbidden", 403)
    if row.state == "pending":
        raise ControlError("locked" if row.attempts >= MAX_ATTEMPTS else "pending",
                           429 if row.attempts >= MAX_ATTEMPTS else 409)
    if row.state != "approved":
        raise ControlError("used", 409)
    now = utcnow()
    if not valid_owner(db, row.owner_id, row.browser_session_hash, now):
        raise ControlError("forbidden", 403)
    count = db.scalar(select(func.count()).select_from(MobileControlSession).where(
        MobileControlSession.owner_id == row.owner_id, MobileControlSession.expires_at > now,
    ))
    if count >= MAX_SESSIONS:
        raise ControlError("too_many_sessions", 429)
    # CAS before issuing token; two redeemers cannot acquire the same grant.
    changed = db.execute(update(MobileControlChallenge).where(
        MobileControlChallenge.id == challenge, MobileControlChallenge.state == "approved",
        MobileControlChallenge.expires_at > now,
    ).values(state="consumed")).rowcount
    if changed != 1:
        raise ControlError("used", 409)
    source = db.get(PortalSession, row.browser_session_hash)
    expires = min(now + TOKEN_TTL, source.expires_at)
    token = "ocm_" + secrets.token_urlsafe(32)
    db.add(MobileControlSession(
        token_hash=digest(token), owner_id=row.owner_id,
        browser_session_hash=row.browser_session_hash, expires_at=expires, issued_at=now,
    ))
    db.commit()
    return {"token": token, "expires_in": max(0, int((expires - now).total_seconds()))}


def authorize(db, header):
    raw = header[7:] if isinstance(header, str) and header.startswith("Bearer ") else ""
    if not TOKEN_RE.fullmatch(raw):
        raise ControlError("unauthorized", 401)
    row = db.get(MobileControlSession, digest(raw))
    now = utcnow()
    if row is None or row.expires_at <= now:
        raise ControlError("unauthorized", 401)
    if not valid_owner(db, row.owner_id, row.browser_session_hash, now):
        raise ControlError("forbidden", 403)
    return row


def revoke(db, row):
    db.delete(row)
    db.commit()


def revoke_all(db, owner_id):
    db.execute(update(MobileControlChallenge).where(
        MobileControlChallenge.owner_id == owner_id, MobileControlChallenge.state == "approved",
    ).values(state="revoked"))
    db.execute(delete(MobileControlSession).where(MobileControlSession.owner_id == owner_id))
    db.commit()
