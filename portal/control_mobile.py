"""Owner-only Android control pilot. Separate, expiring, read-only bearer sessions.

A browser owner session approves a six-digit code explicitly. The phone must
prove it originated the challenge. No password, bearer or code travels in URLs.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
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
RENEWAL_TTL = timedelta(minutes=2)
MAX_DEVICES = 5
KEY_RE = re.compile(r"[A-Za-z0-9_-]{100,180}\Z", re.ASCII)
SIG_RE = re.compile(r"[A-Za-z0-9_-]{80,120}\Z", re.ASCII)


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
    device_key: Mapped[str | None] = mapped_column(String(180))
    device_label: Mapped[str | None] = mapped_column(String(80))


class MobileControlSession(Base):
    __tablename__ = "portal_mobile_control_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    browser_session_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(64), index=True)


class MobileControlDevice(Base):
    __tablename__ = "portal_mobile_control_devices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    public_key: Mapped[str] = mapped_column(String(180), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    browser_session_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    renewal_nonce: Mapped[str | None] = mapped_column(String(32))
    renewal_expires_at: Mapped[datetime | None] = mapped_column(DateTime)


def public_key(value):
    if not isinstance(value, str) or not KEY_RE.fullmatch(value):
        raise ControlError("invalid", 422)
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        key = serialization.load_der_public_key(raw)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise TypeError
        canonical = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        if base64.urlsafe_b64encode(canonical).decode().rstrip("=") != value:
            raise ValueError
        return key, hashlib.sha256(canonical).hexdigest()
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise ControlError("invalid", 422) from None


def proof_of_key(value, signature, purpose, nonce):
    key, device_id = public_key(value)
    if not isinstance(signature, str) or not SIG_RE.fullmatch(signature):
        raise ControlError("invalid", 422)
    try:
        raw = base64.urlsafe_b64decode(signature + "=" * (-len(signature) % 4))
        key.verify(raw, f"omni-control:{purpose}:{nonce}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    except (ValueError, InvalidSignature):
        raise ControlError("forbidden", 403) from None
    return device_id


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def utc_text(value):
    if value is None:
        return None
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def permitted_owner(db, owner_id):
    return bool(owner_id and is_nexus_owner(db.get(Customer, owner_id)) and owner_id.lower() in operator_ids())


def valid_owner(db, owner_id, browser_hash, now):
    if not owner_id or not browser_hash:
        return False
    browser = db.get(PortalSession, browser_hash)
    return (permitted_owner(db, owner_id)
            and browser is not None and browser.customer_id == owner_id and browser.expires_at > now)


def start(db, proof_hash, device_key=None, device_label=None):
    if not isinstance(proof_hash, str) or not HASH_RE.fullmatch(proof_hash):
        raise ControlError("invalid", 422)
    if device_key is not None:
        public_key(device_key)
        if not isinstance(device_label, str) or not 1 <= len(device_label.strip()) <= 80 or any(ord(c) < 32 for c in device_label):
            raise ControlError("invalid", 422)
        device_label = device_label.strip()
    elif device_label is not None:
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
        device_key=device_key, device_label=device_label,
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


def redeem(db, challenge, proof, signature=None):
    if not isinstance(proof, str) or not PROOF_RE.fullmatch(proof):
        raise ControlError("invalid", 422)
    row = get_challenge(db, challenge)
    if row.device_key is not None:
        device_id = proof_of_key(row.device_key, signature, "pair", challenge)
    elif signature is not None:
        raise ControlError("invalid", 422)
    else:
        device_id = None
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
    if device_id is not None:
        # Serialize registration/revocation by owner; a public key is unique.
        db.execute(select(Customer).where(Customer.id == row.owner_id).with_for_update()).scalar_one()
        if not valid_owner(db, row.owner_id, row.browser_session_hash, now):
            raise ControlError("forbidden", 403)
        device = db.get(MobileControlDevice, device_id)
        if device is not None and device.owner_id != row.owner_id:
            raise ControlError("forbidden", 403)
        devices = db.scalar(select(func.count()).select_from(MobileControlDevice).where(
            MobileControlDevice.owner_id == row.owner_id,
        ))
        if device is None and devices >= MAX_DEVICES:
            raise ControlError("too_many_sessions", 429)
    count = db.scalar(select(func.count()).select_from(MobileControlSession).where(
        MobileControlSession.owner_id == row.owner_id, MobileControlSession.expires_at > now,
    ))
    if device_id is None and count >= MAX_SESSIONS:
        raise ControlError("too_many_sessions", 429)
    # CAS before issuing token; two redeemers cannot acquire the same grant.
    changed = db.execute(update(MobileControlChallenge).where(
        MobileControlChallenge.id == challenge, MobileControlChallenge.state == "approved",
        MobileControlChallenge.expires_at > now,
    ).values(state="consumed")).rowcount
    if changed != 1:
        raise ControlError("used", 409)
    if device_id is not None:
        if device is None:
            db.add(MobileControlDevice(
                id=device_id, owner_id=row.owner_id, public_key=row.device_key, label=row.device_label,
                browser_session_hash=row.browser_session_hash, created_at=now, last_seen=now,
            ))
        else:
            device.label = row.device_label
            device.last_seen = now
            device.renewal_nonce = None
            device.renewal_expires_at = None
        return issue_device_session(db, row.owner_id, device_id, row.browser_session_hash, now)
    source = db.get(PortalSession, row.browser_session_hash)
    expires = min(now + TOKEN_TTL, source.expires_at)
    return issue_session(db, row.owner_id, row.browser_session_hash, now, expires)


def issue_session(db, owner_id, browser_hash, now, expires, device_id=None):
    token = "ocm_" + secrets.token_urlsafe(32)
    db.add(MobileControlSession(
        token_hash=digest(token), owner_id=owner_id, browser_session_hash=browser_hash,
        expires_at=expires, issued_at=now, device_id=device_id,
    ))
    db.commit()
    return {"token": token, "expires_in": max(0, int((expires - now).total_seconds()))}


def issue_device_session(db, owner_id, device_id, browser_hash, now):
    db.execute(delete(MobileControlSession).where(MobileControlSession.device_id == device_id))
    return issue_session(db, owner_id, browser_hash, now, now + TOKEN_TTL, device_id)


def renewal_start(db, device_id):
    if not isinstance(device_id, str) or not HASH_RE.fullmatch(device_id):
        raise ControlError("invalid", 422)
    row = db.get(MobileControlDevice, device_id)
    if row is None or not permitted_owner(db, row.owner_id):
        raise ControlError("unauthorized", 401)
    now = utcnow()
    # Idempotent within the short window; callers cannot repeatedly invalidate
    # the outstanding nonce and do not receive any client data.
    if row.renewal_nonce and row.renewal_expires_at and row.renewal_expires_at > now:
        return {"challenge": row.renewal_nonce}
    nonce = secrets.token_urlsafe(24)
    changed = db.execute(update(MobileControlDevice).where(
        MobileControlDevice.id == device_id,
        MobileControlDevice.renewal_nonce == row.renewal_nonce,
    ).values(renewal_nonce=nonce, renewal_expires_at=now + RENEWAL_TTL)).rowcount
    if changed != 1:
        raise ControlError("retry", 409)
    db.commit()
    return {"challenge": nonce}


def renewal_finish(db, device_id, challenge, signature):
    if (not isinstance(device_id, str) or not HASH_RE.fullmatch(device_id)
            or not isinstance(challenge, str) or not CHALLENGE_RE.fullmatch(challenge)):
        raise ControlError("invalid", 422)
    row = db.get(MobileControlDevice, device_id)
    now = utcnow()
    if row is None or not permitted_owner(db, row.owner_id):
        raise ControlError("unauthorized", 401)
    if row.renewal_nonce != challenge or not row.renewal_expires_at or row.renewal_expires_at <= now:
        raise ControlError("expired", 410)
    if proof_of_key(row.public_key, signature, "renew", challenge) != device_id:
        raise ControlError("forbidden", 403)
    changed = db.execute(update(MobileControlDevice).where(
        MobileControlDevice.id == device_id, MobileControlDevice.renewal_nonce == challenge,
        MobileControlDevice.renewal_expires_at > now,
    ).values(renewal_nonce=None, renewal_expires_at=None, last_seen=now)).rowcount
    if changed != 1:
        raise ControlError("used", 409)
    return issue_device_session(db, row.owner_id, device_id, row.browser_session_hash, now)


def authorize(db, header):
    raw = header[7:] if isinstance(header, str) and header.startswith("Bearer ") else ""
    if not TOKEN_RE.fullmatch(raw):
        raise ControlError("unauthorized", 401)
    row = db.get(MobileControlSession, digest(raw))
    now = utcnow()
    if row is None or row.expires_at <= now:
        raise ControlError("unauthorized", 401)
    if row.device_id:
        device = db.get(MobileControlDevice, row.device_id)
        if device is None or device.owner_id != row.owner_id or not permitted_owner(db, row.owner_id):
            raise ControlError("forbidden", 403)
    elif not valid_owner(db, row.owner_id, row.browser_session_hash, now):
        raise ControlError("forbidden", 403)
    return row


def revoke_device(db, owner_id, device_id):
    if not isinstance(device_id, str) or not HASH_RE.fullmatch(device_id):
        raise ControlError("invalid", 422)
    db.execute(select(Customer).where(Customer.id == owner_id).with_for_update()).scalar_one_or_none()
    device = db.scalar(select(MobileControlDevice).where(
        MobileControlDevice.owner_id == owner_id, MobileControlDevice.id == device_id,
    ))
    if device is not None:
        db.execute(update(MobileControlChallenge).where(
            MobileControlChallenge.owner_id == owner_id, MobileControlChallenge.state == "approved",
            MobileControlChallenge.device_key == device.public_key,
        ).values(state="revoked"))
    db.execute(delete(MobileControlDevice).where(
        MobileControlDevice.owner_id == owner_id, MobileControlDevice.id == device_id))
    db.execute(delete(MobileControlSession).where(
        MobileControlSession.owner_id == owner_id, MobileControlSession.device_id == device_id))


def revoke(db, row):
    if row.device_id:
        revoke_device(db, row.owner_id, row.device_id)
    else:
        db.delete(row)
    db.commit()


def invalidate_all(db, owner_id):
    db.execute(select(Customer).where(Customer.id == owner_id).with_for_update()).scalar_one_or_none()
    db.execute(update(MobileControlChallenge).where(
        MobileControlChallenge.owner_id == owner_id, MobileControlChallenge.state == "approved",
    ).values(state="revoked"))
    db.execute(delete(MobileControlDevice).where(MobileControlDevice.owner_id == owner_id))
    db.execute(delete(MobileControlSession).where(MobileControlSession.owner_id == owner_id))


def revoke_all(db, owner_id):
    invalidate_all(db, owner_id)
    db.commit()
