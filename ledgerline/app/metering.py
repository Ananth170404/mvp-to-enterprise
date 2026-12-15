"""Metering and quotas: what each tenant used, and whether they may use more (guide Chapter 12).

Every accepted upload writes a usage event, in the same transaction as the
invoice, so the meter can't drift from what was actually stored. The bill is
computed from the events (app/plans.py has the prices), never from a counter
that something increments: events can be recounted, explained line by line,
and corrected by adding an event rather than editing one.

Quotas are checked twice on upload:
  * before storing the file, without a lock: refuses early and cheaply
    (after the duplicate check: re-sending a file already uploaded is free)
  * just before saving, holding a per-tenant lock: two uploads at once can't
    both take the last invoice of a trial (a check-then-insert race)

    python -m app.metering usage [--period 2026-12]     every tenant's usage and bill
    python -m app.metering set-plan "Globex Retail LLP" starter
"""

import argparse
import sys
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app import audit
from app.config import settings
from app.db import SessionLocal, set_tenant
from app.models import Tenant, UsageEvent, utcnow
from app.plans import PLANS, Plan, get_plan


class QuotaExceeded(Exception):
    def __init__(self, plan: Plan, used: int):
        self.plan, self.used = plan, used
        super().__init__(
            f"Your {plan.title} plan includes {plan.included} invoices a month, and this month's are used. "
            "Uploads start again on the 1st, or upgrade your plan to keep going."
        )


class FeatureNotInPlan(Exception):
    def __init__(self, plan: Plan, feature: str):
        self.plan, self.feature = plan, feature
        super().__init__(f"The {feature} isn't included in the {plan.title} plan.")


def period_for(at: datetime | None = None) -> str:
    """The billing month an event at `at` belongs to, in the billing time zone."""
    return (at or utcnow()).astimezone(ZoneInfo(settings.billing_timezone)).strftime("%Y-%m")


def used(session: Session, tenant_id: str, period: str | None = None, kind: str = "invoice") -> int:
    return session.scalar(
        select(func.coalesce(func.sum(UsageEvent.quantity), 0))
        .where(UsageEvent.tenant_id == tenant_id, UsageEvent.period == (period or period_for()), UsageEvent.kind == kind)
    )


def _lock_tenant(session: Session, tenant_id: str) -> None:
    """Hold a lock on this tenant's meter until the transaction ends (Postgres)."""
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:t, 12))"), {"t": tenant_id})


def check_upload(session: Session, tenant: Tenant, *, lock: bool) -> Plan:
    """Raise QuotaExceeded if the tenant can't upload another invoice this month."""
    plan = get_plan(tenant.plan)
    if not plan.hard_cap:
        return plan  # over the allowance is billed, not refused
    if lock:
        _lock_tenant(session, tenant.id)
    count = used(session, tenant.id)
    if count >= plan.included:
        raise QuotaExceeded(plan, count)
    return plan


def record(session: Session, tenant: Tenant, kind: str, ref: str | None = None) -> UsageEvent:
    event = UsageEvent(tenant_id=tenant.id, kind=kind, ref=ref, quantity=1, period=period_for(),
                       plan=get_plan(tenant.plan).name)
    session.add(event)
    return event


def require_feature(tenant: Tenant, feature: str) -> None:
    plan = get_plan(tenant.plan)
    if feature not in plan.features:
        raise FeatureNotInPlan(plan, feature)


@dataclass
class Usage:
    tenant_id: str
    tenant: str
    plan: Plan
    period: str
    invoices: int
    duplicates: int
    refused: int

    @property
    def over(self) -> int:
        return max(0, self.invoices - self.plan.included)

    @property
    def charge_inr(self) -> Decimal:
        return self.plan.charge_inr(self.invoices)

    @property
    def share_used(self) -> float:
        return self.invoices / self.plan.included if self.plan.included else 0.0


def usage_for(session: Session, tenant: Tenant, period: str | None = None) -> Usage:
    period = period or period_for()
    counts = dict(session.execute(
        select(UsageEvent.kind, func.sum(UsageEvent.quantity))
        .where(UsageEvent.tenant_id == tenant.id, UsageEvent.period == period)
        .group_by(UsageEvent.kind)
    ).all())
    # The plan that applies is the tenant's plan now; a mid-month change is
    # billed on the new plan for the whole month (simple, and in their favour
    # when upgrading). Proration is the next step if customers ask.
    return Usage(tenant.id, tenant.name, get_plan(tenant.plan), period, int(counts.get("invoice", 0)),
                 int(counts.get("duplicate", 0)), int(counts.get("refused", 0)))


def all_usage(period: str | None = None, session_factory=SessionLocal) -> list[Usage]:
    """Every tenant's usage, one tenant at a time (row-level security, Chapter 7)."""
    session = session_factory()
    try:
        tenants = session.scalars(select(Tenant).order_by(Tenant.name)).all()
        result = []
        for tenant in tenants:
            session.commit()  # each tenant in its own transaction
            set_tenant(session, tenant.id)
            result.append(usage_for(session, tenant, period))
        return result
    finally:
        session.close()


def set_plan(name_or_id: str, plan_name: str, session_factory=SessionLocal) -> Tenant:
    if plan_name not in PLANS:
        raise SystemExit(f"No plan {plan_name!r}. Plans: {', '.join(PLANS)}")
    session = session_factory()
    try:
        tenant = session.scalar(select(Tenant).where(or_(Tenant.id == name_or_id, Tenant.name == name_or_id)))
        if tenant is None:
            raise SystemExit(f"No tenant {name_or_id!r}.")
        set_tenant(session, tenant.id)
        before = tenant.plan
        tenant.plan = plan_name
        audit.record(session, tenant_id=tenant.id, actor_id=None, entity="tenant", entity_id=tenant.id,
                     action="plan_changed", before={"plan": before}, after={"plan": plan_name})
        session.commit()
        return tenant
    finally:
        session.close()


def _print_usage(rows: list[Usage]) -> None:
    print(f"{'Tenant':<28} {'Plan':<8} {'Month':<8} {'Invoices':>8} {'Included':>8} {'Over':>5} "
          f"{'Dupes':>5} {'Refused':>7} {'Bill (INR)':>11}")
    for u in rows:
        print(f"{u.tenant[:28]:<28} {u.plan.name:<8} {u.period:<8} {u.invoices:>8} {u.plan.included:>8} "
              f"{u.over:>5} {u.duplicates:>5} {u.refused:>7} {u.charge_inr:>11,.0f}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    u = sub.add_parser("usage", help="every tenant's usage and bill for a month")
    u.add_argument("--period", help="YYYY-MM (default: this month)")
    p = sub.add_parser("set-plan", help="move a tenant to another plan")
    p.add_argument("tenant", help="tenant name or ID")
    p.add_argument("plan", choices=sorted(PLANS))
    args = parser.parse_args(argv)
    if args.command == "usage":
        _print_usage(all_usage(args.period))
    else:
        tenant = set_plan(args.tenant, args.plan)
        print(f"{tenant.name} is now on {args.plan}.")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
