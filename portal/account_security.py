"""Client account security center: password rotation and session revocation.

Authenticated actions require a DB-backed session and CSRF. Recovery uses only verified email.
Passwords and codes are never logged or returned.
"""
from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import delete, func, or_, select

from portal import account_recovery
from portal.control_mobile import invalidate_all as invalidate_mobile_access
from portal.db import session_factory
from portal.models import (
    Customer,
    CustomerSettings,
    PortalAccountChallenge,
    PortalAccountDataRequest,
    PortalSession,
    utcnow,
)
from portal.nexus import is_nexus_owner
from portal.platform_roles import PlatformRoleEvent, config_ids
from portal.routes import current_customer, form_page
from portal.security import (
    SESSION_COOKIE,
    hash_password,
    new_session,
    password_matches,
    secure_request,
    set_auth_cookie,
    token_hash,
    verify_csrf,
)
from portal.support_admin import require_operator

router = APIRouter(prefix="/account/security", tags=["Client Account Security"])


def sessions_for_user(db, customer_id: str):
    return db.scalars(select(PortalSession).where(
        PortalSession.customer_id == customer_id,
        PortalSession.expires_at > utcnow(),
    ).order_by(PortalSession.created_at.desc()).limit(50)).all()


def security_page(request: Request, notice: str | None = None):
    secure_request(request)
    with session_factory()() as db:
        user = current_customer(request, db)
        if user is None:
            return RedirectResponse("/account/login", status_code=303)
        sessions = sessions_for_user(db, user.id)
        invalidate_mobile_access(db, user.id)
        current = token_hash(request.cookies.get(SESSION_COOKIE, ""))
        return form_page(
            request, "account_security.html",
            user=user, settings=db.get(CustomerSettings, user.id),
            sessions=sessions, current_session_hash=current,
            changed=notice == "password", revoked=notice == "sessions",
            mail_ready=account_recovery.ready(), identity_notice=notice,
            data_request=db.get(PortalAccountDataRequest,user.id),
        )


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
def show_security(request: Request):
    notice = request.query_params.get("updated")
    return security_page(request, notice)


@router.post("/password")
def change_password(
    request: Request,
    csrf_token: str = Form(""),
    current_password: str = Form(""),
    new_password: str = Form(""),
    repeat_password: str = Form(""),
):
    secure_request(request)
    verify_csrf(request, csrf_token)
    if not 12 <= len(new_password) <= 128 or new_password != repeat_password:
        raise HTTPException(422, "Новый пароль: 12–128 символов, повтор должен совпадать")
    if len(current_password) > 128:
        raise HTTPException(422, "Некорректный текущий пароль")
    with session_factory()() as db:
        user = current_customer(request, db)
        if user is None:
            return RedirectResponse("/account/login", status_code=303)
        if not password_matches(user.password_hash, current_password):
            # Avoid rendering submitted passwords back into the page.
            raise HTTPException(403, "Текущий пароль указан неверно")
        if password_matches(user.password_hash, new_password):
            raise HTTPException(422, "Новый пароль должен отличаться от предыдущего")
        user.password_hash = hash_password(new_password)
        # Revoke every old token (including other devices) and establish a new
        # login bound to this same user. Never reuse an old token after rotation.
        invalidate_mobile_access(db, user.id)
        db.execute(delete(PortalSession).where(PortalSession.customer_id == user.id))
        db.execute(delete(PortalAccountChallenge).where(PortalAccountChallenge.customer_id==user.id))
        raw, hashed, expires = new_session()
        db.add(PortalSession(token_hash=hashed, customer_id=user.id, expires_at=expires))
        db.commit()
    response = RedirectResponse("/account/security?updated=password", status_code=303)
    set_auth_cookie(response, request, raw)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/revoke-others")
def revoke_other_sessions(request: Request, csrf_token: str = Form(""),
                          password: str = Form("")):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = current_customer(request, db)
        if user is None:
            return RedirectResponse("/account/login", status_code=303)
        if not password_matches(user.password_hash, password):
            raise HTTPException(403, "Подтвердите действие текущим паролем")
        invalidate_mobile_access(db, user.id)
        current = token_hash(request.cookies.get(SESSION_COOKIE, ""))
        db.execute(delete(PortalSession).where(
            PortalSession.customer_id == user.id,
            PortalSession.token_hash != current,
        ))
        db.commit()
    response = RedirectResponse("/account/security?updated=sessions", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/logout-all")
def logout_all_sessions(request: Request, csrf_token: str = Form(""),
                        password: str = Form("")):
    secure_request(request)
    verify_csrf(request, csrf_token)
    with session_factory()() as db:
        user = current_customer(request, db)
        if user is None:
            return RedirectResponse("/account/login", status_code=303)
        if not password_matches(user.password_hash, password):
            raise HTTPException(403, "Подтвердите действие текущим паролем")
        invalidate_mobile_access(db, user.id)
        db.execute(delete(PortalSession).where(PortalSession.customer_id == user.id))
        db.commit()
    response = RedirectResponse("/account/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.headers["Cache-Control"] = "no-store"
    return response


def identity_redirect(notice):
    return RedirectResponse("/account/security?updated="+notice,status_code=303,headers={"Cache-Control":"no-store"})


@router.post("/email")
def email_action(request: Request, csrf_token: str=Form(""), action: str=Form(""),
                 password: str=Form(""), code: str=Form("")):
    secure_request(request)
    verify_csrf(request,csrf_token)
    if not account_recovery.ready():
        return identity_redirect("mail_disabled")
    with session_factory()() as db:
        viewer=current_customer(request,db)
        if viewer is None:
            return RedirectResponse("/account/login",status_code=303)
        user=db.scalar(select(Customer).where(Customer.id==viewer.id).with_for_update())
        if not user or not user.is_active:
            raise HTTPException(403)
        if action=="request":
            if len(password)>128 or not password_matches(user.password_hash,password):
                raise HTTPException(403,"Подтвердите текущий пароль")
            delivery=account_recovery.issue(db,user,"verify")
            db.commit()
        elif action=="verify":
            verified=account_recovery.consume(db,user,"verify",code)
            if verified:
                user.email_verified=True
            db.commit()
            return identity_redirect("verified" if verified else "wrong")
        else:
            raise HTTPException(400)
    if delivery:
        sent=account_recovery.send_code(delivery[0],"verify",delivery[1])
        return identity_redirect("code" if sent else "mail_failed")
    return identity_redirect("limit")


@router.get("/recover",response_class=HTMLResponse)
def recovery_form(request: Request):
    secure_request(request)
    return form_page(request,"account_recovery.html",mail_ready=account_recovery.ready(),
                     notice=request.query_params.get("result"))


@router.post("/recover")
def recover_account(request: Request, csrf_token: str=Form(""), action: str=Form(""),
                    login: str=Form(""), code: str=Form(""), password: str=Form(""), repeat: str=Form("")):
    secure_request(request)
    verify_csrf(request,csrf_token)
    lang=request.query_params.get("lang","ru")
    lang=lang if lang in {"ru","uk","en"} else "ru"
    def done(result):
        return RedirectResponse(f"/account/security/recover?lang={lang}&result={result}",status_code=303,
                                headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})
    if not account_recovery.ready():
        return done("disabled")
    name=login.strip().lower()[:254]
    if action=="reset" and (not 12<=len(password)<=128 or password!=repeat):
        return done("wrong")
    with session_factory()() as db:
        user=db.scalar(select(Customer).where(or_(Customer.email==name,Customer.username==name)).with_for_update())
        if action=="request":
            delivery=account_recovery.issue(db,user,"recover") if user else None
            db.commit()
        elif action=="reset":
            verified=bool(user and account_recovery.consume(db,user,"recover",code))
            if verified:
                user.password_hash=hash_password(password)
                invalidate_mobile_access(db, user.id)
                db.execute(delete(PortalSession).where(PortalSession.customer_id==user.id))
                db.execute(delete(PortalAccountChallenge).where(PortalAccountChallenge.customer_id==user.id))
            db.commit()
            result=done("changed" if verified else "wrong")
            if verified:
                result.delete_cookie(SESSION_COOKIE,path="/")
            return result
        else:
            raise HTTPException(400)
    if delivery:
        account_recovery.send_code(delivery[0],"recover",delivery[1])
    # Identical result for missing, unverified, inactive, rate-limited or functioning accounts.
    return done("sent")


@router.post("/data")
def manage_own_data(request: Request, csrf_token: str=Form(""), action: str=Form(""),
                    password: str=Form(""), confirm: str=Form("")):
    secure_request(request)
    verify_csrf(request,csrf_token)
    with session_factory()() as db:
        user=current_customer(request,db)
        if user is None:
            return RedirectResponse("/account/login",status_code=303)
        if len(password)>128 or not password_matches(user.password_hash,password) or confirm!="1":
            raise HTTPException(403,"Подтвердите действие текущим паролем")
        if action=="export":
            settings=db.get(CustomerSettings,user.id)
            data={"format":"omnifactory-personal-profile-v1","account":{"id":user.id,"username":user.username,
                  "email":user.email,"email_verified":user.email_verified,"display_name":user.display_name,
                  "created_at":user.created_at.isoformat()},"settings":{"language":settings.language,
                  "timezone":settings.timezone,"marketing_opt_in":settings.marketing_opt_in} if settings else {}}
            return JSONResponse(data,headers={"Content-Disposition":'attachment; filename="OmniFactory-my-profile.json"',
                                              "Cache-Control":"no-store"})
        if action not in {"request","cancel"}:
            raise HTTPException(400)
        row=db.get(PortalAccountDataRequest,user.id)
        if action=="request":
            if row is None:
                db.add(PortalAccountDataRequest(customer_id=user.id,status="pending",updated_at=utcnow()))
            elif row.status=="cancelled":
                row.status="pending"
                row.updated_at=utcnow()
        elif row and row.status in {"pending","reviewed"}:
            row.status="cancelled"
            row.updated_at=utcnow()
        db.commit()
    return identity_redirect("data_requested" if action=="request" else "data_cancelled")


def identity_operator(request,db):
    secure_request(request)
    user=current_customer(request,db)
    if is_nexus_owner(user):
        return user
    user=require_operator(request,db)
    if user.id.lower() not in config_ids("role_admin"):
        raise HTTPException(403)
    return user


@router.get("/operations",response_class=HTMLResponse,include_in_schema=False)
def identity_operations(request: Request):
    secure_request(request)
    with session_factory()() as db:
        user=identity_operator(request,db)
        total=db.scalar(select(func.count()).select_from(Customer))
        verified=db.scalar(select(func.count()).select_from(Customer).where(Customer.email_verified.is_(True)))
        entries=db.execute(select(PortalAccountDataRequest.customer_id,PortalAccountDataRequest.status,
                           PortalAccountDataRequest.updated_at,Customer.username).join(
                           Customer,Customer.id==PortalAccountDataRequest.customer_id).where(
                           PortalAccountDataRequest.status.in_(("pending","reviewed"))).order_by(
                           PortalAccountDataRequest.updated_at).limit(100)).all()
        return form_page(request,"account_security_operations.html",user=user,total=total,verified=verified,
                         entries=entries,mail_ready=account_recovery.ready())


@router.post("/operations/review",include_in_schema=False)
def identity_review(request: Request, csrf_token: str=Form(""), customer_id: str=Form(""), confirm: str=Form("")):
    secure_request(request)
    verify_csrf(request,csrf_token)
    with session_factory()() as db:
        user=identity_operator(request,db)
        row=db.scalar(select(PortalAccountDataRequest).where(PortalAccountDataRequest.customer_id==customer_id).with_for_update())
        if confirm!="1" or not row or row.status!="pending":
            raise HTTPException(409,"Запрос уже изменился")
        row.status="reviewed"
        row.updated_at=utcnow()
        db.add(PlatformRoleEvent(actor_id=user.id,subject=customer_id,action="account-data-review",role=""))
        db.commit()
    return RedirectResponse("/account/security/operations",status_code=303,headers={"Cache-Control":"no-store"})
