"""OmniFactory-only account email challenge. No shared database or bot token."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import delete, func, select

from portal.models import PortalAccountChallenge, PortalAccountMailEvent, utcnow


def ready():
    pepper=os.getenv("OMNI_ACCOUNT_RECOVERY_PEPPER","")
    return (os.getenv("OMNI_ACCOUNT_MAIL_ENABLED")=="1" and len(pepper)>=32 and len(set(pepper))>=12
            and all(os.getenv("OMNI_ACCOUNT_SMTP_"+key) for key in ("HOST","USER","PASSWORD","FROM")))


def digest(uid, purpose, email, nonce, code):
    material=json.dumps([uid,purpose,email,nonce,code],ensure_ascii=True).encode()
    return hmac.new(os.environ["OMNI_ACCOUNT_RECOVERY_PEPPER"].encode(),material,hashlib.sha256).hexdigest()


def issue(db, user, purpose):
    """Caller locks the Customer row. Rate limits persist in the account database."""
    if not ready() or purpose not in {"verify","recover"} or not user.is_active or (purpose=="recover" and not user.email_verified):
        return None
    now=utcnow()
    db.execute(delete(PortalAccountMailEvent).where(PortalAccountMailEvent.created_at<now-timedelta(days=2)))
    for duration,limit in ((timedelta(minutes=1),1),(timedelta(hours=1),3),(timedelta(days=1),6)):
        if db.scalar(select(func.count()).select_from(PortalAccountMailEvent).where(
            PortalAccountMailEvent.customer_id==user.id,PortalAccountMailEvent.created_at>now-duration))>=limit:
            return None
    if db.scalar(select(func.count()).select_from(PortalAccountMailEvent).where(PortalAccountMailEvent.created_at>now-timedelta(days=1)))>=200:
        return None
    code=f"{secrets.randbelow(100_000_000):08d}"
    nonce=secrets.token_urlsafe(18)
    row=db.get(PortalAccountChallenge,(user.id,purpose))
    if row is None:
        row=PortalAccountChallenge(customer_id=user.id,purpose=purpose)
        db.add(row)
    row.email=user.email
    row.nonce=nonce
    row.digest=digest(user.id,purpose,user.email,nonce,code)
    row.expires_at=now+timedelta(minutes=10)
    row.remaining=5
    db.add(PortalAccountMailEvent(customer_id=user.id,created_at=now))
    return (user.email,code)


def consume(db, user, purpose, code):
    """Bound to a single account, current mailbox and purpose; one-use under row lock."""
    if not ready() or not user.is_active or (purpose=="recover" and not user.email_verified):
        return False
    row=db.scalar(select(PortalAccountChallenge).where(
        PortalAccountChallenge.customer_id==user.id,PortalAccountChallenge.purpose==purpose).with_for_update())
    if row is None or row.email!=user.email or row.expires_at<=utcnow() or row.remaining<=0:
        return False
    if not re.fullmatch(r"[0-9]{8}",code) or not hmac.compare_digest(row.digest,digest(user.id,purpose,row.email,row.nonce,code)):
        row.remaining-=1
        return False
    db.delete(row)
    return True


def send_code(email, purpose, code):
    """Send only to the server-selected stored address, never from a form."""
    if not ready():
        return False
    try:
        msg=EmailMessage()
        msg["From"]=os.environ["OMNI_ACCOUNT_SMTP_FROM"]
        msg["To"]=email
        msg["Subject"]="OmniFactory · "+("Подтверждение email" if purpose=="verify" else "Восстановление доступа")
        msg.set_content(f"Одноразовый код: {code}. Действует 10 минут. Не передавайте его другим. "
                        "Если вы не запрашивали код, проигнорируйте письмо.")
        port=int(os.getenv("OMNI_ACCOUNT_SMTP_PORT","465"))
        with smtplib.SMTP_SSL(os.environ["OMNI_ACCOUNT_SMTP_HOST"],port,timeout=8,context=ssl.create_default_context()) as client:
            client.login(os.environ["OMNI_ACCOUNT_SMTP_USER"],os.environ["OMNI_ACCOUNT_SMTP_PASSWORD"])
            client.send_message(msg)
        return True
    except (OSError,smtplib.SMTPException,ValueError):
        return False
