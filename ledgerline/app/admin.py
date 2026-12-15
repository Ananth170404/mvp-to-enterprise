"""The tenant admin's page: people, sign-in and the audit log (guide Chapter 13).

Enterprise customers expect to run their own access without asking us:
  * who has access, with what role, signed in how and when
  * invite someone; change a role; deactivate someone, effective at once
  * "sign out everywhere" for a lost laptop
  * how their organisation signs in (SSO), read-only
  * export the audit log, as CSV or as a signed, verifiable file

Guard rails:
  * only admins, and only for their own tenant (row-level security still applies)
  * every change is in the audit log
  * an admin can't remove the last active admin, themselves included: the
    customer would be locked out of their own administration
  * when roles come from the company's sign-in (SSO groups), they're changed
    there, not here: a change here would be overwritten at the next sign-in
"""

import re
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import audit, audit_export, keys, sso
from app.auth import CurrentUser, current_user
from app.db import get_session
from app.models import AuditEvent, SsoConnection, SsoDomain, Tenant, User, UserSession, utcnow

router = APIRouter()
templates = None  # set by app.main (shared Jinja environment)
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def require_admin(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only your organisation's administrators can do this.")
    return user


def _back(message: str) -> RedirectResponse:
    from urllib.parse import quote_plus

    return RedirectResponse(f"/admin?message={quote_plus(message)}", status_code=303)


def _member(session: Session, admin: CurrentUser, user_id: str) -> User:
    member = session.get(User, user_id)
    if member is None or member.tenant_id != admin.tenant_id:
        raise HTTPException(status_code=404)
    return member


def _active_admins(session: Session, tenant_id: str) -> int:
    return session.scalar(select(func.count()).select_from(User).where(
        User.tenant_id == tenant_id, User.role == "admin", User.disabled_at.is_(None)))


def _connection(session: Session, tenant_id: str) -> SsoConnection | None:
    return session.scalar(select(SsoConnection).where(SsoConnection.tenant_id == tenant_id))


@router.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request, admin: CurrentUser = Depends(require_admin), session: Session = Depends(get_session)):
    members = session.scalars(select(User).where(User.tenant_id == admin.tenant_id).order_by(User.email)).all()
    sessions = {}
    for user_id, method, last_seen in session.execute(
            select(UserSession.user_id, UserSession.method, UserSession.last_seen_at)
            .where(UserSession.user_id.in_([m.id for m in members]))):
        sessions.setdefault(user_id, []).append((method, last_seen))
    conn = _connection(session, admin.tenant_id)
    domains = session.scalars(select(SsoDomain).where(SsoDomain.tenant_id == admin.tenant_id)).all() if conn else []
    recent = session.scalars(
        select(AuditEvent).where(AuditEvent.tenant_id == admin.tenant_id,
                                 AuditEvent.entity.in_(["user", "sso_connection", "sso_domain", "tenant"]))
        .order_by(AuditEvent.created_at.desc()).limit(15)).all()
    names = {m.id: m.email for m in members}
    today = utcnow().date()
    return templates.TemplateResponse(request, "admin.html", {
        "user": admin, "tenant": session.get(Tenant, admin.tenant_id), "members": members, "sessions": sessions,
        "conn": conn, "domains": domains, "roles": sso.ROLES, "recent": recent, "names": names,
        "roles_managed": bool(conn and conn.role_claim), "start": today - timedelta(days=30), "end": today,
        "message": request.query_params.get("message")})


@router.post("/admin/users")
def invite(email: str = Form(...), name: str = Form(""), role: str = Form("clerk"),
           admin: CurrentUser = Depends(require_admin), session: Session = Depends(get_session)):
    email = email.strip().lower()
    if not EMAIL.match(email) or role not in sso.ROLES:
        return _back("Enter a valid email address and role.")
    if session.scalar(select(User).where(User.email == email)):
        return _back(f"{email} already has a Ledgerline account.")
    member = User(tenant_id=admin.tenant_id, email=email, name=name.strip() or email, role=role)
    session.add(member)
    session.flush()
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="user", entity_id=member.id,
                 action="user_invited", after={"email": email, "role": role})
    session.commit()
    return _back(f"Invited {email} as {role}. They can sign in now.")


@router.post("/admin/users/{user_id}/role")
def change_role(user_id: str, role: str = Form(...), admin: CurrentUser = Depends(require_admin),
                session: Session = Depends(get_session)):
    member = _member(session, admin, user_id)
    conn = _connection(session, admin.tenant_id)
    if conn and conn.role_claim:
        return _back("Roles come from your company's sign-in groups. Change them there.")
    if role not in sso.ROLES:
        raise HTTPException(status_code=400)
    if member.role == "admin" and role != "admin" and _active_admins(session, admin.tenant_id) <= 1:
        return _back("That's your organisation's last administrator. Make someone else an admin first.")
    before = member.role
    member.role = role
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="user", entity_id=member.id,
                 action="role_changed", before={"role": before}, after={"role": role})
    session.commit()
    return _back(f"{member.email} is now {role}.")


@router.post("/admin/users/{user_id}/deactivate")
def deactivate(user_id: str, admin: CurrentUser = Depends(require_admin), session: Session = Depends(get_session)):
    member = _member(session, admin, user_id)
    if member.id == admin.id:
        return _back("You can't deactivate yourself.")
    if member.role == "admin" and _active_admins(session, admin.tenant_id) <= 1:
        return _back("That's your organisation's last administrator.")
    member.disabled_at = utcnow()
    ended = sso.revoke_sessions(session, admin.tenant_id, user_id=member.id)
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="user", entity_id=member.id,
                 action="user_deactivated", after={"sessions_ended": ended})
    session.commit()
    return _back(f"Deactivated {member.email}; ended {ended} session(s).")


@router.post("/admin/users/{user_id}/reactivate")
def reactivate(user_id: str, admin: CurrentUser = Depends(require_admin), session: Session = Depends(get_session)):
    member = _member(session, admin, user_id)
    member.disabled_at = None
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="user", entity_id=member.id,
                 action="user_reactivated")
    session.commit()
    return _back(f"Reactivated {member.email}.")


@router.post("/admin/users/{user_id}/sign-out")
def sign_out_everywhere(user_id: str, admin: CurrentUser = Depends(require_admin),
                        session: Session = Depends(get_session)):
    member = _member(session, admin, user_id)
    ended = sso.revoke_sessions(session, admin.tenant_id, user_id=member.id)
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="user", entity_id=member.id,
                 action="sessions_ended", after={"sessions_ended": ended})
    session.commit()
    if member.id == admin.id:
        return RedirectResponse("/login", status_code=303)
    return _back(f"Signed {member.email} out of {ended} session(s).")


@router.get("/admin/audit/export")
def export_audit(start: date, end: date, format: str = "csv", admin: CurrentUser = Depends(require_admin),
                 session: Session = Depends(get_session)):
    if end < start or (end - start).days > 366:
        raise HTTPException(status_code=400, detail="Choose up to a year, with the start before the end.")
    tenant = session.get(Tenant, admin.tenant_id)
    rows = list(audit_export.events(session, admin.tenant_id, start, end))
    # Exporting the audit log is itself audited (after reading, so it isn't in this file).
    audit.record(session, tenant_id=admin.tenant_id, actor_id=admin.id, entity="tenant", entity_id=admin.tenant_id,
                 action="audit_exported", after={"from": start.isoformat(), "to": end.isoformat(),
                                                 "format": format, "events": len(rows)})
    session.commit()
    name = f"ledgerline-audit-{start}-to-{end}"
    if format == "jsonl":
        body = audit_export.to_signed_jsonl(iter(rows), tenant=tenant, start=start, end=end, exported_by=admin.id)
        return PlainTextResponse(body, media_type="application/x-ndjson",
                                 headers={"Content-Disposition": f'attachment; filename="{name}.jsonl"'})
    return PlainTextResponse(audit_export.to_csv(iter(rows)), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@router.get("/.well-known/ledgerline-signing-key", include_in_schema=False)
def signing_key():
    """Public: anyone can check a file Ledgerline signed (scripts/verify_audit_export.py)."""
    return JSONResponse({"algorithm": "Ed25519", "key_id": keys.key_id(), "public_key": keys.public_key_b64()})
