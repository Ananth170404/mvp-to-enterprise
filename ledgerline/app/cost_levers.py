"""Cost levers, measured on a month of real calls (guide Chapter 12).

    python -m app.cost_levers --period 2026-12

For each lever, what the month's model spend was with it, and what it would
have been without it (or with it, for the ones Ledgerline doesn't use yet):

  routing        the cheap model first, the strong one only when the answer
                 fails the quality gate (Chapter 9), against the strong model
                 for everything: the same tokens at the strong model's price
  duplicates     re-uploads of the same file, answered from the first upload
                 without a model call: each one is a call not made
  input/output   where the money goes: tokens sent (pages, prompt) or received
  price change   the same calls at the prices announced for 1 January 2027
  batch / flex   the same calls at half price; only for work that can wait
                 hours (Batch) or minutes (Flex), not an upload with a
                 60-second wait objective

Everything is recomputed from each call's recorded tokens with
app/llm/pricing.py, so it's an estimate where noted, but an estimate from
this month's real traffic, not from a guess at it.
"""

import argparse
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app import metering
from app.config import settings
from app.cost_report import month_bounds
from app.db import SessionLocal, set_tenant
from app.llm.pricing import cost_usd, price_for
from app.models import ExtractionRun, Tenant

ZERO = Decimal(0)
PRICE_CHANGE = date(2027, 1, 1)


@dataclass
class Call:
    invoice_id: str
    model: str
    role: str | None
    status: str
    input_tokens: int
    output_tokens: int
    cost: Decimal
    day: date


def calls_in(period: str, session_factory=SessionLocal) -> tuple[list[Call], int]:
    """Every extraction call in the month, and how many duplicate uploads there were."""
    start, end = month_bounds(period)
    session = session_factory()
    calls: list[Call] = []
    duplicates = 0
    try:
        for tenant in session.scalars(select(Tenant)).all():
            session.commit()
            set_tenant(session, tenant.id)
            duplicates += metering.usage_for(session, tenant, period).duplicates
            for run in session.scalars(select(ExtractionRun).where(
                    ExtractionRun.tenant_id == tenant.id, ExtractionRun.created_at >= start,
                    ExtractionRun.created_at < end, ExtractionRun.provider != "fake")):
                calls.append(Call(run.invoice_id, run.model, run.route_role, run.status, run.input_tokens or 0,
                                  run.output_tokens or 0, run.cost_usd or ZERO, run.created_at.date()))
        return calls, duplicates
    finally:
        session.close()


def reprice(call: Call, *, model: str | None = None, on: date | None = None, tier: str = "standard") -> Decimal:
    return cost_usd(model or call.model, call.input_tokens, call.output_tokens, on or call.day, tier) or ZERO


def levers(all_calls: list[Call], duplicates: int, strong_model: str) -> dict:
    # A "skipped" row is the router recording that a circuit breaker was open:
    # no request was sent, nothing was billed. Count them, but not as calls.
    skipped = sum(1 for c in all_calls if c.status == "skipped")
    calls = [c for c in all_calls if c.status != "skipped"]
    actual = sum((c.cost for c in calls), ZERO)
    by_invoice: dict[str, list[Call]] = {}
    for c in calls:
        by_invoice.setdefault(c.invoice_id, []).append(c)
    # Invoices that got an answer; the others failed and have no per-invoice cost to speak of.
    answered = {i: cs for i, cs in by_invoice.items() if any(c.status == "succeeded" for c in cs)}
    invoices = len(answered)
    per_invoice = actual / invoices if invoices else ZERO

    # Routing: the tokens of each answered invoice's successful call, at the strong model's price.
    strong_only = sum((reprice(next(c for c in cs if c.status == "succeeded"), model=strong_model)
                       for cs in answered.values()), ZERO)
    escalated = sum(1 for cs in answered.values() if any(c.role == "escalation" for c in cs))
    fallback = sum(1 for cs in answered.values() if any(c.role == "fallback" and c.status == "succeeded" for c in cs))
    failed = [c for c in calls if c.status == "failed"]

    def split(c: Call) -> tuple[Decimal, Decimal]:
        price = price_for(c.model, c.day)
        if price is None:
            return ZERO, ZERO
        return (Decimal(c.input_tokens) * price.input_per_million / 1_000_000,
                Decimal(c.output_tokens) * price.output_per_million / 1_000_000)

    input_usd = sum((split(c)[0] for c in calls), ZERO)
    output_usd = sum((split(c)[1] for c in calls), ZERO)
    after_change = sum((reprice(c, on=max(c.day, PRICE_CHANGE)) for c in calls), ZERO)
    batch = sum((reprice(c, tier="batch") for c in calls), ZERO)
    return {
        "calls": len(calls), "skipped": skipped, "unanswered_invoices": len(by_invoice) - invoices,
        "invoices": invoices, "actual_usd": actual, "per_invoice_usd": per_invoice,
        "calls_per_invoice": sum(len(cs) for cs in answered.values()) / invoices if invoices else 0,
        "routing": {"strong_model": strong_model, "strong_only_usd": strong_only, "saved_usd": strong_only - actual,
                    "escalated_invoices": escalated, "fallback_invoices": fallback},
        "failed_calls": {"count": len(failed), "usd": sum((c.cost for c in failed), ZERO)},
        "duplicates": {"count": duplicates, "saved_usd": per_invoice * duplicates},
        "tokens": {"input": sum(c.input_tokens for c in calls), "output": sum(c.output_tokens for c in calls),
                   "input_usd": input_usd, "output_usd": output_usd},
        "price_change": {"on": PRICE_CHANGE.isoformat(), "usd": after_change, "increase_usd": after_change - actual},
        "batch_or_flex": {"usd": batch, "saved_usd": actual - batch},
    }


def _pct(part: Decimal, whole: Decimal) -> str:
    return f"{part / whole:+.0%}" if whole else "-"


def print_levers(period: str, r: dict) -> None:
    a = r["actual_usd"]
    print(f"Cost levers for {period}: {r['calls']} model calls for {r['invoices']} answered invoices "
          f"({r['calls_per_invoice']:.2f} per invoice), ${a:.4f} (${r['per_invoice_usd']:.5f} per invoice)")
    if r["skipped"] or r["unanswered_invoices"]:
        print(f"             also: {r['skipped']} calls skipped by an open circuit breaker (not sent, not billed); "
              f"{r['unanswered_invoices']} invoices got no answer")
    print()
    ro = r["routing"]
    print(f"Routing      strong model ({ro['strong_model']}) for everything: ${ro['strong_only_usd']:.4f} "
          f"({_pct(ro['strong_only_usd'] - a, a)} vs actual). Saved ${ro['saved_usd']:.4f}. "
          f"Escalated {ro['escalated_invoices']}, fell back {ro['fallback_invoices']} (estimate: same tokens)")
    d = r["duplicates"]
    print(f"Duplicates   {d['count']} re-uploads answered without a model call: saved about ${d['saved_usd']:.4f}")
    f = r["failed_calls"]
    print(f"Failed calls {f['count']} calls that didn't succeed cost ${f['usd']:.4f}")
    t = r["tokens"]
    total = t["input_usd"] + t["output_usd"]
    print(f"Tokens       {t['input']:,} in (${t['input_usd']:.4f}, {t['input_usd'] / total:.0%} of cost), "
          f"{t['output']:,} out (${t['output_usd']:.4f})" if total else "Tokens       none recorded")
    pc = r["price_change"]
    print(f"Price change the same calls at {pc['on']} prices: ${pc['usd']:.4f} ({_pct(pc['increase_usd'], a)})")
    b = r["batch_or_flex"]
    print(f"Batch/Flex   the same calls at half price: ${b['usd']:.4f}, saving ${b['saved_usd']:.4f} "
          "(only for work that can wait: backfills, re-extraction, evals)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--period", default=None, help="YYYY-MM (default: this month)")
    parser.add_argument("--strong-model", default=settings.llm_escalation_model or "gemini-3.8-flash")
    args = parser.parse_args(argv)
    period = args.period or metering.period_for()
    calls, duplicates = calls_in(period)
    print_levers(period, levers(calls, duplicates, args.strong_model))


if __name__ == "__main__":
    main()
