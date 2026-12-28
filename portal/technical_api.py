"""OmniFactory independent technical users; distinct from human/Telegram credentials."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import UTC, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response, Security
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import func, select

from portal.db import session_factory
from portal.models import (
    BuilderProject,
    ClientProject,
    Customer,
    Organization,
    PortalTechnicalAccount,
    PublicArticleRevision,
    PublicPageRevision,
    utcnow,
)
from portal.nexus import is_nexus_owner
from portal.platform_roles import PlatformRoleEvent, config_ids
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator

router=APIRouter(tags=["Technical accounts v1"])
BASE="/api/tech/v1"
CENTER="/admin/roles/technical"
SCOPES={"status:read":"Состояние и общие показатели","content:read":"Опубликованные страницы и статьи",
        "projects:read":"Сводные показатели проектов",
        "bots:registry":"Боты: реестр, доступные возможности и состояние",
        "bots:metrics":"Боты: агрегированные показатели и диагностика",
        "bots:configuration":"Боты: опубликованные сценарии, контент и каналы",
        "bots:commerce":"Боты: выбранные тарифы и готовность оплаты (только чтение)"}
bearer=HTTPBearer(auto_error=False,scheme_name="OmniTechnicalBearer",bearerFormat="omnitech")


class Status(BaseModel):
    version: str
    product: str
    status: str
    organizations: int
    accounts: int
    verified: int


class PublishedItem(BaseModel):
    key: str
    title: str
    summary: str
    published_at: str


class Content(BaseModel):
    version: str
    articles: list[PublishedItem]
    pages: list[PublishedItem]


class Projects(BaseModel):
    version: str
    client_projects: int
    builder_projects: int


def mint(identifier):
    raw="omnitech_"+identifier+"."+secrets.token_urlsafe(32)
    return raw,hashlib.sha256(raw.encode()).hexdigest()


def permit(scope):
    def authorize(request: Request, credential: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)]):
        secure_request(request)
        if credential is None or not re.fullmatch(r"omnitech_[a-f0-9]{16}\.[A-Za-z0-9_-]{43}",credential.credentials):
            raise HTTPException(401,"Technical key required",headers={"WWW-Authenticate":"Bearer"})
        token=credential.credentials
        identifier=token[9:].split(".",1)[0]
        now=utcnow()
        minute=int(now.replace(tzinfo=UTC).timestamp())//60
        with session_factory()() as db:
            row=db.scalar(select(PortalTechnicalAccount).where(PortalTechnicalAccount.id==identifier).with_for_update())
            if not row or row.revoked or row.expires_at<=now or not hmac.compare_digest(row.digest,hashlib.sha256(token.encode()).hexdigest()):
                raise HTTPException(401,"Invalid technical key",headers={"WWW-Authenticate":"Bearer"})
            if scope not in row.scopes.split(","):
                raise HTTPException(403,"Scope not granted")
            if row.rate_minute!=minute:
                row.rate_minute=minute
                row.rate_hits=0
            if row.rate_hits>=120:
                raise HTTPException(429,"Technical API rate limit")
            row.rate_hits+=1
            row.last_used=now
            db.commit()
        return identifier
    return authorize


def count(db,model):
    return db.scalar(select(func.count()).select_from(model)) or 0


@router.get(BASE+"/status",response_model=Status,dependencies=[Depends(permit("status:read"))])
def technical_status(response: Response):
    response.headers["Cache-Control"]="no-store"
    response.headers["Vary"]="Authorization"
    with session_factory()() as db:
        return Status(version="1",product="omnifactory",status="ok",
                      organizations=count(db,Organization),accounts=count(db,Customer),
                      verified=db.scalar(select(func.count()).select_from(Customer).where(Customer.email_verified.is_(True))) or 0)


@router.get(BASE+"/content",response_model=Content,dependencies=[Depends(permit("content:read"))])
def technical_content(response: Response):
    response.headers["Cache-Control"]="no-store"
    response.headers["Vary"]="Authorization"
    with session_factory()() as db:
        articles=db.scalars(select(PublicArticleRevision).where(PublicArticleRevision.published_at.is_not(None),
            PublicArticleRevision.published_title.is_not(None)).order_by(PublicArticleRevision.published_at.desc()).limit(100))
        pages=db.scalars(select(PublicPageRevision).where(PublicPageRevision.published_at.is_not(None),
            PublicPageRevision.published_title.is_not(None)).order_by(PublicPageRevision.published_at.desc()).limit(100))
        return Content(version="1",articles=[PublishedItem(key=r.slug,title=r.published_title,summary=r.published_excerpt or "",
            published_at=r.published_at.isoformat()) for r in articles],pages=[PublishedItem(key=r.page_key,title=r.published_title,
            summary=r.published_summary or "",published_at=r.published_at.isoformat()) for r in pages])


@router.get(BASE+"/projects",response_model=Projects,dependencies=[Depends(permit("projects:read"))])
def technical_projects(response: Response):
    response.headers["Cache-Control"]="no-store"
    response.headers["Vary"]="Authorization"
    with session_factory()() as db:
        return Projects(version="1",client_projects=count(db,ClientProject),builder_projects=count(db,BuilderProject))


@router.get(BASE+"/openapi.json",include_in_schema=False)
def technical_openapi():
    routes=[route for route in router.routes if getattr(route,"path","") in {BASE+"/status",BASE+"/content",BASE+"/projects"}]
    document=get_openapi(title="OmniFactory Technical API",version="1.0",routes=routes,
                         description="Read-only service accounts with independent keys, bounded scopes and expirations. No personal customer data.")
    return JSONResponse(document,headers={"Cache-Control":"no-store"})


def operator(request,db):
    secure_request(request)
    user=current_customer(request,db)
    if is_nexus_owner(user):
        return user
    user=require_operator(request,db)
    if user.id.lower() not in config_ids("role_admin"):
        raise HTTPException(403,"Технические аккаунты создаёт администратор доступа")
    return user


def display(request,db,user,created=None):
    rows=db.scalars(select(PortalTechnicalAccount).order_by(PortalTechnicalAccount.created_at.desc()).limit(200)).all()
    # Never render the digest; give the template an explicit DTO.
    accounts=[{"id":r.id,"name":r.name,"scopes":r.scopes,"expires":r.expires_at,"revoked":r.revoked,
               "last_used":r.last_used} for r in rows]
    return form_page(request,"admin_technical_api.html",user=user,accounts=accounts,scopes=SCOPES,created=created,now=utcnow())


@router.get(CENTER,response_class=HTMLResponse,include_in_schema=False)
def technical_center(request: Request):
    with session_factory()() as db:
        return display(request,db,operator(request,db))


@router.post(CENTER,include_in_schema=False)
def change_technical(request: Request, csrf_token: str=Form(""), action: str=Form(""),
                     name: str=Form(""), scopes: Annotated[list[str] | None, Form()] = None, days: int=Form(30),
                     identifier: str=Form("",alias="id"), confirm: str=Form("")):
    verify_csrf(request,csrf_token)
    with session_factory()() as db:
        actor=operator(request,db)
        if confirm!="1":
            raise HTTPException(400)
        created=None
        now=utcnow()
        if action=="create":
            name=name.strip()
            selected=sorted(set(scopes or []))
            if not 3<=len(name)<=64 or not selected or not set(selected)<=set(SCOPES) or not 1<=days<=90:
                raise HTTPException(422,"Проверьте название, права и срок")
            if db.scalar(select(func.count()).select_from(PortalTechnicalAccount).where(
                PortalTechnicalAccount.revoked.is_(False),PortalTechnicalAccount.expires_at>now))>=50:
                raise HTTPException(409,"Достигнут лимит технических аккаунтов")
            identifier=secrets.token_hex(8)
            created,digest=mint(identifier)
            db.add(PortalTechnicalAccount(id=identifier,name=name,digest=digest,scopes=",".join(selected),
                                         expires_at=now+timedelta(days=days),revoked=False,created_at=now,rate_minute=0,rate_hits=0))
        elif action in {"rotate","revoke"}:
            row=db.scalar(select(PortalTechnicalAccount).where(PortalTechnicalAccount.id==identifier).with_for_update())
            if not row or row.revoked:
                raise HTTPException(404)
            if action=="revoke":
                row.revoked=True
            else:
                if row.expires_at<=now:
                    raise HTTPException(409,"Срок ключа истёк")
                created,row.digest=mint(identifier)
        else:
            raise HTTPException(400)
        db.add(PlatformRoleEvent(actor_id=actor.id,subject=identifier,action="technical-"+action,role=""))
        db.commit()
        if created:
            return display(request,db,actor,created)
    return RedirectResponse(CENTER,status_code=303,headers={"Cache-Control":"no-store"})
