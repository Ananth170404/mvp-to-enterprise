"""Ledgerline v0 web app: upload → extract → review → approve.

Server-rendered HTML on purpose: one deployable, no separate frontend build,
which is the right amount of UI for testing the riskiest assumption.
"""

import base64
import hashlib
import logging
import secrets
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urlencode

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import exc as sa_exc
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import admin, audit, auth, checks, jobs, metering, queries, security, sso, workflow
from app.agent import runner as agent_runner
from app.auth import COOKIE, STATE_COOKIE, CurrentUser, LoginRequired, SignInFailed, current_user
from app.config import settings
from app.db import DatabaseUnavailable, engine, get_session, mark_unavailable
from app.models import AgentRun, AuditEvent, Document, Invoice, Tenant, User
from app.money import fmt, qty, to_minor
from app.observability import (
    configure_logging,
    fastapi_telemetry_config,
    request_context_middleware,
    setup_sentry,
    setup_telemetry,
)
from app.purchase_orders import POImportError, import_csv
from app.storage import document_key, storage

configure_logging(settings.log_format)
# Before the app is created, so errors during start-up are reported too.
setup_sentry(settings.sentry_dsn, environment=settings.app_env, release=settings.git_sha)

log = logging.getLogger("ledgerline")


setup_telemetry(engine, service_version=settings.git_sha, environment=settings.app_env)
app = FastAPI(
    title="Ledgerline", version="0.3.0", telemetry=fastapi_telemetry_config(),
    # Every POST must come from our own pages and carry the form's CSRF token (Chapter 8).
    dependencies=[Depends(security.csrf_protect)],
)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals["fmt"] = fmt
templates.env.globals["qty"] = qty
templates.env.globals["csrf_token"] = security.csrf_token

# The tenant admin's pages (Chapter 13), sharing these templates.
admin.templates = templates
app.include_router(admin.router)

# Recognise files by their content ("magic bytes"), never by the file name or
# the browser-supplied content type, both of which the uploader controls.
_SIGNATURES = [
    (b"%PDF-", "application/pdf", ".pdf"),
    (b"\x89PNG\r\n\x1a\n", "image/png", ".png"),
    (b"\xff\xd8\xff", "image/jpeg", ".jpg"),
]


def sniff(data: bytes) -> tuple[str, str] | None:
    for magic, mime, ext in _SIGNATURES:
        if data.startswith(magic):
            return mime, ext
    return None


UNGATED_PATHS = {"/livez", "/readyz"}


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


@app.middleware("http")
async def response_security_headers(request: Request, call_next):
    """Security headers on every response, errors included (app/security.py)."""
    response = await call_next(request)
    for name, value in security.security_headers(request).items():
        response.headers.setdefault(name, value)
    return response


@app.middleware("http")
async def site_password_gate(request: Request, call_next):
    """A shared password in front of a non-production deploy (HTTP Basic auth).

    The cheap version of "staging must not be public". It sits in front of
    everything except health checks, which the load balancer calls without it.
    Real sign-in (Chapter 7) works behind it; the gate stays on staging as a
    second lock, because staging runs unreleased code.
    """
    if settings.site_password and request.url.path not in UNGATED_PATHS:
        supplied = ""
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                supplied = base64.b64decode(header[6:]).decode().partition(":")[2]
            except (ValueError, UnicodeDecodeError):
                supplied = ""
        # compare_digest takes the same time whatever the input: no timing leaks.
        if not secrets.compare_digest(supplied.encode(), settings.site_password.encode()):
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="Ledgerline staging"'})
    return await call_next(request)


# Registered last, so it runs first (outermost): even a request rejected by the
# password gate gets a request ID and an access log line.
app.middleware("http")(request_context_middleware)


@app.exception_handler(LoginRequired)
def _login_redirect(request: Request, exc: LoginRequired):
    # Back to where they were going after signing in (GET pages only).
    target = request.url.path if request.method == "GET" else "/invoices"
    return RedirectResponse(f"/login?{urlencode({'next': target})}", status_code=303)


# A plan limit (Chapter 12). 402 Payment Required: not a fault, not "slow
# down" (429), but "this needs a different plan". Counted, so a trial that hits
# its cap is visible to whoever follows up on upgrades.
@app.exception_handler(metering.QuotaExceeded)
def _quota_exceeded(request: Request, exc: metering.QuotaExceeded):
    log.info("Upload refused: %s plan limit (%d used)", exc.plan.name, exc.used, extra={"event": "quota_exceeded"})
    return PlainTextResponse(str(exc), status_code=402)


@app.exception_handler(metering.FeatureNotInPlan)
def _feature_not_in_plan(request: Request, exc: metering.FeatureNotInPlan):
    return PlainTextResponse(str(exc), status_code=402)


@app.exception_handler(SignInFailed)
def _sign_in_failed(request: Request, exc: SignInFailed):
    return templates.TemplateResponse(request, "login.html", _login_context(request, error=str(exc)),
                                      status_code=exc.status)


# The database is unreachable, or every connection is busy: a temporary
# condition, so 503 with Retry-After (a load balancer or client can retry),
# one short log line instead of a traceback per request, and a few seconds of
# failing fast (app/db.py). Before this, a database outage was a 500 and a
# full traceback for every request, each after a 4 s wait (guide 11, drill A).
_RETRY_AFTER = {"Retry-After": "5"}
_BRIEFLY_DOWN = "Ledgerline is briefly unavailable. Please try again in a few seconds."


@app.exception_handler(DatabaseUnavailable)
def _database_unavailable(request: Request, exc: DatabaseUnavailable):
    return PlainTextResponse(_BRIEFLY_DOWN, status_code=503, headers=_RETRY_AFTER)


@app.exception_handler(sa_exc.OperationalError)
def _database_error(request: Request, exc: sa_exc.OperationalError):
    # Can't connect at all (the base OperationalError, or a dropped connection),
    # as opposed to a statement-level error such as a deadlock: only those trip
    # the fail-fast window.
    original = getattr(exc, "orig", None)
    if exc.connection_invalidated or type(original).__name__ == "OperationalError":
        mark_unavailable(str(original).splitlines()[0][:200] if original else type(exc).__name__)
    else:
        log.warning("Database error: %s", type(original).__name__, extra={"event": "db_error"})
    return PlainTextResponse(_BRIEFLY_DOWN, status_code=503, headers=_RETRY_AFTER)


@app.exception_handler(sa_exc.TimeoutError)
def _pool_exhausted(request: Request, exc: sa_exc.TimeoutError):
    log.warning("No database connection free within %ss (pool exhausted)", settings.db_pool_timeout,
                extra={"event": "db_pool_timeout"})
    return PlainTextResponse(_BRIEFLY_DOWN, status_code=503, headers=_RETRY_AFTER)


def get_invoice(session: Session, user: CurrentUser, invoice_id: str) -> Invoice:
    # Tenant isolation: every lookup filters by the user's tenant. Another
    # tenant's invoice is indistinguishable from one that doesn't exist (404).
    invoice = session.scalar(select(Invoice).where(Invoice.id == invoice_id, Invoice.tenant_id == user.tenant_id))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def snapshot(inv: Invoice) -> dict:
    return {
        "vendor_name": inv.vendor_name,
        "vendor_tax_id": inv.vendor_tax_id,
        "invoice_number": inv.invoice_number,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "po_number": inv.po_number,
        "subtotal_minor": inv.subtotal_minor,
        "tax_minor": inv.tax_minor,
        "total_minor": inv.total_minor,
    }


# ---------------------------------------------------------------- health & login


@app.get("/livez")
def livez():
    """Liveness: is this process able to answer at all?

    Deliberately checks nothing else. If it checked the database, a two-minute
    database blip would make the platform restart every healthy container,
    turning a small outage into a big one.
    """
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    """Readiness: should this instance receive traffic right now?

    Checks dependencies. A failing readiness check takes the instance out of
    the load balancer without killing it; it rejoins when the check passes.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        log.exception("Readiness check failed: database unreachable")
        return JSONResponse({"status": "unavailable", "database": "unreachable"}, status_code=503)
    return {"status": "ok", "database": "ok"}


@app.get("/_debug/error", include_in_schema=False)
def debug_error():
    """Fail on purpose, to test error reporting and alerts end to end.

    Not available in production; on staging it's behind the site password.
    """
    if settings.is_production:
        raise HTTPException(status_code=404)
    raise RuntimeError("Deliberate test error from /_debug/error")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/invoices", status_code=303)


# Session cookies: not readable by JavaScript (httponly), not sent on cross-site
# POSTs (samesite=lax, which is also what stops cross-site form submissions
# acting as the user), and only over HTTPS wherever the site is HTTPS.
def _cookie_args() -> dict:
    secure = settings.is_deployed or (settings.public_base_url or "").startswith("https://")
    return {"httponly": True, "samesite": "lax", "secure": secure}


def _login_context(request: Request, session: Session | None = None, error: str | None = None) -> dict:
    users = []
    if settings.dev_login and session is not None:
        users = session.scalars(select(User).order_by(User.tenant_id, User.role)).all()
    return {"users": users, "oidc": auth.oidc_enabled(), "dev_login": settings.dev_login, "error": error,
            "next": auth.safe_return_to(request.query_params.get("next"))}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, session: Session = Depends(get_session)):
    if not (settings.dev_login or auth.oidc_enabled()):
        raise HTTPException(status_code=501, detail="No sign-in method is configured.")
    return templates.TemplateResponse(request, "login.html", _login_context(request, session))


@app.post("/login")
def dev_login(request: Request, user_id: str = Form(...), next: str = Form("/invoices"),
              session: Session = Depends(get_session)):
    security.rate_limit(session, "signin", security.client_ip(request))
    user = session.get(User, user_id) if settings.dev_login else None
    if user is None:
        raise HTTPException(status_code=400)
    token = auth.create_session(session, user, "dev", request.headers.get("user-agent"))
    response = RedirectResponse(auth.safe_return_to(next), status_code=303)
    response.set_cookie(COOKIE, token, max_age=settings.session_hours * 3600, **_cookie_args())
    return response


@app.get("/auth/login")
def oidc_login(request: Request, next: str | None = None, email: str | None = None,
               session: Session = Depends(get_session)):
    security.rate_limit(session, "signin", security.client_ip(request))
    # "Sign in with your work email" (Chapter 13): a verified domain with its
    # own provider goes there; anything else to Ledgerline's own sign-in.
    connection = sso.connection_for_email(session, email) if email else None
    if connection is None and not auth.oidc_enabled():
        raise SignInFailed("There's no single sign-on set up for that email address.", status=404)
    url, state = auth.begin_login(session, request, next, connection, login_hint=email)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(STATE_COOKIE, state, max_age=600, **_cookie_args())
    return response


@app.get("/auth/callback")
def oidc_callback(request: Request, code: str | None = None, state: str | None = None,
                  error: str | None = None, session: Session = Depends(get_session)):
    security.rate_limit(session, "signin", security.client_ip(request))
    if error or not code:
        raise SignInFailed("Sign-in was cancelled or refused by the sign-in service.")
    user, return_to, id_token, method = auth.finish_login(session, request, code, state or "")
    token = auth.create_session(session, user, method, request.headers.get("user-agent"), id_token)
    response = RedirectResponse(return_to, status_code=303)
    response.set_cookie(COOKIE, token, max_age=settings.session_hours * 3600, **_cookie_args())
    response.delete_cookie(STATE_COOKIE)
    return response


@app.post("/logout")
def logout(request: Request, session: Session = Depends(get_session)):
    ended = auth.end_session(session, request.cookies.get(COOKIE))
    # Signed in through Ledgerline's provider: sign out there too, or the next
    # "Sign in" would let them straight back in without a password. Through a
    # customer's own provider (SSO), no: that would sign them out of every app
    # at their company. Their session with their company is theirs to end.
    target = (auth.logout_url(request, ended.id_token) if ended and ended.method == "oidc" else None) or "/login"
    response = RedirectResponse(target, status_code=303)
    response.delete_cookie(COOKIE)
    return response


# ---------------------------------------------------------------- invoices


@app.get("/invoices", response_class=HTMLResponse)
def list_invoices(
    request: Request,
    status: str | None = None,
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    invoices = session.scalars(queries.invoice_page(user.tenant_id, status)).all()
    counts = dict(session.execute(queries.status_counts(user.tenant_id)).all())
    # What they've used of their plan. (What it cost US, the LLM spend, is ours
    # to know: it's in app.cost_report, not on the customer's screen.)
    usage = metering.usage_for(session, session.get(Tenant, user.tenant_id))
    return templates.TemplateResponse(
        request,
        "invoices.html",
        {"user": user, "invoices": invoices, "counts": counts, "status": status, "usage": usage,
         "message": request.query_params.get("message")},
    )


@app.post("/invoices")
def upload_invoice(
    file: UploadFile = File(...),
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    security.rate_limit(session, "upload", user.id)
    tenant = session.get(Tenant, user.tenant_id)
    # A plain `def`, not `async def`: everything below blocks (database, file
    # storage, the queue), and FastAPI runs a plain def in a thread pool. In an
    # async def, one hung queue call froze the whole server, health checks
    # included (guide 11, drill B).
    data = file.file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="File too large")
    kind = sniff(data)
    if kind is None:
        raise HTTPException(status_code=415, detail="Only PDF, PNG and JPEG files are accepted")
    mime, ext = kind
    sha = hashlib.sha256(data).hexdigest()

    # Idempotent upload: the same file from the same tenant is the same invoice.
    existing = session.scalar(select(Document).where(Document.tenant_id == user.tenant_id, Document.sha256 == sha))
    if existing:
        invoice = session.scalar(select(Invoice).where(Invoice.document_id == existing.id))
        # Free, and metered anyway: how often customers send the same file
        # twice is what this check saves us (guide 12, cost levers).
        metering.record(session, tenant, "duplicate")
        session.commit()
        return RedirectResponse(f"/invoices/{invoice.id}?message=This+exact+file+was+already+uploaded", status_code=303)

    # Over the plan's limit? Checked after the duplicate check (a re-upload is
    # free, and answered even at the cap), and before storing anything: first
    # cheaply, then holding this tenant's meter lock until the commit, so two
    # uploads at once can't both take the last invoice of the month. (Checking
    # the second time *after* storing left refused uploads' files behind with
    # no record of them; Chapter 13's tenant deletion found five.)
    _refuse_if_over_quota(session, tenant, lock=False)
    _refuse_if_over_quota(session, tenant, lock=True)
    key = document_key(user.tenant_id, sha, ext)
    storage.put(key, data, mime)
    doc = Document(
        tenant_id=user.tenant_id, storage_key=key, sha256=sha, mime_type=mime,
        original_filename=(file.filename or "upload")[:500], size_bytes=len(data), uploaded_by=user.id,
    )
    session.add(doc)
    session.flush()
    invoice = Invoice(tenant_id=user.tenant_id, document_id=doc.id, status="uploaded", flags=[])
    session.add(invoice)
    session.flush()
    metering.record(session, tenant, "invoice", ref=invoice.id)  # same transaction as the invoice
    audit.record(session, tenant_id=user.tenant_id, actor_id=user.id, entity="invoice", entity_id=invoice.id,
                 action="uploaded", after={"filename": doc.original_filename, "sha256": sha})
    session.commit()

    # After the commit, so the worker can see the invoice. If this fails (queue
    # unreachable, process killed right here), the invoice stays "uploaded" and
    # app.maintenance marks it failed later, for someone to retry. Making the
    # two writes one is the "outbox" pattern (guide 6.6).
    try:
        jobs.enqueue_extraction(invoice)
    except Exception as exc:  # noqa: BLE001
        # Saved but not queued: the worker sends it within a minute or two
        # of the queue answering again (app.maintenance.requeue_unsent).
        log.warning("Could not queue extraction for %s (%s); the worker will send it later",
                    invoice.id, type(exc).__name__, extra={"event": "enqueue_failed"})
    else:
        jobs.mark_queued(session, invoice)
    return RedirectResponse(f"/invoices/{invoice.id}", status_code=303)


def _refuse_if_over_quota(session: Session, tenant: Tenant, *, lock: bool) -> None:
    try:
        metering.check_upload(session, tenant, lock=lock)
    except metering.QuotaExceeded:
        session.rollback()
        metering.record(session, tenant, "refused")
        session.commit()
        raise


@app.get("/invoices/{invoice_id}", response_class=HTMLResponse)
def show_invoice(
    request: Request,
    invoice_id: str,
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    invoice = get_invoice(session, user, invoice_id)
    events = session.scalars(
        select(AuditEvent)
        .where(AuditEvent.tenant_id == user.tenant_id, AuditEvent.entity == "invoice", AuditEvent.entity_id == invoice.id)
        .order_by(AuditEvent.created_at)
    ).all()
    actor_names = {u.id: u.name for u in session.scalars(select(User).where(User.tenant_id == user.tenant_id))}
    agent_runs = session.scalars(select(AgentRun).where(AgentRun.tenant_id == user.tenant_id,
                                                        AgentRun.invoice_id == invoice.id)
                                 .order_by(AgentRun.created_at.desc()).limit(5)).all()
    return templates.TemplateResponse(
        request,
        "invoice.html",
        {
            "user": user, "invoice": invoice, "events": events, "actor_names": actor_names,
            "has_errors": checks.has_errors(invoice), "message": request.query_params.get("message"),
            "processing": invoice.status in {"uploaded", "extracting"},
            "agent_runs": agent_runs,
            "agent_active": any(r.status in ACTIVE_RUN_STATUSES for r in agent_runs),
        },
    )


@app.get("/invoices/{invoice_id}/document")
def invoice_document(invoice_id: str, user: CurrentUser = Depends(current_user), session: Session = Depends(get_session)):
    invoice = get_invoice(session, user, invoice_id)
    return Response(
        storage.get(invoice.document.storage_key),
        media_type=invoice.document.mime_type,
        # The browser shows it (inline) but must take our type for it (nosniff):
        # an "invoice" can't turn itself into HTML that runs on our origin.
        headers={"Content-Disposition": "inline", "X-Content-Type-Options": "nosniff"},
    )


def _parse_money(value: str, currency: str) -> int | None:
    value = value.strip()
    return to_minor(value, currency) if value else None


@app.post("/invoices/{invoice_id}/edit")
def edit_invoice(
    invoice_id: str,
    vendor_name: str = Form(""),
    vendor_tax_id: str = Form(""),
    invoice_number: str = Form(""),
    invoice_date: str = Form(""),
    po_number: str = Form(""),
    subtotal: str = Form(""),
    tax_total: str = Form(""),
    total: str = Form(""),
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    invoice = get_invoice(session, user, invoice_id)
    if invoice.status != "needs_review":
        raise HTTPException(status_code=409, detail=f"Invoice is {invoice.status}; only invoices in review can be edited")
    before = snapshot(invoice)
    try:
        invoice.vendor_name = vendor_name.strip() or None
        invoice.vendor_tax_id = vendor_tax_id.strip().upper() or None
        invoice.invoice_number = invoice_number.strip() or None
        invoice.invoice_date = date.fromisoformat(invoice_date) if invoice_date.strip() else None
        invoice.po_number = po_number.strip() or None
        invoice.subtotal_minor = _parse_money(subtotal, invoice.currency)
        invoice.tax_minor = _parse_money(tax_total, invoice.currency)
        invoice.total_minor = _parse_money(total, invoice.currency)
    except ValueError as exc:
        session.rollback()
        return RedirectResponse(f"/invoices/{invoice_id}?message={quote_plus(f'Invalid value: {exc}')}", status_code=303)
    after = snapshot(invoice)
    changed = {k for k in after if after[k] != before[k]}
    if changed:
        # Every human correction is recorded with the model's value and the
        # corrected value. These become new eval examples (Chapter 9).
        audit.record(
            session, tenant_id=user.tenant_id, actor_id=user.id, entity="invoice", entity_id=invoice.id,
            action="corrected", before={k: before[k] for k in changed}, after={k: after[k] for k in changed},
        )
    checks.run_checks(session, invoice)
    session.commit()
    msg = f"Saved {len(changed)} correction(s)" if changed else "No changes"
    return RedirectResponse(f"/invoices/{invoice_id}?message={quote_plus(msg)}", status_code=303)


@app.post("/invoices/{invoice_id}/approve")
def approve_invoice(
    invoice_id: str,
    reason: str = Form(""),
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    if not user.can_approve:
        raise HTTPException(status_code=403, detail="Only approvers can approve invoices")
    invoice = get_invoice(session, user, invoice_id)
    if checks.has_errors(invoice) and not reason.strip():
        return RedirectResponse(
            f"/invoices/{invoice_id}?message=This+invoice+has+errors.+Give+a+reason+to+approve+anyway.", status_code=303
        )
    try:
        workflow.transition(session, invoice, "approved", actor_id=user.id, reason=reason.strip() or None)
    except workflow.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.commit()
    return RedirectResponse(f"/invoices/{invoice_id}?message=Approved", status_code=303)


@app.post("/invoices/{invoice_id}/reject")
def reject_invoice(
    invoice_id: str,
    reason: str = Form(...),
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    if not user.can_approve:
        raise HTTPException(status_code=403, detail="Only approvers can reject invoices")
    if not reason.strip():
        raise HTTPException(status_code=400, detail="A reason is required")
    invoice = get_invoice(session, user, invoice_id)
    try:
        workflow.transition(session, invoice, "rejected", actor_id=user.id, reason=reason.strip())
    except workflow.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.commit()
    return RedirectResponse(f"/invoices/{invoice_id}?message=Rejected", status_code=303)


@app.post("/invoices/{invoice_id}/reextract")
def reextract_invoice(
    invoice_id: str,
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    invoice = get_invoice(session, user, invoice_id)
    if invoice.status not in {"extraction_failed", "needs_review"}:
        raise HTTPException(status_code=409, detail=f"Cannot re-extract an invoice that is {invoice.status}")
    jobs.enqueue_extraction(invoice)
    return RedirectResponse(f"/invoices/{invoice_id}?message=Re-extraction+queued", status_code=303)


# ---------------------------------------------------------------- the exception agent (Chapter 10)

ACTIVE_RUN_STATUSES = {"queued", "running", "waiting_for_approval"}


def get_run(session: Session, user: CurrentUser, run_id: str) -> AgentRun:
    run = session.scalar(select(AgentRun).where(AgentRun.id == run_id, AgentRun.tenant_id == user.tenant_id))
    if run is None:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return run


@app.post("/invoices/{invoice_id}/agent")
def start_agent(invoice_id: str, user: CurrentUser = Depends(current_user), session: Session = Depends(get_session)):
    invoice = get_invoice(session, user, invoice_id)
    if invoice.status != "needs_review":
        raise HTTPException(status_code=409, detail="The agent only investigates invoices in review")
    metering.require_feature(session.get(Tenant, user.tenant_id), "agent")  # a Pro feature (Chapter 12)
    active = session.scalar(select(AgentRun).where(AgentRun.tenant_id == user.tenant_id, AgentRun.invoice_id == invoice.id,
                                                   AgentRun.status.in_(ACTIVE_RUN_STATUSES)))
    if active:
        return RedirectResponse(f"/agent-runs/{active.id}", status_code=303)
    security.rate_limit(session, "agent", user.id)
    run = agent_runner.start_run(session, invoice, user.id, via="web")
    session.commit()
    try:
        agent_runner.enqueue(run)
    except Exception:
        log.exception("Could not queue agent run %s", run.id)
    return RedirectResponse(f"/agent-runs/{run.id}", status_code=303)


@app.get("/agent-runs/{run_id}", response_class=HTMLResponse)
def show_agent_run(request: Request, run_id: str, user: CurrentUser = Depends(current_user),
                   session: Session = Depends(get_session)):
    run = get_run(session, user, run_id)
    return templates.TemplateResponse(request, "agent_run.html", {
        "user": user, "run": run, "message": request.query_params.get("message")})


@app.post("/agent-runs/{run_id}/proposals/{proposal_id}")
def decide_proposal(run_id: str, proposal_id: str, decision: str = Form(...), note: str = Form(""),
                    user: CurrentUser = Depends(current_user), session: Session = Depends(get_session)):
    run = get_run(session, user, run_id)
    proposal = next((p for p in run.proposals if p.id == proposal_id), None)
    if proposal is None or decision not in {"approve", "reject"}:
        raise HTTPException(status_code=404, detail="Proposal not found")
    try:
        requeued = agent_runner.decide(session, proposal, user.id, user.can_approve, decision == "approve", note)
    except agent_runner.DecisionError as exc:
        session.rollback()
        return RedirectResponse(f"/agent-runs/{run_id}?message={quote_plus(str(exc))}", status_code=303)
    if requeued:
        try:
            agent_runner.enqueue(run)
        except Exception:
            log.exception("Could not queue agent run %s", run.id)
    msg = "Decision recorded; the agent continues" if requeued else "Decision recorded"
    return RedirectResponse(f"/agent-runs/{run_id}?message={quote_plus(msg)}", status_code=303)


@app.post("/agent-runs/{run_id}/stop")
def stop_agent_run(run_id: str, user: CurrentUser = Depends(current_user), session: Session = Depends(get_session)):
    run = get_run(session, user, run_id)
    agent_runner.stop(session, run, user.id)
    return RedirectResponse(f"/agent-runs/{run_id}?message=Stop+requested", status_code=303)


# ---------------------------------------------------------------- purchase orders


@app.post("/purchase-orders/import")
def import_purchase_orders(
    file: UploadFile = File(...),
    user: CurrentUser = Depends(current_user),
    session: Session = Depends(get_session),
):
    raw = file.file.read(5 * 1024 * 1024)
    try:
        count = import_csv(session, user.tenant_id, user.id, raw.decode("utf-8-sig"))
    except (POImportError, UnicodeDecodeError, ValueError) as exc:
        session.rollback()
        return RedirectResponse(f"/invoices?message={quote_plus(f'PO import failed: {exc}')}", status_code=303)
    session.commit()
    return RedirectResponse(f"/invoices?message=Imported+{count}+purchase+orders", status_code=303)
