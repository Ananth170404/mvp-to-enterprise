"""Unit economics: what an invoice costs us, per tenant and per month, against what it earns (guide Chapter 12).

    python -m app.cost_report --period 2026-12 --infra-usd 21.40
    python -m app.cost_report --period 2026-12 --infra-usd 21.40 --json data/costs/2026-12.json

Two kinds of cost:
  model   the LLM calls each invoice needed, from extraction_runs and
          agent_runs: recorded per call with the price on that day
          (app/llm/pricing.py), so it's exact per tenant and per invoice
  infra   the month's AWS bill for the environment (Cost Explorer, by the
          `environment` tag: guide 12, part 2), which isn't per invoice. It's
          given here and shared out by each tenant's share of invoices.

Revenue is each tenant's plan for the month (app/plans.py), converted at
USD_INR. Everything is before tax.

Reads one tenant at a time with the app's own restricted access (row-level
security, Chapter 7), like every other system job.
"""

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, select

from app import metering
from app.config import settings
from app.db import SessionLocal, set_tenant
from app.models import AgentRun, ExtractionRun, Tenant
from app.plans import PLANS

ZERO = Decimal(0)


def month_bounds(period: str) -> tuple[datetime, datetime]:
    """The billing month as an interval of instants: midnight to midnight in the billing time zone."""
    tz = ZoneInfo(settings.billing_timezone)
    year, month = (int(x) for x in period.split("-"))
    start = datetime(year, month, 1, tzinfo=tz)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=tz)
    return start, end


@dataclass
class TenantCosts:
    tenant: str
    plan: str
    invoices: int
    duplicates: int
    refused: int
    extraction_calls: int
    extraction_usd: Decimal
    agent_runs: int
    agent_usd: Decimal
    revenue_inr: Decimal
    per_invoice_usd: list[Decimal] = field(default_factory=list, repr=False)  # model cost of each invoice
    infra_usd: Decimal = ZERO

    @property
    def model_usd(self) -> Decimal:
        return self.extraction_usd + self.agent_usd


def gather(period: str, session_factory=SessionLocal) -> list[TenantCosts]:
    start, end = month_bounds(period)
    session = session_factory()
    rows: list[TenantCosts] = []
    try:
        tenants = session.scalars(select(Tenant).order_by(Tenant.name)).all()
        for tenant in tenants:
            session.commit()
            set_tenant(session, tenant.id)
            usage = metering.usage_for(session, tenant, period)
            # Calls to the fake provider (tests, load tests, drills) cost nothing and
            # aren't customer work: left out, or they'd swamp the per-invoice numbers.
            in_month = (ExtractionRun.tenant_id == tenant.id, ExtractionRun.created_at >= start,
                        ExtractionRun.created_at < end, ExtractionRun.provider != "fake")
            # Calls actually made: a "skipped" row is the router noting that a
            # circuit breaker was open, so nothing was sent and nothing billed.
            # An invoice is priced once one of its calls succeeded.
            succeeded = func.sum(case((ExtractionRun.status == "succeeded", 1), else_=0))
            per_invoice = session.execute(
                select(ExtractionRun.invoice_id, func.count(), func.coalesce(func.sum(ExtractionRun.cost_usd), 0),
                       succeeded)
                .where(*in_month, ExtractionRun.status != "skipped").group_by(ExtractionRun.invoice_id)
            ).all()
            agent_count, agent_usd = session.execute(
                select(func.count(), func.coalesce(func.sum(AgentRun.cost_usd), 0))
                .where(AgentRun.tenant_id == tenant.id, AgentRun.created_at >= start, AgentRun.created_at < end,
                       AgentRun.provider != "fake")
            ).one()
            rows.append(TenantCosts(
                tenant=tenant.name, plan=usage.plan.name, invoices=usage.invoices, duplicates=usage.duplicates,
                refused=usage.refused, extraction_calls=sum(n for _, n, _, _ in per_invoice),
                extraction_usd=sum((Decimal(c) for _, _, c, _ in per_invoice), ZERO), agent_runs=agent_count,
                agent_usd=Decimal(agent_usd), revenue_inr=usage.charge_inr,
                per_invoice_usd=[Decimal(c) for _, _, c, ok in per_invoice if ok],
            ))
        return rows
    finally:
        session.close()


def allocate_infra(rows: list[TenantCosts], infra_usd: Decimal) -> None:
    """Share the month's infrastructure bill out by invoices processed.

    By invoices because that's what drives the work (worker time, storage,
    database rows). Simple and explainable; the alternative, worker-seconds
    per tenant, is fairer when invoices vary a lot in effort.
    """
    total = sum(r.invoices for r in rows)
    for r in rows:
        r.infra_usd = (infra_usd * r.invoices / total) if total else ZERO


def _pct(values: list[Decimal], q: float) -> Decimal:
    if not values:
        return ZERO
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summarise(rows: list[TenantCosts], infra_usd: Decimal, usd_inr: Decimal, volumes: list[int]) -> dict:
    invoices = sum(r.invoices for r in rows)
    model = sum((r.model_usd for r in rows), ZERO)
    # Per invoice, over the invoices that had real model calls. Invoices still
    # in the queue, or extracted by the fake provider, have none yet; dividing
    # by them would make an invoice look cheaper than it is.
    every_invoice = [c for r in rows for c in r.per_invoice_usd]
    priced = len(every_invoice)
    model_per_invoice = sum(every_invoice, ZERO) / priced if priced else ZERO
    revenue_usd = sum((r.revenue_inr for r in rows), ZERO) / usd_inr
    tenants = []
    for r in rows:
        cost = r.model_usd + r.infra_usd
        rev = r.revenue_inr / usd_inr
        tenants.append({
            "tenant": r.tenant, "plan": r.plan, "invoices": r.invoices, "duplicates": r.duplicates,
            "refused": r.refused, "extraction_calls": r.extraction_calls, "agent_runs": r.agent_runs,
            "model_usd": r.model_usd, "infra_usd": r.infra_usd, "cost_usd": cost,
            "cost_per_invoice_usd": cost / r.invoices if r.invoices else None,
            "revenue_usd": rev, "margin": (rev - cost) / rev if rev else None,
        })
    plans = []
    for plan in PLANS.values():
        price = plan.price_inr / usd_inr
        model_cost = model_per_invoice * plan.included
        plans.append({
            "plan": plan.name, "price_usd": price, "included": plan.included,
            "price_per_invoice_usd": price / plan.included if plan.included else ZERO,
            "overage_usd": (plan.overage_inr / usd_inr) if plan.overage_inr is not None else None,
            "model_cost_at_full_use_usd": model_cost,
            # What one tenant on this plan, using all of it, leaves towards the fixed bill.
            "contribution_usd": price - model_cost,
            "tenants_to_cover_infra": (infra_usd / (price - model_cost)) if price > model_cost else None,
        })
    return {
        "invoices": invoices, "infra_usd": infra_usd, "model_usd": model, "revenue_usd": revenue_usd,
        "usd_inr": usd_inr, "priced_invoices": priced,
        "model_per_invoice_usd": {"mean": model_per_invoice, "p50": _pct(every_invoice, 0.5),
                                  "p95": _pct(every_invoice, 0.95), "max": max(every_invoice, default=ZERO)},
        "all_in_per_invoice_usd": (model + infra_usd) / invoices if invoices else None,
        "at_volume": [{"invoices": n, "per_invoice_usd": infra_usd / n + model_per_invoice} for n in volumes],
        "tenants": tenants, "plans": plans,
    }


def _usd(v, places: int = 4) -> str:
    if v is None:
        return "-"
    sign = "-" if round(v, places) < 0 else ""
    return f"{sign}${abs(v):,.{places}f}"


def print_report(period: str, s: dict) -> None:
    print(f"Unit economics for {period} ({settings.billing_timezone} months; $1 = INR {s['usd_inr']})\n")
    print(f"{'Tenant':<28} {'Plan':<8} {'Invoices':>8} {'Calls':>6} {'Agents':>6} {'Model':>9} {'Infra':>9} "
          f"{'Per inv.':>9} {'Revenue':>9} {'Margin':>7}")
    for t in s["tenants"]:
        margin = "-" if t["margin"] is None else f"{t['margin']:.0%}"
        print(f"{t['tenant'][:28]:<28} {t['plan']:<8} {t['invoices']:>8} {t['extraction_calls']:>6} "
              f"{t['agent_runs']:>6} {_usd(t['model_usd']):>9} {_usd(t['infra_usd'], 2):>9} "
              f"{_usd(t['cost_per_invoice_usd']):>9} {_usd(t['revenue_usd'], 2):>9} {margin:>7}")
    m = s["model_per_invoice_usd"]
    if s["priced_invoices"] < s["invoices"]:
        print(f"\nNote: {s['invoices'] - s['priced_invoices']} of this month's {s['invoices']} invoices have no successful real "
              "model call (still queued, failed, or extracted by the fake provider). Per-invoice figures use the "
              f"{s['priced_invoices']} that do.")
    print(f"\nInvoices: {s['invoices']}. Model cost per invoice: mean {_usd(m['mean'])}, median {_usd(m['p50'])}, "
          f"p95 {_usd(m['p95'])}, max {_usd(m['max'])}")
    print(f"Infrastructure: {_usd(s['infra_usd'], 2)} for the month. "
          f"All-in cost per invoice this month: {_usd(s['all_in_per_invoice_usd'])}")
    print("\nThe same infrastructure at other volumes (it barely changes until a worker or database is added):")
    for v in s["at_volume"]:
        print(f"  {v['invoices']:>7,} invoices a month: {_usd(v['per_invoice_usd'])} per invoice")
    print("\nPlans against the model cost per invoice:")
    print(f"  {'Plan':<8} {'Price':>8} {'Incl.':>6} {'Per inv.':>9} {'Overage':>8} {'Model @full':>11} "
          f"{'Contrib.':>9} {'Tenants to cover infra':>23}")
    for p in s["plans"]:
        cover = "never" if p["tenants_to_cover_infra"] is None else f"{p['tenants_to_cover_infra']:.1f}"
        print(f"  {p['plan']:<8} {_usd(p['price_usd'], 2):>8} {p['included']:>6} {_usd(p['price_per_invoice_usd']):>9} "
              f"{_usd(p['overage_usd']):>8} {_usd(p['model_cost_at_full_use_usd'], 2):>11} "
              f"{_usd(p['contribution_usd'], 2):>9} {cover:>23}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--period", default=None, help="YYYY-MM (default: this month)")
    parser.add_argument("--infra-usd", default="0", help="the month's AWS cost for this environment, in USD")
    parser.add_argument("--usd-inr", default=settings.usd_inr)
    parser.add_argument("--volumes", default="100,1000,10000,100000")
    parser.add_argument("--json", type=Path, help="also save the numbers here")
    args = parser.parse_args(argv)
    period = args.period or metering.period_for()
    infra = Decimal(args.infra_usd)
    rows = gather(period)
    allocate_infra(rows, infra)
    summary = summarise(rows, infra, Decimal(args.usd_inr), [int(v) for v in args.volumes.split(",")])
    print_report(period, summary)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({"period": period, **summary}, indent=2, default=str))
        print(f"\nSaved {args.json}")


if __name__ == "__main__":
    main()
