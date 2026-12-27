"""Central CMS control of supplemental footer navigation."""
from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select

from omni_site.footer_store import GROUPS, PortalFooterLink, valid_href
from portal.db import session_factory
from portal.nexus import is_nexus_owner
from portal.platform_roles import PlatformRoleEvent, config_ids
from portal.routes import current_customer, form_page
from portal.security import secure_request, verify_csrf
from portal.support_admin import require_operator

router=APIRouter(prefix="/admin/footer",include_in_schema=False)


def owner(request,db):
    secure_request(request)
    actor=current_customer(request,db)
    if is_nexus_owner(actor):
        return actor
    actor=require_operator(request,db)
    if actor.id.lower() not in config_ids("role_admin"):
        raise HTTPException(403)
    return actor


def display(request,db,actor,error=None):
    rows=db.scalars(select(PortalFooterLink).order_by(PortalFooterLink.section,PortalFooterLink.position,PortalFooterLink.id)).all()
    response=form_page(request,"admin_footer.html",user=actor,links=rows,groups=GROUPS,error=error)
    if error:
        response.status_code=400
    return response


@router.get("",response_class=HTMLResponse)
def footer_page(request: Request):
    with session_factory()() as db:
        return display(request,db,owner(request,db))


@router.post("")
def footer_edit(request: Request,csrf_token: str=Form(""),action: str=Form(""),
                rid: int=Form(0,alias="id"),section: str=Form(""),label: str=Form(""),
                href: str=Form(""),position: int=Form(50),visible: str=Form(""),confirm: str=Form("")):
    verify_csrf(request,csrf_token)
    with session_factory()() as db:
        actor=owner(request,db)
        if confirm!="1":
            return display(request,db,actor,"Подтверди действие")
        if action=="save":
            label,href=label.strip(),href.strip()
            shown=visible=="1"
            if section not in GROUPS or not 2<=len(label)<=64 or not 0<=position<=999 or (not href and shown) or (href and not valid_href(href)):
                return display(request,db,actor,"Проверь название, группу и адрес. Пустой адрес можно сохранить только скрытым.")
            if rid:
                row=db.get(PortalFooterLink,rid)
                if not row:
                    raise HTTPException(404)
                row.section=section
                row.label=label
                row.href=href
                row.position=position
                row.visible=shown
            else:
                if db.scalar(select(func.count()).select_from(PortalFooterLink))>=100:
                    raise HTTPException(409,"Лимит 100 ссылок")
                row=PortalFooterLink(section=section,label=label,href=href,position=position,visible=shown)
                db.add(row)
                db.flush()
            rid=row.id
        elif action=="delete" and rid:
            row=db.get(PortalFooterLink,rid)
            if not row:
                raise HTTPException(404)
            db.delete(row)
        else:
            raise HTTPException(400)
        db.add(PlatformRoleEvent(actor_id=actor.id,subject=str(rid),action="footer-"+action,role=""))
        db.commit()
    return RedirectResponse("/admin/footer",status_code=303,headers={"Cache-Control":"no-store"})
