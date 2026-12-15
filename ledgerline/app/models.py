"""Ledgerline v0 data model.

Deliberate choices (guide Chapter 1, section 1.5):
- Every business table carries tenant_id. Queries always filter by it.
- Money is integer minor units + currency. No floats anywhere.
- Documents carry a sha256 so the same file is never processed twice.
- extraction_runs records model, prompt version, tokens, cost and latency.
- audit_events is insert-only (enforced in app code and by a DB trigger).
- Invoice status is an explicit state machine (see app/workflow.py).
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def new_id() -> str:
    # UUIDs rather than sequential integers: safe to expose in URLs, don't leak
    # volume, and can be generated anywhere (useful once we have queues).
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    # The tenant's own GSTIN, used to decide CGST+SGST vs IGST.
    tax_id: Mapped[str | None] = mapped_column(String(20))
    # Which plan they pay for (app/plans.py, Chapter 12). Changed by
    # `python -m app.metering set-plan`, which records it in the audit log.
    plan: Mapped[str] = mapped_column(String(20), default="trial", server_default="trial")
    # Offboarding (Chapter 13): set when the customer asks for their data to be
    # deleted. From then on nobody can sign in; app.tenant_data purges after
    # the grace period.
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    # v0 roles: "clerk" can upload and edit, "approver" can also approve.
    role: Mapped[str] = mapped_column(String(20), default="clerk")
    # Chapter 7: the identity provider's permanent ID for this person (the
    # OIDC "sub"), linked on their first sign-in. Email addresses change and
    # get reused; this doesn't.
    oidc_subject: Mapped[str | None] = mapped_column(String(255), unique=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Chapter 13: a tenant admin can deactivate someone. They can't sign in, and
    # their sessions end at once. The row stays: the audit log refers to it.
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    """A signed-in browser. The cookie holds a random token; only its SHA-256
    is stored, so a copy of this table can't be used to sign in."""

    __tablename__ = "sessions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # sha256(token), hex
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    method: Mapped[str] = mapped_column(String(20))  # oidc | dev
    user_agent: Mapped[str | None] = mapped_column(String(300))
    # The provider's ID token, kept only to sign out there too ("id_token_hint").
    id_token: Mapped[str | None] = mapped_column(Text)


class LoginRequest(Base):
    """One sign-in in progress: what we must check when the provider sends the
    browser back. Deleted when used; useless after 10 minutes."""

    __tablename__ = "login_requests"
    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64))
    code_verifier: Mapped[str] = mapped_column(String(128))
    return_to: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Chapter 13: which customer identity provider this sign-in went to (None:
    # Ledgerline's own).
    connection_id: Mapped[str | None] = mapped_column(String(36))


class Vendor(Base):
    __tablename__ = "vendors"
    __table_args__ = (UniqueConstraint("tenant_id", "tax_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    tax_id: Mapped[str | None] = mapped_column(String(20))
    # Where vendor emails go (Chapter 10). The exception agent can draft an
    # email but never choose its recipient: it always goes here, after approval.
    contact_email: Mapped[str | None] = mapped_column(String(320))


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (UniqueConstraint("tenant_id", "po_number"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"))
    po_number: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    total_minor: Mapped[int] = mapped_column(BigInteger)

    vendor: Mapped[Vendor] = relationship()
    lines: Mapped[list["POLine"]] = relationship(
        back_populates="po", cascade="all, delete-orphan", order_by="POLine.position"
    )


class POLine(Base):
    __tablename__ = "po_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    po_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)

    po: Mapped[PurchaseOrder] = relationship(back_populates="lines")


class Document(Base):
    __tablename__ = "documents"
    # Same file uploaded twice by the same tenant -> same document. This is the
    # cheapest duplicate check there is, and it makes uploads idempotent.
    __table_args__ = (UniqueConstraint("tenant_id", "sha256"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    mime_type: Mapped[str] = mapped_column(String(100))
    original_filename: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        Index("ix_invoices_status_status_changed_at", "status", "status_changed_at"),
        # Shaped like the queries in app/queries.py (migration 0003, guide Chapter 5).
        Index("ix_invoices_tenant_id_created_at", "tenant_id", "created_at"),
        Index("ix_invoices_tenant_id_status_created_at", "tenant_id", "status", "created_at"),
        Index("ix_invoices_tenant_id_vendor_tax_id", "tenant_id", "vendor_tax_id"),
        # Uploaded but never queued: what the worker re-sends (migration 0009, Chapter 11).
        Index("ix_invoices_unqueued", "status_changed_at",
              postgresql_where=text("status = 'uploaded' AND queued_at IS NULL"),
              sqlite_where=text("status = 'uploaded' AND queued_at IS NULL")),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="uploaded", index=True)
    # When the status last changed. Lets us find work that started and never
    # finished (e.g. an extraction interrupted by a deploy). Added in migration
    # 0002 as nullable + backfill: the "expand" step of expand/contract.
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
    # When its extraction job was sent to the queue. "uploaded" with no
    # queued_at means the send failed; the worker sends it again (Chapter 11).
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"))
    vendor_name: Mapped[str | None] = mapped_column(String(300))
    vendor_tax_id: Mapped[str | None] = mapped_column(String(20))
    invoice_number: Mapped[str | None] = mapped_column(String(100), index=True)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    po_number: Mapped[str | None] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    subtotal_minor: Mapped[int | None] = mapped_column(BigInteger)
    tax_minor: Mapped[int | None] = mapped_column(BigInteger)
    total_minor: Mapped[int | None] = mapped_column(BigInteger)

    po_id: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.id"))
    # Machine-generated checks: [{"code": "...", "severity": "...", "message": "..."}]
    flags: Mapped[list] = mapped_column(JSON, default=list)
    # Signs the document tried to instruct the model (Chapter 9): from reading the
    # PDF's text layer, and from the model's own report. Kept so checks re-run
    # after an edit still see them.
    document_signals: Mapped[list | None] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    document: Mapped[Document] = relationship()
    po: Mapped[PurchaseOrder | None] = relationship()
    lines: Mapped[list["InvoiceLine"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLine.position"
    )
    extraction_runs: Mapped[list["ExtractionRun"]] = relationship(
        back_populates="invoice", order_by="ExtractionRun.created_at.desc()"
    )


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    tax_rate_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    amount_minor: Mapped[int] = mapped_column(BigInteger)

    invoice: Mapped[Invoice] = relationship(back_populates="lines")


class ExtractionRun(Base):
    """One LLM call. The basis for cost tracking, debugging and evals."""

    __tablename__ = "extraction_runs"
    # The spend total reads only these two columns: answered from the index alone.
    __table_args__ = (Index("ix_extraction_runs_tenant_id_cost", "tenant_id", postgresql_include=["cost_usd"]),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(30))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))  # succeeded | failed | skipped
    # Routing (Chapter 9): which part of the route made this call, and why.
    route_role: Mapped[str | None] = mapped_column(String(20))  # primary | escalation | fallback
    route_reason: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    raw_output: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    invoice: Mapped[Invoice] = relationship(back_populates="extraction_runs")


class SsoConnection(Base):
    """A customer's own identity provider (Chapter 13): their Okta, Entra ID,
    Google Workspace... People with an email at one of the connection's
    verified domains sign in there, and only ever into this tenant.

    Not under row-level security, like `tenants` and `users`: it's read before
    anyone has signed in, to find where to send them. The client secret is
    encrypted (app/sso.py); nothing secret is stored in clear.
    """

    __tablename__ = "sso_connections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), unique=True)
    discovery_url: Mapped[str] = mapped_column(String(500))
    client_id: Mapped[str] = mapped_column(String(255))
    client_secret_encrypted: Mapped[str] = mapped_column(Text)
    # Provisioning: create accounts on first sign-in ("just in time"), with a
    # role from the provider's groups when they map to one.
    jit: Mapped[bool] = mapped_column(Boolean, default=False)
    default_role: Mapped[str] = mapped_column(String(20), default="clerk")
    role_claim: Mapped[str | None] = mapped_column(String(100))  # e.g. "groups"
    role_map: Mapped[dict] = mapped_column(JSON, default=dict)  # {"ap-approvers": "approver"}
    # Enforced: this tenant's people can only sign in through their provider.
    enforced: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SsoDomain(Base):
    """An email domain routed to a connection. Used only once verified: a
    tenant that could claim any domain could take over other companies'
    sign-ins (claim gmail.com, or a competitor's domain)."""

    __tablename__ = "sso_domains"
    domain: Mapped[str] = mapped_column(String(253), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    connection_id: Mapped[str] = mapped_column(ForeignKey("sso_connections.id", ondelete="CASCADE"))
    verification_token: Mapped[str] = mapped_column(String(64))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_how: Mapped[str | None] = mapped_column(String(300))


class DeletionRecord(Base):
    """What's left after a tenant is deleted (Chapter 13): proof that it was,
    and when. No customer data: the tenant's ID, counts and the certificate's
    hash. Not linked to `tenants` (that row is gone)."""

    __tablename__ = "deletion_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(36), index=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    counts: Mapped[dict] = mapped_column(JSON)
    certificate_sha256: Mapped[str] = mapped_column(String(64))


class UsageEvent(Base):
    """One billable (or deliberately free) thing a tenant did (Chapter 12).

    The meter that the bill is computed from. Insert-only, like the audit log:
    the app's database user can't update or delete rows (scripts/db_roles.sql),
    so a bill can always be recomputed and explained. `period` is the billing
    month in the billing time zone, fixed when the event happens, so a late
    report can't move it into another month. `ref` (the invoice) is unique per
    kind, so a retried request can't count the same invoice twice.
    """

    __tablename__ = "usage_events"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "ref"),
        Index("ix_usage_events_tenant_period", "tenant_id", "period", "kind"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    kind: Mapped[str] = mapped_column(String(30))  # invoice | duplicate | refused
    ref: Mapped[str | None] = mapped_column(String(36))
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    period: Mapped[str] = mapped_column(String(7))  # "2026-12"
    plan: Mapped[str] = mapped_column(String(20))  # the plan when it happened
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Insert-only history of who did what. Never updated, never deleted."""

    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    actor_id: Mapped[str | None] = mapped_column(String(36))  # None = system
    entity: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(50))
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RateLimit(Base):
    """One counter per key and time window (app/security.py). Not tenant data."""

    __tablename__ = "rate_limits"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    window_start: Mapped[int] = mapped_column(BigInteger, primary_key=True)  # Unix seconds
    count: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ---------------------------------------------------------------- agents (Chapter 10)


class AgentRun(Base):
    """One run of the exception agent on one invoice. Checkpointed after every
    step (history, counters), so a crashed worker's run resumes where it was;
    paused while a person decides on its proposals."""

    __tablename__ = "agent_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"), index=True)
    started_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    via: Mapped[str] = mapped_column(String(20), default="web")  # web | mcp | eval
    # queued | running | waiting_for_approval | succeeded | failed | stopped
    status: Mapped[str] = mapped_column(String(30), default="queued", index=True)
    provider: Mapped[str] = mapped_column(String(30))
    model: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(30))
    steps: Mapped[int] = mapped_column(Integer, default=0)            # model calls made
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=0)
    active_ms: Mapped[int] = mapped_column(Integer, default=0)        # time running, not waiting for people
    max_steps: Mapped[int] = mapped_column(Integer)
    max_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    max_seconds: Mapped[int] = mapped_column(Integer)
    history: Mapped[list] = mapped_column(JSON, default=list)         # the conversation, as the model API wants it
    pending: Mapped[list | None] = mapped_column(JSON)                # tool results waiting on people's decisions
    outcome: Mapped[dict | None] = mapped_column(JSON)                # the agent's final recommendation
    stop_reason: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(Text)
    lease_owner: Mapped[str | None] = mapped_column(String(100))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)         # times a worker picked it up
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    invoice: Mapped[Invoice] = relationship()
    step_log: Mapped[list["AgentStep"]] = relationship(order_by="AgentStep.seq", back_populates="run")
    proposals: Mapped[list["AgentProposal"]] = relationship(order_by="AgentProposal.created_at", back_populates="run")


class AgentStep(Base):
    """Everything the agent did, in order: model calls, tool calls, guardrail
    interventions and people's decisions. The trace that evals and reviewers read."""

    __tablename__ = "agent_steps"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))       # model | tool | guardrail | decision
    name: Mapped[str] = mapped_column(String(100))
    args: Mapped[dict | None] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20))     # ok | error | refused | waiting
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[AgentRun] = relationship(back_populates="step_log")


class AgentProposal(Base):
    """Something the agent wants done. Nothing happens until a person approves it."""

    __tablename__ = "agent_proposals"
    __table_args__ = (UniqueConstraint("run_id", "call_id"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    invoice_id: Mapped[str] = mapped_column(ForeignKey("invoices.id"))
    call_id: Mapped[str] = mapped_column(String(100))   # the model's tool call this answers
    kind: Mapped[str] = mapped_column(String(30))       # field_correction | vendor_email
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | approved | rejected
    decided_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    run: Mapped[AgentRun] = relationship(back_populates="proposals")
