"""Turn an uploaded document into structured invoice data.

extract_invoice() is the unit of background work. app.worker runs it for each
job on the queue (app/jobs.py, Chapter 6). It takes an ID, opens its own
session, and is safe to run twice, because a queue may deliver a job twice:

  * a duplicate of a job that already ran is skipped (the invoice's version
    has moved on since the job was queued)
  * a job whose earlier attempt died part-way (a deploy, a crash) is retried by
    the queue, and takes over the invoice left in "extracting"

If every attempt fails, app.maintenance eventually marks the invoice failed.
"""

import logging
import time
from datetime import UTC
from decimal import Decimal

from opentelemetry import context as otel_context
from opentelemetry import trace
from sqlalchemy.orm import Session

from app import checks, injection, workflow
from app.config import settings
from app.db import SessionLocal, set_tenant
from app.extraction_schema import EXTRACTION_PROMPT, PROMPT_VERSION, ExtractedInvoice, json_schema
from app.llm import Attachment, LLMError, get_provider
from app.llm.router import Router
from app.models import ExtractionRun, Invoice, InvoiceLine, utcnow
from app.money import to_minor
from app.observability import extraction_duration, invoices_extracted, llm_cost, llm_duration, llm_token_usage, tracer
from app.storage import storage

log = logging.getLogger("ledgerline.extraction")

RETRIES_PER_MODEL = 1  # then the fallback model (app/llm/router.py)


def extract_invoice(
    invoice_id: str,
    expected_version: str | None = None,
    reclaim_after_seconds: float | None = None,
    session_factory=SessionLocal,
    tenant_id: str | None = None,
) -> None:
    """Extract one invoice, as its own trace, linked to the request that asked.

    Background work gets a NEW trace rather than becoming part of the upload
    request's trace: the request finished long ago, and a 40-second extraction
    inside it would make the request look 40 seconds slow. The link keeps the
    connection: from the extraction you can jump to the upload, and back.
    """
    caller = trace.get_current_span().get_span_context()
    with tracer.start_as_current_span(
        "extract_invoice",
        context=otel_context.Context(),  # empty context = start a new trace
        links=[trace.Link(caller)] if caller.is_valid else [],
        attributes={"ledgerline.invoice_id": invoice_id},
    ) as span:
        started = time.perf_counter()
        outcome = _extract(invoice_id, expected_version, reclaim_after_seconds, session_factory, tenant_id)
        span.set_attribute("ledgerline.extraction.outcome", outcome)
        if outcome in {"needs_review", "extraction_failed"}:
            attrs = {"outcome": outcome, "llm_provider": settings.llm_provider}
            invoices_extracted.add(1, attrs)
            extraction_duration.record(time.perf_counter() - started, attrs)
        log.info(
            "Extraction finished: %s", outcome,
            extra={"event": "extraction_finished", "invoice_id": invoice_id, "outcome": outcome,
                   "duration_ms": round((time.perf_counter() - started) * 1000)},
        )


def _extract(invoice_id: str, expected_version, reclaim_after_seconds, session_factory, tenant_id=None) -> str:
    """Returns the outcome: needs_review | extraction_failed | skipped | not_found."""
    from app.jobs import version_of  # app.jobs imports this module lazily; avoid a cycle

    session: Session = session_factory()
    # Row-level security (Chapter 7): the worker sees only the job's tenant.
    # A job without one finds nothing in Postgres, and ends as "not_found".
    set_tenant(session, tenant_id)
    try:
        # Lock the row: if two workers (or a retry and a recovery sweep) pick up
        # the same invoice, the second waits here, then sees "extracting" and skips.
        invoice = session.get(Invoice, invoice_id, with_for_update=True)
        if invoice is None:
            log.warning("extract_invoice: invoice %s not found", invoice_id)
            return "not_found"
        if invoice.status == "extracting":
            # Another attempt claimed it. If that attempt is still running, leave
            # it alone. If it died (we're a redelivery, and the claim is older
            # than a job may go without a heartbeat), take over.
            age = _age_seconds(invoice.status_changed_at)
            if reclaim_after_seconds is None or age < reclaim_after_seconds:
                log.info("extract_invoice: %s is already being extracted; skipping", invoice_id)
                return "skipped"
            workflow.transition(session, invoice, "extracting", actor_id=None,
                                reason=f"Retry: the previous attempt stopped {age:.0f} s ago")
        elif invoice.status in {"uploaded", "extraction_failed", "needs_review"}:
            if expected_version is not None and version_of(invoice) != expected_version:
                # Changed since this job was queued: a duplicate delivery of a job
                # that already ran, or a newer request that will run instead.
                log.info("extract_invoice: %s changed since the job was queued; skipping", invoice_id)
                return "skipped"
            workflow.transition(session, invoice, "extracting", actor_id=None)
        else:
            # Approved or rejected: a person has decided; never overwrite that.
            log.info("extract_invoice: skipping %s in status %s", invoice_id, invoice.status)
            return "skipped"
        session.commit()

        doc = invoice.document
        attachment = Attachment(data=storage.get(doc.storage_key), mime_type=doc.mime_type, sha256=doc.sha256)
        extracted = _call_model(session, invoice, attachment)

        if extracted is None:
            outcome = "extraction_failed"
        else:
            apply_extraction(invoice, extracted)
            # Prompt injection (Chapter 9): what plain code finds in the file, plus
            # what the model reported. Either makes approval need a written reason.
            invoice.document_signals = (injection.scan_document(attachment.data, attachment.mime_type)
                                        + injection.model_signals(extracted.document_instructions))
            checks.run_checks(session, invoice)
            outcome = "needs_review"
        workflow.transition(session, invoice, outcome, actor_id=None)
        session.commit()
        return outcome
    except Exception:
        session.rollback()
        log.exception("extract_invoice: unexpected failure for %s", invoice_id)
        raise
    finally:
        session.close()


def _call_model(session: Session, invoice: Invoice, attachment: Attachment) -> ExtractedInvoice | None:
    """Ask the model route (cheap model, then stronger or fallback), and record
    every call it made in extraction_runs: cost, latency, role and reason."""
    provider = get_provider()
    router = Router(
        provider, primary=settings.llm_model, escalation=settings.llm_escalation_model,
        fallback=settings.llm_fallback_model, retries=RETRIES_PER_MODEL,
        on_call=lambda p, a, model, attempt: _instrumented_call(p, a, model, attempt),
    )
    routed = router.extract(attachment)
    for attempt in routed.attempts:
        result = attempt.result
        session.add(ExtractionRun(
            tenant_id=invoice.tenant_id,
            invoice_id=invoice.id,
            provider=provider.name,
            model=result.model if result else attempt.model,
            prompt_version=PROMPT_VERSION,
            route_role=attempt.role,
            route_reason=attempt.reason[:200],
            input_tokens=result.input_tokens if result else None,
            output_tokens=result.output_tokens if result else None,
            cost_usd=result.cost_usd if result else None,
            latency_ms=result.latency_ms if result else None,
            raw_output=result.text if result else None,
            status=attempt.status,
            error=attempt.error if attempt.extracted is None else
            ("passed with quality issues: " + ", ".join(attempt.issues) if attempt.issues else None),
        ))
    session.commit()
    if routed.extracted is not None and routed.route != "primary":
        log.info("Extraction routed", extra={"event": "llm_routed", "invoice_id": invoice.id, "route": routed.route,
                                             "models": [a.model for a in routed.attempts]})
    return routed.extracted


def _instrumented_call(provider, attachment: Attachment, model: str, attempt: int):
    """One LLM call, as a span plus metrics, using OpenTelemetry's GenAI conventions.

    Recorded: model, tokens, cost, duration, attempt, error type.
    NOT recorded: the prompt, the document or the answer. They contain invoice
    data (names, tax IDs, amounts); the extraction_runs table keeps the answer
    under the database's access controls instead.
    """
    attrs = {"gen_ai.operation.name": "generate_content", "gen_ai.provider.name": provider.name,
             "gen_ai.request.model": model}
    started = time.perf_counter()
    with tracer.start_as_current_span(f"generate_content {model}", attributes={**attrs, "ledgerline.attempt": attempt}) as span:
        try:
            result = provider.generate_json(EXTRACTION_PROMPT, [attachment], json_schema(), model)
        except LLMError as exc:
            error_type = "retryable" if exc.retryable else "permanent"
            span.set_attribute("error.type", error_type)
            llm_duration.record(time.perf_counter() - started, {**attrs, "error.type": error_type})
            log.warning("LLM call to %s failed (%s)", model, error_type, extra={
                "event": "llm_call", "llm_model": model, "llm_error_type": error_type, "attempt": attempt,
                "duration_ms": round((time.perf_counter() - started) * 1000),
            })
            raise
        span.set_attributes({
            "gen_ai.response.model": result.model,
            "gen_ai.usage.input_tokens": result.input_tokens or 0,
            "gen_ai.usage.output_tokens": result.output_tokens or 0,
            "ledgerline.llm.cost_usd": float(result.cost_usd or 0),
        })
    llm_duration.record(time.perf_counter() - started, attrs)
    if result.input_tokens is not None:
        llm_token_usage.record(result.input_tokens, {**attrs, "gen_ai.token.type": "input"})
    if result.output_tokens is not None:
        llm_token_usage.record(result.output_tokens, {**attrs, "gen_ai.token.type": "output"})
    if result.cost_usd is not None:
        llm_cost.add(float(result.cost_usd), {"gen_ai.request.model": model})
    # One structured line per call: log-based metrics (cost per hour, failure
    # rate) can be built from it on any platform, without the metrics pipeline.
    log.info("LLM call finished", extra={
        "event": "llm_call", "llm_model": result.model, "attempt": attempt,
        "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
        "llm_cost_usd": float(result.cost_usd) if result.cost_usd is not None else None,
        "duration_ms": round((time.perf_counter() - started) * 1000),
    })
    return result


def apply_extraction(invoice: Invoice, data: ExtractedInvoice) -> None:
    cur = (data.currency or "INR").upper()

    def money(value: str | None) -> int | None:
        return None if value is None else to_minor(value, cur)

    invoice.vendor_name = data.vendor_name
    invoice.vendor_tax_id = data.vendor_tax_id.strip().upper() if data.vendor_tax_id else None
    invoice.invoice_number = data.invoice_number.strip() if data.invoice_number else None
    invoice.invoice_date = data.invoice_date
    invoice.po_number = data.po_number.strip() if data.po_number else None
    invoice.currency = cur
    invoice.subtotal_minor = money(data.subtotal)
    invoice.tax_minor = money(data.tax_total)
    invoice.total_minor = money(data.total)
    invoice.lines = [
        InvoiceLine(
            position=i,
            description=line.description,
            quantity=Decimal(line.quantity),
            unit_price_minor=to_minor(line.unit_price, cur),
            tax_rate_percent=Decimal(line.tax_rate_percent) if line.tax_rate_percent else None,
            amount_minor=to_minor(line.amount, cur),
        )
        for i, line in enumerate(data.line_items)
    ]


def _age_seconds(when) -> float:
    if when is None:
        return float("inf")
    if when.tzinfo is None:  # SQLite returns naive datetimes; the app stores UTC
        when = when.replace(tzinfo=UTC)
    return (utcnow() - when).total_seconds()
