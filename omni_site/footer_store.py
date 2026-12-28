"""Public footer directory managed by OmniFactory CMS; fixed visual identity unchanged."""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from markupsafe import Markup, escape
from sqlalchemy import Boolean, Integer, String, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base, session_factory

GROUPS = {
    "contact": "Обратная связь", "social": "Социальные сети", "information": "Информация",
    "account": "Личный кабинет", "support": "Служба поддержки", "legal": "Правовая информация",
}
DEFAULTS = [
    ("contact","Обсудить проект","/studio#contact",10,True),
    ("contact","Телефон","",20,False),("contact","Электронная почта","",30,False),
    ("social","Facebook","",10,False),("social","Instagram","",20,False),
    ("social","Telegram","",30,False),("social","YouTube","",40,False),
    ("social","GitHub","https://github.com/BondarevEugene",50,True),
    ("information","Облачные интеграции","/cloud-integrations",10,True),
    ("information","Процесс работы","/trust/process",20,True),
    ("information","Numerology","https://numerologyportal-production.up.railway.app/",30,True),
    ("information","API ботов · документация","/admin/bots/api",40,True),
    ("account","Личный кабинет","/account",10,True),("account","Войти","/account/login",20,True),
    ("account","Регистрация","/account/register",30,True),("account","Безопасность и данные","/account/security",40,True),
    ("support","Обращения в поддержку","/account/tickets",10,True),
    ("support","Восстановление пароля","/account/security/recover",20,True),
    ("legal","Политика конфиденциальности","",10,False),("legal","Условия использования","",20,False),
    ("legal","Оплата и возврат","",30,False),
]


class PortalFooterLink(Base):
    __tablename__ = "portal_footer_links"
    id: Mapped[int] = mapped_column(Integer,primary_key=True,autoincrement=True)
    section: Mapped[str] = mapped_column(String(24),nullable=False)
    label: Mapped[str] = mapped_column(String(64),nullable=False)
    href: Mapped[str] = mapped_column(String(350),nullable=False)
    position: Mapped[int] = mapped_column(Integer,nullable=False)
    visible: Mapped[bool] = mapped_column(Boolean,nullable=False)


def valid_href(raw):
    if not isinstance(raw,str) or not raw or len(raw)>350 or re.search(r"[\s\\\x00-\x1f\x7f]",raw):
        return False
    try:
        parsed=urlsplit(raw)
    except ValueError:
        return False
    if raw.startswith("/") and not raw.startswith("//"):
        return not re.match(r"/(?:%2[fF]|%5[cC])",raw) and not any(piece==".." for piece in parsed.path.split("/"))
    if raw.startswith("mailto:"):
        return bool(re.fullmatch(r"mailto:[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",raw))
    if raw.startswith("tel:"):
        return bool(re.fullmatch(r"tel:\+[0-9]{7,15}",raw))
    return parsed.scheme=="https" and bool(parsed.hostname) and not parsed.username and not parsed.password


def public_directory(include_stylesheet=True):
    groups={key:[] for key in GROUPS}
    try:
        with session_factory()() as db:
            for row in db.scalars(select(PortalFooterLink).where(PortalFooterLink.visible.is_(True))
                                  .order_by(PortalFooterLink.position,PortalFooterLink.id).limit(100)):
                if row.section in GROUPS and valid_href(row.href):
                    groups[row.section].append((row.label,row.href))
    except (SQLAlchemyError,RuntimeError):
        # Keep essential navigation available if CMS storage is unavailable.
        groups["information"].append(("API ботов · документация", "/admin/bots/api"))
    # Keep one fixed path to the legal center unless a visible CMS row already provides it.
    if not any(href == "/legal" for links in groups.values() for _, href in links):
        groups["legal"].insert(0, ("Правовой центр", "/legal"))
    # Explicit, escaped values only; no editable HTML or JavaScript.
    sections=[]
    for key,title in GROUPS.items():
        if groups[key]:
            links=Markup("").join(Markup('<a href="{}" rel="noreferrer">{}</a>').format(escape(href),escape(label))
                                    for label,href in groups[key])
            sections.append(Markup('<nav aria-label="{}"><h2>{}</h2>{}</nav>').format(escape(title),escape(title),links))
    stylesheet = Markup('<link rel="stylesheet" href="/studio-assets/footer_directory.css?v=1">') if include_stylesheet else Markup("")
    return stylesheet + Markup('<div class="omni-footer-directory">{}</div>').format(Markup("").join(sections))


def augment_home(source):
    return source.replace("<!--OMNI_FOOTER_DIRECTORY-->",str(public_directory(include_stylesheet=False)),1)
