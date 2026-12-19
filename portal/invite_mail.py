"""Optional encrypted email delivery for operator-generated invitations."""
import os
import smtplib
import ssl
from email.message import EmailMessage


def ready() -> bool:
    return all(os.getenv("OMNI_INVITE_SMTP_" + key) for key in ("HOST", "USER", "PASSWORD", "FROM"))


def send_invite(email: str, login: str, link: str) -> bool:
    if not ready():
        return False
    msg = EmailMessage()
    msg["From"] = os.environ["OMNI_INVITE_SMTP_FROM"]
    msg["To"] = email
    msg["Subject"] = "Приглашение в OmniFactory"
    msg.set_content(f"Вам создано приглашение в OmniFactory. Логин: {login}.\n"
                    "Задайте пароль по одноразовой ссылке. Она действует 24 часа.\n\n" + link)
    try:
        port = int(os.getenv("OMNI_INVITE_SMTP_PORT", "465"))
        with smtplib.SMTP_SSL(os.environ["OMNI_INVITE_SMTP_HOST"], port, timeout=8,
                              context=ssl.create_default_context()) as client:
            client.login(os.environ["OMNI_INVITE_SMTP_USER"], os.environ["OMNI_INVITE_SMTP_PASSWORD"])
            client.send_message(msg)
    except (OSError, smtplib.SMTPException, ValueError):
        return False
    return True
