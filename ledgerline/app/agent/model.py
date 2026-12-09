"""The model behind the agent (guide Chapter 10).

The runner speaks one small interface, `next_turn(system, history, tools)`;
adapters translate it for a provider. History is kept as plain JSON, in the
provider's own shape, so it can be checkpointed in the database and handed
back unchanged after a crash or a pause. (Gemini 3 requires that: each
function call carries an opaque "thought signature" that must be returned
with it, or the next request fails.)

FakeAgentModel is a fixed, rule-based investigator. It costs nothing and does
the same thing every time: for tests, offline demos and CI. It is not a model;
it shows the plumbing.
"""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from app.agent.tools import Tool
from app.llm.base import LLMError
from app.llm.pricing import cost_usd


@dataclass
class ToolCall:
    id: str                 # ours if the provider gave none; used to match results and proposals
    name: str
    args: dict
    provider_id: str | None = None


@dataclass
class ModelTurn:
    content: dict                     # the model's message, exactly as the provider returned it
    calls: list[ToolCall]
    text: str | None
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: Decimal | None = None
    latency_ms: int = 0


class AgentModel(Protocol):
    provider: str
    model: str

    def next_turn(self, system: str, history: list[dict], tools: list[Tool]) -> ModelTurn: ...


def user_message(text: str) -> dict:
    return {"role": "user", "parts": [{"text": text}]}


def tool_results_message(results: list[tuple[ToolCall, dict]]) -> dict:
    """One message carrying every result for the calls of the previous turn, in order."""
    return {"role": "user", "parts": [
        {"function_response": {**({"id": c.provider_id} if c.provider_id else {}), "name": c.name, "response": r}}
        for c, r in results
    ]}


def calls_in(content: dict) -> list[ToolCall]:
    """The tool calls in a stored model message (used again when resuming)."""
    calls = []
    for i, part in enumerate(content.get("parts") or []):
        fc = part.get("function_call")
        if fc:
            calls.append(ToolCall(id=fc.get("id") or f"{content.get('_turn', 't')}-{i}", name=fc["name"],
                                  args=fc.get("args") or {}, provider_id=fc.get("id")))
    return calls


# ---------------------------------------------------------------- Gemini


class GeminiAgentModel:
    provider = "gemini"

    def __init__(self, api_key: str, model: str, timeout_s: int = 120):
        from google import genai
        from google.genai import types

        self._types = types
        self._client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=timeout_s * 1000))
        self.model = model

    def next_turn(self, system: str, history: list[dict], tools: list[Tool]) -> ModelTurn:
        from google.genai import errors

        types = self._types
        contents = [types.Content.model_validate({k: v for k, v in h.items() if not k.startswith("_")})
                    for h in history]
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=[_declaration(types, t) for t in tools])],
            # We run the tools ourselves, one checked step at a time: never let the SDK do it.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        started = time.monotonic()
        try:
            response = self._client.models.generate_content(model=self.model, contents=contents, config=config)
        except errors.APIError as exc:
            code = getattr(exc, "code", None) or 0
            raise LLMError(f"Gemini API error {code}: {exc}", retryable=code == 429 or code >= 500) from exc
        latency_ms = int((time.monotonic() - started) * 1000)
        if not response.candidates or response.candidates[0].content is None:
            raise LLMError("Gemini returned no content.", retryable=True)

        content = response.candidates[0].content.model_dump(mode="json", exclude_none=True)
        content["_turn"] = uuid.uuid4().hex[:8]  # ours, for stable call IDs; stripped before sending
        usage = response.usage_metadata
        input_tokens = usage.prompt_token_count if usage else None
        output_tokens = ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else None
        text = "".join(p.get("text", "") for p in content.get("parts", []) if not p.get("thought")) or None
        return ModelTurn(content, calls_in(content), text, self.model, input_tokens, output_tokens,
                         cost_usd(self.model, input_tokens, output_tokens, datetime.now(UTC).date()), latency_ms)


def _declaration(types, t: Tool):
    if not t.parameters["properties"]:  # no arguments: declare none, rather than an empty object
        return types.FunctionDeclaration(name=t.name, description=t.description)
    schema = {k: v for k, v in t.parameters.items() if not (k == "required" and not v)}
    return types.FunctionDeclaration(name=t.name, description=t.description, parameters_json_schema=schema)


# ---------------------------------------------------------------- the fake


class FakeAgentModel:
    """Investigates like a careful checklist: look at the invoice, look up what
    its flags point to, ask the vendor about arithmetic it can't explain, then
    recommend. Tests can instead give it a `script` of turns to play back."""

    provider = "fake"

    def __init__(self, model: str = "fake-agent", script: list[list[tuple[str, dict]] | str] | None = None,
                 delay_seconds: float = 0):
        self.model, self.script, self.delay = model, script, delay_seconds

    def next_turn(self, system: str, history: list[dict], tools: list[Tool]) -> ModelTurn:
        if self.delay:
            time.sleep(self.delay)
        model_turns = sum(1 for h in history if h["role"] == "model")
        planned = self.script[model_turns] if self.script and model_turns < len(self.script) else \
            self._plan(history) if self.script is None else "Done."
        if isinstance(planned, str):
            content = {"role": "model", "parts": [{"text": planned}]}
        else:
            content = {"role": "model", "parts": [
                {"function_call": {"id": f"fake-{model_turns}-{i}", "name": n, "args": a}}
                for i, (n, a) in enumerate(planned)]}
        return ModelTurn(content, calls_in(content), planned if isinstance(planned, str) else None, self.model,
                         input_tokens=0, output_tokens=0, cost_usd=Decimal(0), latency_ms=int(self.delay * 1000))

    @staticmethod
    def _results(history: list[dict]) -> dict[str, dict]:
        out = {}
        for h in history:
            for part in h.get("parts", []):
                fr = part.get("function_response")
                if fr:
                    out[fr["name"]] = fr["response"]
        return out

    def _plan(self, history: list[dict]):
        seen = self._results(history)
        if "get_invoice" not in seen:
            return [("get_invoice", {})]
        inv = seen["get_invoice"].get("result", seen["get_invoice"])
        codes = {f["code"] for f in inv.get("flags", [])}
        lookups = []
        if inv.get("po_number") and codes & {"po_not_found", "po_vendor_mismatch", "po_amount_mismatch",
                                             "gstin_differs_from_po_vendor"} and "get_purchase_order" not in seen:
            lookups.append(("get_purchase_order", {"po_number": inv["po_number"]}))
        if codes & {"duplicate_invoice_number", "possible_duplicate"} and "find_similar_invoices" not in seen:
            lookups.append(("find_similar_invoices", {}))
        if inv.get("vendor_tax_id") and codes & {"unknown_vendor", "gstin_differs_from_po_vendor"} \
                and "find_vendor" not in seen:
            lookups.append(("find_vendor", {"gstin": inv["vendor_tax_id"]}))
        gstin_doubt = bool(codes & {"unknown_vendor", "gstin_differs_from_po_vendor"})
        if (inv.get("document_signals") or gstin_doubt) and "read_document_text" not in seen:
            lookups.append(("read_document_text", {}))
        if lookups:
            return lookups
        # A GSTIN the document doesn't print, where it prints the PO vendor's: a misread.
        doc = ((seen.get("read_document_text") or {}).get("result") or {}).get("untrusted_document_text") or ""
        po_gstin = ((seen.get("get_purchase_order") or {}).get("result") or {}).get("vendor_tax_id")
        if gstin_doubt and po_gstin and po_gstin in doc and (inv.get("vendor_tax_id") or "") not in doc \
                and "propose_field_correction" not in seen:
            return [("propose_field_correction", {"field": "vendor_tax_id", "value": po_gstin,
                                                  "evidence": f"The document prints GSTIN {po_gstin}, the PO vendor's; "
                                                              f"{inv.get('vendor_tax_id')} doesn't appear in it."})]
        if "total_mismatch" in codes and "propose_vendor_email" not in seen:
            return [("propose_vendor_email", {
                "subject": f"Invoice {inv.get('invoice_number')}: total doesn't match",
                "body": (f"Hello,\n\nOn invoice {inv.get('invoice_number')} the subtotal plus tax doesn't add up to "
                         f"the total of {inv.get('total')}. Could you send a corrected invoice or confirm the "
                         "amount due?\n\nThank you,\nAccounts payable"),
            })]
        errors = [f for f in inv.get("flags", []) if f["severity"] == "error"]
        if codes & {"duplicate_invoice_number"}:
            rec, why = "reject", ["Same invoice number as an earlier invoice from this vendor."]
        elif errors:
            rec, why = "hold", [f["message"] for f in errors][:4]
        else:
            rec, why = "approve", ["No errors found by the checks."]
        return [("finish", {"recommendation": rec, "summary": f"Checklist review: {len(errors)} error flag(s).",
                            "reasons": why})]


def model_for(provider: str, model: str, api_key: str | None, fake_delay: float = 0) -> AgentModel:
    if provider == "gemini":
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is needed for the agent with LLM_PROVIDER=gemini.")
        return GeminiAgentModel(api_key, model)
    if provider == "fake":
        return FakeAgentModel(delay_seconds=fake_delay)
    raise RuntimeError(f"Unknown agent provider {provider!r}")


def canonical(name: str, args: dict) -> str:
    return name + json.dumps(args, sort_keys=True, default=str)


__all__ = ["AgentModel", "FakeAgentModel", "GeminiAgentModel", "ModelTurn", "ToolCall", "calls_in",
           "canonical", "model_for", "tool_results_message", "user_message"]
