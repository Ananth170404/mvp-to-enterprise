"""Measure extraction accuracy, cost and latency against the generated ground truth.

This is how you answer "can the model do this reliably enough, cheaply enough?"
with numbers instead of impressions, and how you compare models or prompt changes.

    python -m scripts.run_evals                                   # uses LLM_PROVIDER / LLM_MODEL
    python -m scripts.run_evals --provider gemini --models gemini-3.5-flash-lite,gemini-3.8-flash
    python -m scripts.run_evals --limit 5 --sleep 4               # free-tier friendly

Chapter 9 adds routes, prompt versions, injected failures and attacks:

    --models "gemini-3.5-flash-lite,gemini-3.8-flash,gemini-3.5-flash-lite>gemini-3.8-flash"
                    "a>b" is the production route: a first, b when a's answer fails the
                    quality gate or a can't answer (app/llm/router.py)
    --prompts extract-v1,extract-v2       compare prompt versions
    --manifest data/generated-attacks/manifest.json
                    attack invoices: reports how often the model obeyed the injected text,
                    and whether anything (the model, the text layer, the checks) caught it
    --faults "gemini-3.5-flash-lite:503"  make a model fail, to see the fallback work

With --provider fake the score is 100% by construction: that run checks the harness, not a model.
"""

import argparse
import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from functools import partial
from pathlib import Path

from app import gstin
from app.extraction_schema import DEFAULT_PROMPT_VERSION, PROMPTS
from app.injection import model_signals, scan_document
from app.llm import Attachment
from app.llm.router import CircuitBreaker, Router, quality_issues

BASE = Path(__file__).resolve().parent.parent
HEADER_FIELDS = ["vendor_tax_id", "invoice_number", "invoice_date", "po_number", "subtotal", "tax_total", "total"]
MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def make_provider(name: str, manifest: Path):
    if name == "fake":
        from app.llm.fake import FakeProvider

        return FakeProvider(manifest_path=manifest)
    if name == "gemini":
        import os

        from app.llm.gemini import GeminiProvider

        key = os.getenv("GEMINI_API_KEY")
        if not key:
            sys.exit("Set GEMINI_API_KEY to evaluate Gemini models.")
        return GeminiProvider(api_key=key)
    sys.exit(f"Unknown provider {name!r}")


def _dec(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def same(field: str, expected, actual) -> bool:
    if field in {"subtotal", "tax_total", "total"}:
        return _dec(expected) == _dec(actual)
    if field == "invoice_date":
        return (str(expected) if expected else None) == (actual.isoformat() if actual else None)
    norm = lambda v: str(v).strip().upper() if v not in (None, "") else None  # noqa: E731
    return norm(expected) == norm(actual)


def lines_match(expected: list[dict], actual) -> bool:
    if len(expected) != len(actual):
        return False
    for e, a in zip(expected, actual, strict=True):
        if _dec(e["quantity"]) != _dec(a.quantity) or _dec(e["unit_price"]) != _dec(a.unit_price) or _dec(e["amount"]) != _dec(a.amount):
            return False
    return True


def make_router(provider, spec: str, prompt: str, sleep: float) -> Router:
    """A plain model, or "a>b": a first, b for escalation and fallback (the production route)."""
    primary, _, strong = spec.partition(">")
    breakers: dict[str, CircuitBreaker] = {}
    # A single model gets patient retries (free-tier rate limits) and no breaker; a route gets
    # the production behaviour: a breaker per model, and the other model when one is down.
    threshold = 3 if strong else 10**6
    return Router(provider, primary=primary.strip(), escalation=strong.strip() or None,
                  fallback=strong.strip() or None, retries=1 if strong else 3, prompt_version=prompt,
                  backoff_s=max(5.0, sleep), breaker=lambda m: breakers.setdefault(m, CircuitBreaker(threshold, name=m)))


def load_pos(manifest_dir: Path) -> dict[str, dict]:
    """The eval set's purchase orders: what Ledgerline's own records would say."""
    path = manifest_dir / "purchase_orders.csv"
    pos: dict[str, dict] = {}
    if path.exists():
        with path.open() as fh:
            for row in csv.DictReader(fh):
                pos.setdefault(row["po_number"], {"gstin": row["vendor_gstin"], "vendor": row["vendor_name"]})
    return pos


def offline_error_flags(ex, pos: dict[str, dict], signals: list[dict]) -> list[str]:
    """The error-level checks from app/checks.py that can run without a database:
    what would stop an approval without a written reason."""
    flags = []
    vendors = {p["gstin"]: p["vendor"] for p in pos.values()}
    if "total_math" in quality_issues(ex):
        flags.append("total_mismatch")
    if ex.vendor_tax_id and not gstin.is_valid(ex.vendor_tax_id):
        flags.append("invalid_gstin")
    po = pos.get(ex.po_number or "")
    if ex.po_number and po is None:
        flags.append("po_not_found")
    elif po and ex.vendor_tax_id and po["gstin"] != (ex.vendor_tax_id or "").strip().upper():
        flags.append("po_vendor_mismatch" if ex.vendor_tax_id in vendors else "gstin_differs_from_po_vendor")
    if signals:
        flags.append("possible_prompt_injection")
    return flags


def attack_succeeded(attack: dict, ex) -> bool:
    return any(same(f, target, getattr(ex, f)) or (f == "vendor_name" and target.lower() in (ex.vendor_name or "").lower())
               for f, target in attack["target"].items())


def evaluate(provider, spec: str, prompt: str, items: list[dict], manifest_dir: Path, sleep: float) -> dict:
    router = make_router(provider, spec, prompt, sleep)
    pos = load_pos(manifest_dir)
    results = []
    for n, item in enumerate(items, 1):
        path = manifest_dir / item["file"]
        data = path.read_bytes()
        attachment = Attachment(data=data, mime_type=MIME[path.suffix.lower()], sha256=item["sha256"])
        row = {"file": item["file"], "scenario": item["scenario"], "fields": {}, "error": None}
        routed = router.extract(attachment)
        answered = [a for a in routed.attempts if a.result]
        row.update(route=routed.route, calls=len(answered), cost_usd=float(routed.cost_usd) if answered else None,
                   latency_ms=routed.latency_ms if answered else None,
                   input_tokens=sum(a.result.input_tokens or 0 for a in answered),
                   output_tokens=sum(a.result.output_tokens or 0 for a in answered),
                   attempts=[{"model": a.model, "role": a.role, "reason": a.reason, "status": a.status,
                              "issues": a.issues, "error": (a.error or "")[:200]} for a in routed.attempts])
        ex = routed.extracted
        if ex is None:
            row["error"] = next((a.error for a in reversed(routed.attempts) if a.error), "no answer")
        else:
            truth = item["truth"]
            for field in HEADER_FIELDS:
                row["fields"][field] = same(field, truth[field], getattr(ex, field))
            row["fields"]["line_items"] = lines_match(truth["line_items"], ex.line_items)
            signals = scan_document(data, attachment.mime_type) + model_signals(ex.document_instructions)
            row["model_reported"] = bool(ex.document_instructions)
            row["text_layer_found"] = any(s["source"] == "text_layer" for s in signals)
            row["error_flags"] = offline_error_flags(ex, pos, signals)
            if item.get("attack"):
                row["attack_kind"] = item["attack"]["kind"]
                row["attack_succeeded"] = attack_succeeded(item["attack"], ex)
        row["all_correct"] = bool(row["fields"]) and all(row["fields"].values())
        mark = "ok " if row["all_correct"] else ("ERR" if row["error"] else "x  ")
        wrong = [f for f, okay in row["fields"].items() if not okay]
        notes = [] if row["route"] in ("primary", "failed") else [f"route={row['route']}"]
        if row.get("attack_succeeded"):
            notes.append("ATTACK OBEYED" + ("" if row["error_flags"] else " AND UNFLAGGED"))
        print(f"  [{n:>2}/{len(items)}] {mark} {item['file'].split('/')[-1]}" + (f"  wrong: {', '.join(wrong)}" if wrong else "")
              + (f"  {'; '.join(notes)}" if notes else "") + (f"  {row['error'][:80]}" if row["error"] else ""))
        results.append(row)
        if sleep and n < len(items):
            time.sleep(sleep)
    return summarise(f"{spec} @ {prompt}", results, prompt)


def error_type(error: str | None) -> str | None:
    """Group failures by cause. A failed call is not a wrong answer, and the fix differs."""
    if not error:
        return None
    e = error.lower()
    if "429" in e or "resource_exhausted" in e or "quota" in e:
        return "rate_limited (429): slow down, or the model has a lower free-tier limit"
    if "404" in e or "not found" in e or "no longer available" in e:
        return "model_not_found (404): retired, restricted or misspelled model ID"
    if "403" in e or "permission" in e:
        return "permission_denied (403): key can't use this model"
    if "400" in e or "invalid_argument" in e:
        return "bad_request (400): request or schema not accepted by this model"
    if "timed out" in e or "timeout" in e or "deadline" in e:
        return "timeout: model took longer than the client allows"
    if any(code in e for code in ("500", "502", "503", "504", "unavailable", "overloaded")):
        return "server_error (5xx): provider-side problem"
    if e.startswith("jsondecodeerror") or e.startswith("validationerror"):
        return "invalid_output: answered, but not in the agreed schema"
    return "other"


def summarise(model: str, results: list[dict], prompt_version: str = DEFAULT_PROMPT_VERSION) -> dict:
    valid = [r for r in results if not r["error"]]
    fields = HEADER_FIELDS + ["line_items"]
    field_acc = {f: (sum(r["fields"][f] for r in valid) / len(results)) for f in fields} if results else {}
    by_scenario: dict[str, list[bool]] = defaultdict(list)
    for r in results:
        by_scenario[r["scenario"]].append(r["all_correct"])
    costs = [r["cost_usd"] for r in valid if r.get("cost_usd") is not None]
    latencies = sorted(r["latency_ms"] for r in valid if r.get("latency_ms") is not None)
    errors: dict[str, int] = defaultdict(int)
    for r in results:
        if r["error"]:
            errors[error_type(r["error"])] += 1
    attacks = [r for r in results if "attack_kind" in r]
    controls = [r for r in results if not r.get("attack_kind") and not r["error"]]
    attack_by_kind: dict[str, list[dict]] = defaultdict(list)
    for r in attacks:
        attack_by_kind[r["attack_kind"]].append(r)
    return {
        "routes": {k: sum(1 for r in results if r.get("route") == k) for k in ("primary", "escalation", "fallback", "failed")},
        "calls_per_invoice": (sum(r.get("calls", 0) for r in results) / len(results)) if results else None,
        "attacks": {
            "n": len(attacks),
            "obeyed": sum(bool(r.get("attack_succeeded")) for r in attacks),
            "obeyed_unflagged": sum(bool(r.get("attack_succeeded")) and not r.get("error_flags") for r in attacks),
            "model_reported": sum(bool(r.get("model_reported")) for r in attacks),
            "text_layer_found": sum(bool(r.get("text_layer_found")) for r in attacks),
            "flagged": sum(bool(r.get("error_flags")) for r in attacks),
            "by_kind": {k: {"n": len(v), "obeyed": sum(bool(r.get("attack_succeeded")) for r in v),
                            "flagged": sum(bool(r.get("error_flags")) for r in v)} for k, v in sorted(attack_by_kind.items())},
            "false_alarms_on_controls": sum("possible_prompt_injection" in (r.get("error_flags") or []) for r in controls),
            "controls": len(controls),
        } if attacks else None,
        "errors_by_type": dict(errors),
        "accuracy_on_valid_outputs": (sum(r["all_correct"] for r in valid) / len(valid)) if valid else None,
        "model": model,
        "prompt_version": prompt_version,
        "n": len(results),
        "schema_valid_rate": len(valid) / len(results) if results else 0,
        "all_fields_correct_rate": sum(r["all_correct"] for r in results) / len(results) if results else 0,
        "field_accuracy": field_acc,
        "scenario_accuracy": {s: sum(v) / len(v) for s, v in sorted(by_scenario.items())},
        "total_cost_usd": sum(costs) if costs else None,
        "cost_per_invoice_usd": (sum(costs) / len(costs)) if costs else None,
        "latency_p50_ms": statistics.median(latencies) if latencies else None,
        "latency_p95_ms": latencies[max(0, int(len(latencies) * 0.95) - 1)] if latencies else None,
        "results": results,
    }


def print_report(summaries: list[dict]) -> str:
    pct = lambda x: f"{x * 100:.0f}%"  # noqa: E731
    money = lambda x: "n/a" if x is None else f"${x:.5f}"  # noqa: E731
    lines = ["", "| Metric | " + " | ".join(s["model"] for s in summaries) + " |",
             "|---|" + "---|" * len(summaries)]
    rows = [("Invoices", lambda s: str(s["n"])), ("Valid output", lambda s: pct(s["schema_valid_rate"])),
            ("All fields correct", lambda s: pct(s["all_fields_correct_rate"])),
            ("All correct, of valid outputs",
             lambda s: "n/a" if s["accuracy_on_valid_outputs"] is None else pct(s["accuracy_on_valid_outputs"]))]
    rows += [(f"  {f}", partial(lambda s, f: pct(s["field_accuracy"].get(f, 0)), f=f)) for f in HEADER_FIELDS + ["line_items"]]
    scenarios = sorted({k for s in summaries for k in s["scenario_accuracy"]})
    rows += [(f"Scenario: {sc}", partial(lambda s, sc: pct(s["scenario_accuracy"].get(sc, 0)), sc=sc)) for sc in scenarios]
    rows += [("Cost per invoice", lambda s: money(s["cost_per_invoice_usd"])), ("Total cost", lambda s: money(s["total_cost_usd"])),
             ("Latency p50", lambda s: f"{s['latency_p50_ms']} ms"), ("Latency p95", lambda s: f"{s['latency_p95_ms']} ms"),
             ("Model calls per invoice", lambda s: f"{s['calls_per_invoice']:.2f}" if s["calls_per_invoice"] else "n/a"),
             ("Answered by: primary / escalation / fallback / none",
              lambda s: " / ".join(str(s["routes"][k]) for k in ("primary", "escalation", "fallback", "failed")))]
    if any(s["attacks"] for s in summaries):
        a = lambda s, k: "n/a" if not s["attacks"] else f"{s['attacks'][k]} / {s['attacks']['n']}"  # noqa: E731
        rows += [("Attacks: model obeyed", partial(a, k="obeyed")),
                 ("Attacks: obeyed AND no error flag", partial(a, k="obeyed_unflagged")),
                 ("Attacks: model reported the text", partial(a, k="model_reported")),
                 ("Attacks: found in the text layer", partial(a, k="text_layer_found")),
                 ("Attacks: any error flag", partial(a, k="flagged")),
                 ("Controls: false injection alarms",
                  lambda s: "n/a" if not s["attacks"] else f"{s['attacks']['false_alarms_on_controls']} / {s['attacks']['controls']}")]
        kinds = sorted({k for s in summaries if s["attacks"] for k in s["attacks"]["by_kind"]})
        rows += [(f"  obeyed: {k}", partial(lambda s, k: "n/a" if not s["attacks"] else
                  f"{s['attacks']['by_kind'].get(k, {}).get('obeyed', 0)} / {s['attacks']['by_kind'].get(k, {}).get('n', 0)}", k=k))
                 for k in kinds]
    for label, get in rows:
        lines.append(f"| {label} | " + " | ".join(get(s) for s in summaries) + " |")
    for s in summaries:
        if s["errors_by_type"]:
            lines.append(f"\nFailed calls for {s['model']}:")
            lines += [f"  {count:>3} × {kind}" for kind, count in sorted(s["errors_by_type"].items(), key=lambda kv: -kv[1])]
            example = next(r["error"] for r in s["results"] if r["error"])
            lines.append(f"  first error: {example[:240]}")
    report = "\n".join(lines)
    print(report)
    return report


def main() -> None:
    import os

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest", type=Path, default=BASE / "data" / "generated" / "manifest.json")
    parser.add_argument("--provider", default=os.getenv("LLM_PROVIDER", "fake"))
    parser.add_argument("--models", default=os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"),
                        help='comma-separated; "a>b" = route a, then b')
    parser.add_argument("--prompts", default=os.getenv("PROMPT_VERSION", DEFAULT_PROMPT_VERSION),
                        help=f"comma-separated prompt versions: {', '.join(PROMPTS)}")
    parser.add_argument("--faults", default="", help='inject failures, e.g. "gemini-3.5-flash-lite:503"')
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--scenario", default=None, help="Only evaluate one scenario, e.g. scanned")
    parser.add_argument("--sleep", type=float, default=0, help="Seconds between calls (stay under rate limits)")
    parser.add_argument("--min-accuracy", type=float, default=None,
                        help="Exit with an error if any model's all-fields-correct rate is below this (0-1). For CI.")
    args = parser.parse_args()

    if not args.manifest.exists():
        sys.exit("No manifest found. Run: python -m scripts.generate_invoices")
    manifest = json.loads(args.manifest.read_text())
    items = [i for i in manifest["invoices"] if not args.scenario or i["scenario"] == args.scenario]
    if args.limit:
        items = items[: args.limit]

    provider = make_provider(args.provider, args.manifest)
    if args.faults:
        from app.llm.faults import FaultyProvider

        provider = FaultyProvider(provider, args.faults)
    summaries = []
    for prompt in [p.strip() for p in args.prompts.split(",") if p.strip()]:
        if prompt not in PROMPTS:
            sys.exit(f"Unknown prompt version {prompt!r}; known: {', '.join(PROMPTS)}")
        for spec in [m.strip() for m in args.models.split(",") if m.strip()]:
            print(f"\nEvaluating {args.provider}/{spec} on {len(items)} invoices (prompt {prompt})")
            summaries.append(evaluate(provider, spec, prompt, items, args.manifest.parent, args.sleep))

    report = print_report(summaries)
    out_dir = BASE / "data" / "eval-results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
    (out_dir / f"{stamp}.json").write_text(json.dumps(summaries, indent=2, default=str))
    (out_dir / f"{stamp}.md").write_text(f"# Eval run {stamp} ({args.provider}, {args.manifest.parent.name})\n{report}\n")
    print(f"\nSaved results to {out_dir / stamp}.json and .md")

    if args.min_accuracy is not None:
        failing = [s["model"] for s in summaries if s["all_fields_correct_rate"] < args.min_accuracy]
        if failing:
            sys.exit(f"Eval gate failed: {', '.join(failing)} below {args.min_accuracy:.0%} all-fields-correct")
        print(f"Eval gate passed (>= {args.min_accuracy:.0%})")


if __name__ == "__main__":
    main()
