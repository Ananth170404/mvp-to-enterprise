"""Which model answers, and what happens when one can't (guide Chapter 9).

Three ideas, in order:

  Cascade. The cheap model answers first. Plain code then checks the answer
  (the "quality gate": do the lines add up, is the GSTIN's checksum right, is
  anything required missing). Only if the check fails is the stronger model
  asked. Most invoices cost the cheap price; the hard ones get the strong model.

  Fallback. If a model can't answer at all (rate limited, overloaded, down,
  retired), another one is tried instead of failing the invoice.

  Circuit breaker. After a few failures in a row, a model is skipped for a
  while instead of being called (and waited on) again for every invoice. After
  the cool-down one trial call decides whether it's back.

The router returns every attempt, so each one is recorded (cost, latency,
why it was made) in extraction_runs, and evals measure exactly this logic.
"""

import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from pydantic import ValidationError

from app import gstin
from app.extraction_schema import ExtractedInvoice, get_prompt, json_schema
from app.llm.base import Attachment, LLMError, LLMProvider, LLMResult

log = logging.getLogger("ledgerline.llm.router")

TOLERANCE = Decimal("1.00")  # one rupee, as in app/checks.py


# ---------------------------------------------------------------- quality gate


def _d(value) -> Decimal | None:
    try:
        return None if value in (None, "") else Decimal(str(value))
    except InvalidOperation:
        return None


def quality_issues(ex: ExtractedInvoice) -> list[str]:
    """Reasons to doubt an answer, found by plain code. Each is cheap to check and
    usually means a misread. Some are also true of a genuinely odd invoice (a
    printed total that's wrong, a GSTIN that isn't printed): then the stronger
    model is asked for nothing, which is the price of not missing misreads."""
    issues = []
    if not ex.invoice_number or ex.total is None or not ex.line_items:
        issues.append("missing_required")
    # A missing date or GSTIN is NOT a reason to escalate: "not printed" is a valid
    # answer, and app/checks.py flags it for a person. The first eval run escalated
    # every such invoice and the stronger model always agreed: 6 of 10 escalations
    # bought nothing (guide 9B).
    if ex.vendor_tax_id and not gstin.is_valid(ex.vendor_tax_id):
        issues.append("gstin_checksum")
    for line in ex.line_items:
        q, p, a = _d(line.quantity), _d(line.unit_price), _d(line.amount)
        if None in (q, p, a) or abs(q * p - a) > TOLERANCE:
            issues.append("line_math")
            break
    subtotal, tax, total = _d(ex.subtotal), _d(ex.tax_total), _d(ex.total)
    if ex.line_items and subtotal is not None:
        if abs(sum((_d(line.amount) or Decimal(0)) for line in ex.line_items) - subtotal) > TOLERANCE:
            issues.append("lines_sum")
    if None not in (subtotal, tax, total) and abs(subtotal + tax - total) > TOLERANCE:
        issues.append("total_math")
    return issues


# ---------------------------------------------------------------- circuit breaker


class CircuitBreaker:
    """Per model, per process. Closed: calls go through. Open: calls are skipped
    until `cooldown_s` has passed. Then half-open: one call is let through; its
    result closes or re-opens the circuit."""

    def __init__(self, threshold: int = 3, cooldown_s: float = 60, clock: Callable[[], float] = time.monotonic,
                 name: str = ""):
        self.threshold, self.cooldown_s, self._clock, self.name = threshold, cooldown_s, clock, name
        self.failures = 0
        self.opened_at: float | None = None
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if self._clock() - self.opened_at >= self.cooldown_s else "open"

    def allow(self) -> bool:
        return self.state != "open"

    def record_success(self) -> None:
        with self._lock:
            if self.opened_at is not None:
                log.info("Circuit closed for %s", self.name, extra={"event": "llm_circuit", "llm_model": self.name,
                                                                    "state": "closed"})
            self.failures, self.opened_at = 0, None

    def record_failure(self) -> None:
        with self._lock:
            self.failures += 1
            if self.state == "half_open" or self.failures >= self.threshold:
                self.opened_at = self._clock()
                log.warning("Circuit opened for %s after %d failures: skipping it for %.0f s", self.name,
                            self.failures, self.cooldown_s,
                            extra={"event": "llm_circuit", "llm_model": self.name, "state": "open"})


_breakers: dict[str, CircuitBreaker] = {}


def breaker_for(model: str) -> CircuitBreaker:
    if model not in _breakers:
        _breakers[model] = CircuitBreaker(name=model)
    return _breakers[model]


def reset_breakers() -> None:
    _breakers.clear()


# ---------------------------------------------------------------- the router


@dataclass
class Attempt:
    model: str
    role: str          # primary | escalation | fallback
    reason: str        # why this model was asked
    result: LLMResult | None = None
    error: str | None = None
    extracted: ExtractedInvoice | None = None
    issues: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        if self.extracted is not None:
            return "succeeded"
        return "skipped" if (self.error or "").startswith("circuit open") else "failed"


@dataclass
class Routed:
    extracted: ExtractedInvoice | None
    attempts: list[Attempt]
    used: Attempt | None = None  # the attempt whose answer was kept

    @property
    def route(self) -> str:
        return self.used.role if self.used else "failed"

    @property
    def cost_usd(self) -> Decimal:
        return sum((a.result.cost_usd or Decimal(0) for a in self.attempts if a.result), Decimal(0))

    @property
    def latency_ms(self) -> int:
        return sum(a.result.latency_ms for a in self.attempts if a.result)


class Router:
    def __init__(self, provider: LLMProvider, primary: str, escalation: str | None = None,
                 fallback: str | None = None, retries: int = 1, prompt_version: str | None = None,
                 backoff_s: float = 2,
                 sleep: Callable[[float], None] = time.sleep, breaker: Callable[[str], CircuitBreaker] = breaker_for,
                 on_call: Callable | None = None):
        self.provider, self.primary = provider, primary
        self.escalation = escalation if escalation and escalation != primary else None
        self.fallback = fallback if fallback and fallback != primary else None
        self.retries, self.sleep, self.breaker, self.backoff_s = retries, sleep, breaker, backoff_s
        self.prompt = get_prompt(prompt_version)
        self.on_call = on_call  # wraps each provider call (tracing, metrics); default: call directly

    def extract(self, attachment: Attachment) -> Routed:
        attempts: list[Attempt] = []
        first = self._ask(self.primary, "primary", "first choice", attachment, attempts)

        if first.extracted is None and first.result is None and self.fallback:
            # The primary model didn't answer at all: try another one.
            self._ask(self.fallback, "fallback", f"{self.primary} unavailable: {first.error[:80]}", attachment, attempts)
        elif self.escalation and (first.extracted is None or first.issues):
            reason = "invalid output" if first.extracted is None else "quality: " + ", ".join(first.issues)
            self._ask(self.escalation, "escalation", reason, attachment, attempts)

        # Prefer the last answer that passed the gate, then the last valid one.
        valid = [a for a in attempts if a.extracted is not None]
        best = next((a for a in reversed(valid) if not a.issues), valid[-1] if valid else None)
        return Routed(best.extracted if best else None, attempts, best)

    def _ask(self, model: str, role: str, reason: str, attachment: Attachment, attempts: list[Attempt]) -> Attempt:
        breaker = self.breaker(model)
        if not breaker.allow():
            attempt = Attempt(model, role, reason, error=f"circuit open for {model}: skipped")
            attempts.append(attempt)
            log.warning("Skipped %s: circuit open", model, extra={"event": "llm_route", "llm_model": model, "role": role})
            return attempt
        for n in range(self.retries + 1):
            attempt = Attempt(model, role, reason if n == 0 else f"{reason} (retry {n})")
            attempts.append(attempt)
            try:
                call = self.on_call or (lambda p, a, m, n: p.generate_json(self.prompt.text, [a], json_schema(self.prompt.version), m))
                attempt.result = call(self.provider, attachment, model, n + 1)
            except LLMError as exc:
                attempt.error = str(exc)
                breaker.record_failure()
                if not exc.retryable or n == self.retries or not breaker.allow():
                    return attempt
                self.sleep(self.backoff_s * 2 ** n)  # 2 s, 4 s, ...
                continue
            breaker.record_success()
            try:
                attempt.extracted = ExtractedInvoice.model_validate(json.loads(attempt.result.text))
                if not self.prompt.reports_instructions:
                    attempt.extracted.document_instructions = []
                attempt.issues = quality_issues(attempt.extracted)
            except (json.JSONDecodeError, ValidationError) as exc:
                # The model answered, but not in the agreed shape. Retrying the same
                # model at temperature 0 rarely helps; escalation might.
                attempt.error = f"Invalid model output: {str(exc)[:300]}"
            log.info("Model answered", extra={
                "event": "llm_route", "llm_model": model, "role": role, "reason": attempt.reason,
                "quality_issues": attempt.issues, "valid": attempt.extracted is not None,
            })
            return attempt
        return attempt
