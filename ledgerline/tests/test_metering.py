"""Plans, quotas, metering and the cost reports (Chapter 12)."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select

from app import cost_levers, cost_report, metering, plans
from app.db import SessionLocal
from app.models import AuditEvent, ExtractionRun, Tenant, UsageEvent
from tests.helpers import client_for, upload


def _tenant(session, name="Globex Retail LLP") -> Tenant:
    session.expire_all()
    return session.scalar(select(Tenant).where(Tenant.name == name))


def _events(session, kind):
    session.expire_all()
    return session.scalars(select(UsageEvent).where(UsageEvent.kind == kind)).all()


def test_billing_month_is_in_the_customers_time_zone():
    # 19:00 UTC on 30 November is 00:30 on 1 December in India.
    assert metering.period_for(datetime(2026, 11, 30, 19, 0, tzinfo=UTC)) == "2026-12"
    assert metering.period_for(datetime(2026, 11, 30, 18, 0, tzinfo=UTC)) == "2026-11"
    start, end = cost_report.month_bounds("2026-12")
    assert start.astimezone(UTC) == datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
    assert end.astimezone(UTC) == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)


def test_plan_charges():
    starter = plans.PLANS["starter"]
    assert starter.charge_inr(10) == Decimal("2499")
    assert starter.charge_inr(310) == Decimal("2599")  # 10 over at 10 each
    assert plans.PLANS["trial"].hard_cap and not starter.hard_cap


def test_each_upload_is_metered_once_and_duplicates_are_free(db, manifest):
    session, users = db
    client = client_for(users["clerk"])
    upload(client, manifest[0])
    upload(client, manifest[1])
    upload(client, manifest[0])  # the same file again
    assert len(_events(session, "invoice")) == 2
    assert len(_events(session, "duplicate")) == 1
    acme = _tenant(session, "Acme Manufacturing Pvt Ltd")
    assert metering.usage_for(session, acme).invoices == 2
    assert "Pro plan: 2 of 1500 invoices this month" in client.get("/invoices").text


def test_trial_stops_at_its_cap_and_counts_refusals(db, manifest, monkeypatch):
    session, users = db
    monkeypatch.setitem(plans.PLANS, "trial", plans.Plan("trial", "Trial", Decimal(0), 2, None))
    metering.set_plan("Globex Retail LLP", "trial")
    client = client_for(users["other_tenant"])
    assert upload(client, manifest[0]).status_code == 303
    assert upload(client, manifest[1]).status_code == 303
    refused = upload(client, manifest[2])
    assert refused.status_code == 402 and "includes 2 invoices a month" in refused.text
    assert upload(client, manifest[0]).status_code == 303  # a duplicate is still answered
    assert len(_events(session, "invoice")) == 2
    assert len(_events(session, "refused")) == 1
    from app.storage import storage, tenant_prefix
    assert len(storage.list(tenant_prefix(_tenant(session).id))) == 2  # the refused file wasn't stored
    # A paid plan bills past its allowance instead of refusing.
    monkeypatch.setitem(plans.PLANS, "starter", plans.Plan("starter", "Starter", Decimal(2499), 2, Decimal(10)))
    metering.set_plan("Globex Retail LLP", "starter")
    assert upload(client, manifest[2]).status_code == 303
    usage = metering.usage_for(session, _tenant(session))
    assert (usage.invoices, usage.over, usage.charge_inr) == (3, 1, Decimal("2509"))


def test_plan_changes_are_audited(db):
    session, _ = db
    metering.set_plan("Globex Retail LLP", "starter")
    event = session.scalar(select(AuditEvent).where(AuditEvent.action == "plan_changed"))
    assert event.before == {"plan": "pro"} and event.after == {"plan": "starter"}


def test_the_agent_is_a_pro_feature(db, manifest):
    session, users = db
    metering.set_plan("Acme Manufacturing Pvt Ltd", "starter")
    client = client_for(users["approver"])
    upload(client, next(i for i in manifest if i["scenario"] == "po_mismatch"))
    invoice_id = session.scalars(select(ExtractionRun.invoice_id)).first()
    response = client.post(f"/invoices/{invoice_id}/agent", follow_redirects=False)
    assert response.status_code == 402 and "Starter plan" in response.text


def _add_run(session, tenant, invoice_id, model, cost, role="primary", tokens=(10_000, 500), status="succeeded"):
    session.add(ExtractionRun(tenant_id=tenant.id, invoice_id=invoice_id, provider="gemini", model=model,
                              prompt_version="extract-v2", input_tokens=tokens[0], output_tokens=tokens[1],
                              cost_usd=Decimal(cost) if cost else None, status=status, route_role=role,
                              created_at=datetime(2026, 12, 10, 6, 0, tzinfo=UTC)))


def test_cost_report_and_levers(db, manifest):
    session, users = db
    client = client_for(users["clerk"])
    for item in manifest[:5]:
        upload(client, item)
    upload(client, manifest[0])  # one duplicate
    acme = _tenant(session, "Acme Manufacturing Pvt Ltd")
    # Replace the fake provider's free calls with priced ones, dated in December.
    session.query(ExtractionRun).delete()
    invoice_ids = [e.ref for e in _events(session, "invoice")]
    for event in session.scalars(select(UsageEvent)):
        event.period = "2026-12"
    for invoice_id in invoice_ids[:4]:
        _add_run(session, acme, invoice_id, "gemini-3.5-flash-lite", "0.004250")
    _add_run(session, acme, invoice_ids[0], "gemini-3.8-flash", "0.009375", role="escalation")
    # A fifth invoice that never got an answer: one failed call (rate limited), one skipped (breaker open).
    _add_run(session, acme, invoice_ids[4], "gemini-3.5-flash-lite", None, tokens=(None, None), status="failed")
    _add_run(session, acme, invoice_ids[4], "gemini-3.8-flash", None, role="fallback", tokens=(None, None),
             status="skipped")
    session.commit()

    rows = cost_report.gather("2026-12", SessionLocal)
    cost_report.allocate_infra(rows, Decimal("20"))
    acme_row = next(r for r in rows if r.tenant.startswith("Acme"))
    assert (acme_row.invoices, acme_row.duplicates, acme_row.extraction_calls) == (5, 1, 6)  # skipped isn't a call
    assert len(acme_row.per_invoice_usd) == 4  # the unanswered invoice isn't priced
    assert acme_row.model_usd == Decimal("0.026375") and acme_row.infra_usd == Decimal("20")
    summary = cost_report.summarise(rows, Decimal("20"), Decimal("92.9"), [1000])
    assert summary["model_per_invoice_usd"]["max"] == Decimal("0.013625")
    assert round(summary["at_volume"][0]["per_invoice_usd"], 6) == round(Decimal("0.02") + Decimal("0.026375") / 4, 6)
    pro = next(p for p in summary["plans"] if p["plan"] == "pro")
    assert pro["tenants_to_cover_infra"] is not None

    calls, duplicates = cost_levers.calls_in("2026-12", SessionLocal)
    result = cost_levers.levers(calls, duplicates, "gemini-3.8-flash")
    assert result["calls"] == 6 and result["invoices"] == 4 and result["duplicates"]["count"] == 1
    assert (result["skipped"], result["unanswered_invoices"], result["failed_calls"]["count"]) == (1, 1, 1)
    assert result["calls_per_invoice"] == 5 / 4
    assert result["routing"]["escalated_invoices"] == 1
    # 4 first calls at 3.8-flash's December price: 10k in x $0.75/M + 500 out x $3.75/M = $0.009375 each.
    assert result["routing"]["strong_only_usd"] == Decimal("0.037500")
    assert result["batch_or_flex"]["usd"] < result["actual_usd"]
    assert result["price_change"]["increase_usd"] > 0
    assert cost_levers.reprice(calls[0], on=date(2027, 1, 1)) >= calls[0].cost
