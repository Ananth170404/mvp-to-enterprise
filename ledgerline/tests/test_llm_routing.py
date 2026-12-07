"""Model routing (Chapter 9): cascade on failed quality checks, fallback when a
model can't answer, a circuit breaker, and the quality gate itself."""

import json
from decimal import Decimal

import pytest

from app.extraction_schema import ExtractedInvoice, json_schema
from app.llm.base import Attachment, LLMError, LLMResult
from app.llm.faults import FaultyProvider, parse
from app.llm.router import CircuitBreaker, Router, quality_issues

GOOD = {
    "vendor_name": "Rao Infotech Pvt Ltd", "vendor_tax_id": "33AABCA1234D1ZK", "invoice_number": "INV-1",
    "invoice_date": "2026-10-01", "po_number": "PO-1", "currency": "INR",
    "line_items": [{"description": "Laptop", "quantity": "2", "unit_price": "100.00", "tax_rate_percent": "18",
                    "amount": "200.00"}],
    "subtotal": "200.00", "tax_total": "36.00", "total": "236.00",
}
ATTACHMENT = Attachment(b"%PDF", "application/pdf", "sha")


class Scripted:
    """Answers per model from a script: a dict (JSON answer), a string (raw text) or an LLMError."""

    name = "scripted"

    def __init__(self, script: dict[str, list]):
        self.script = {m: list(v) for m, v in script.items()}
        self.calls: list[str] = []

    def generate_json(self, prompt, attachments, schema, model):
        self.calls.append(model)
        item = self.script[model].pop(0) if len(self.script[model]) > 1 else self.script[model][0]
        if isinstance(item, Exception):
            raise item
        text = item if isinstance(item, str) else json.dumps(item)
        return LLMResult(text, self.name, model, 100, 50, 10, Decimal("0.001"))


def router(provider, breakers=None, **kw):
    breakers = {} if breakers is None else breakers
    return Router(provider, primary="cheap", escalation="strong", fallback="strong", sleep=lambda s: None,
                  breaker=lambda m: breakers.setdefault(m, CircuitBreaker(threshold=3)), **kw)


def test_a_good_cheap_answer_is_kept():
    p = Scripted({"cheap": [GOOD], "strong": [GOOD]})
    routed = router(p).extract(ATTACHMENT)
    assert routed.route == "primary" and p.calls == ["cheap"] and routed.cost_usd == Decimal("0.001")


def test_an_answer_that_fails_the_gate_is_escalated():
    bad = {**GOOD, "total": "999.00"}  # subtotal + tax != total: a misread
    p = Scripted({"cheap": [bad], "strong": [GOOD]})
    routed = router(p).extract(ATTACHMENT)
    assert p.calls == ["cheap", "strong"] and routed.route == "escalation"
    assert routed.extracted.total == "236.00"
    assert routed.attempts[1].reason == "quality: total_math"


def test_when_both_fail_the_gate_the_stronger_answer_is_kept():
    odd = {**GOOD, "total": "999.00"}  # e.g. an invoice whose printed total really is wrong
    routed = router(Scripted({"cheap": [odd], "strong": [odd]})).extract(ATTACHMENT)
    assert routed.route == "escalation" and routed.extracted.total == "999.00"


def test_invalid_output_is_escalated():
    p = Scripted({"cheap": ["{not json"], "strong": [GOOD]})
    routed = router(p).extract(ATTACHMENT)
    assert routed.route == "escalation" and routed.attempts[0].status == "failed"
    assert "Invalid model output" in routed.attempts[0].error


def test_a_model_that_cannot_answer_falls_back_after_a_retry():
    p = Scripted({"cheap": [LLMError("503 overloaded", retryable=True)], "strong": [GOOD]})
    routed = router(p).extract(ATTACHMENT)
    assert p.calls == ["cheap", "cheap", "strong"] and routed.route == "fallback"


def test_permanent_errors_are_not_retried():
    p = Scripted({"cheap": [LLMError("404 model retired", retryable=False)], "strong": [GOOD]})
    assert router(p).extract(ATTACHMENT).route == "fallback" and p.calls == ["cheap", "strong"]


def test_the_breaker_opens_then_lets_one_trial_through():
    now = [0.0]
    breakers = {}
    p = Scripted({"cheap": [LLMError("503", retryable=True)], "strong": [GOOD]})
    r = Router(p, primary="cheap", fallback="strong", sleep=lambda s: None,
               breaker=lambda m: breakers.setdefault(m, CircuitBreaker(threshold=3, cooldown_s=60, clock=lambda: now[0])))
    r.extract(ATTACHMENT)   # cheap fails twice (call + retry)
    r.extract(ATTACHMENT)   # third failure: open
    assert breakers["cheap"].state == "open"
    p.calls.clear()
    routed = r.extract(ATTACHMENT)
    assert p.calls == ["strong"] and routed.attempts[0].status == "skipped"   # cheap not even called
    now[0] = 61
    assert breakers["cheap"].state == "half_open"
    p.script["cheap"] = [GOOD]
    p.calls.clear()
    assert r.extract(ATTACHMENT).route == "primary" and breakers["cheap"].state == "closed"


def test_a_failed_trial_reopens_at_once():
    now = [0.0]
    b = CircuitBreaker(threshold=3, cooldown_s=60, clock=lambda: now[0])
    for _ in range(3):
        b.record_failure()
    now[0] = 61
    assert b.allow()
    b.record_failure()
    assert b.state == "open"


def test_no_route_left_means_no_answer():
    p = Scripted({"cheap": [LLMError("503", retryable=True)], "strong": [LLMError("503", retryable=True)]})
    routed = router(p).extract(ATTACHMENT)
    assert routed.extracted is None and routed.route == "failed"


@pytest.mark.parametrize("change, issue", [
    ({"total": "999.00"}, "total_math"),
    ({"subtotal": "150.00", "total": "186.00"}, "lines_sum"),
    ({"vendor_tax_id": "33AABCA1234D1ZX"}, "gstin_checksum"),
    ({"invoice_number": None}, "missing_required"),
    ({"line_items": [{**GOOD["line_items"][0], "amount": "250.00"}], "subtotal": "250.00", "tax_total": "36.00",
      "total": "286.00"}, "line_math"),
])
def test_quality_gate(change, issue):
    assert quality_issues(ExtractedInvoice.model_validate(GOOD)) == []
    assert issue in quality_issues(ExtractedInvoice.model_validate({**GOOD, **change}))


def test_a_missing_date_or_gstin_is_not_escalated():
    assert quality_issues(ExtractedInvoice.model_validate({**GOOD, "invoice_date": None, "vendor_tax_id": None})) == []


def test_v1_schema_has_no_injection_field_and_v2_does():
    assert "document_instructions" not in json_schema("extract-v1")["properties"]
    assert "document_instructions" in json_schema("extract-v2")["properties"]


def test_injected_faults():
    assert parse("a:503,*:timeout:0.5") == [("a", "503", 1.0), ("*", "timeout", 0.5)]
    p = FaultyProvider(Scripted({"cheap": [GOOD], "strong": [GOOD]}), "cheap:503")
    with pytest.raises(LLMError) as err:
        p.generate_json("", [ATTACHMENT], {}, "cheap")
    assert err.value.retryable
    assert p.generate_json("", [ATTACHMENT], {}, "strong").model == "strong"
    with pytest.raises(LLMError) as err:
        FaultyProvider(p.inner, "cheap:404").generate_json("", [ATTACHMENT], {}, "cheap")
    assert not err.value.retryable


def test_faults_are_refused_in_production():
    import dataclasses

    from app import config

    s = dataclasses.replace(config.settings, app_env="production", llm_faults="x:503", llm_provider="gemini", dev_login=False,
                            gemini_api_key="k")
    with pytest.raises(RuntimeError, match="LLM_FAULTS"):
        config.validate(s)
