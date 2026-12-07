"""Deliberate failures, for seeing fallback and the circuit breaker work
(guide Chapter 9). Development only: refused when APP_ENV=production.

    LLM_FAULTS="gemini-3.5-flash-lite:503"         every call to that model fails with 503
    LLM_FAULTS="gemini-3.5-flash-lite:429:0.5"     half of them fail with 429
    LLM_FAULTS="*:timeout:0.2"                     a fifth of all calls time out

Codes 429, 500, 503 and "timeout" are retryable; 400 and 404 are not (as with Gemini).
"""

import random

from app.llm.base import Attachment, LLMError, LLMResult


def parse(spec: str) -> list[tuple[str, str, float]]:
    rules = []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        bits = part.split(":")
        if len(bits) not in (2, 3):
            raise ValueError(f"LLM_FAULTS entry {part!r}: expected model:code[:probability]")
        rules.append((bits[0], bits[1], float(bits[2]) if len(bits) == 3 else 1.0))
    return rules


class FaultyProvider:
    def __init__(self, inner, spec: str, rng: random.Random | None = None):
        self.inner, self.rules, self.rng = inner, parse(spec), rng or random.Random()
        self.name = inner.name

    def generate_json(self, prompt: str, attachments: list[Attachment], json_schema: dict, model: str) -> LLMResult:
        for target, code, probability in self.rules:
            if target in ("*", model) and self.rng.random() < probability:
                if code == "timeout":
                    raise LLMError(f"Injected fault: {model} timed out", retryable=True)
                status = int(code)
                raise LLMError(f"Injected fault: {self.name} API error {status} for {model}",
                               retryable=status == 429 or status >= 500)
        return self.inner.generate_json(prompt, attachments, json_schema, model)
