"""What to work on next, for your kind of product (guide Chapter 15).

    python scripts/readiness.py --type saas,ai                  # this repository
    python scripts/readiness.py --type consumer --path ../other-app
    python scripts/readiness.py --list-types

Looks through a repository for evidence of each practice in the guide (a file,
a setting, a pattern in code or CI) and sorts what's missing by how much it
matters *for that kind of product*: now, soon, later, or not at all. Several
types combine (an AI feature in a B2B SaaS: --type saas,ai); each practice
takes the most urgent of them.

Evidence is a heuristic: a file existing doesn't mean the practice works, and
a practice done differently may not be found. Read every ✗ as a question, not
a verdict. Standard library only; reads, never writes.
"""

# ruff: noqa: E501  (the CHECKS table reads better one practice per line)
import argparse
import json
import os
import re
import sys
from pathlib import Path

TYPES = {
    "saas": "B2B SaaS: companies pay, their staff use it",
    "consumer": "Consumer app: individuals, many of them, often free",
    "ai": "AI / LLM product or feature (combine with another type)",
    "marketplace": "Marketplace: two sides, money moves between them",
    "api": "API or developer tool: other software is the user",
    "internal": "Internal tool: your own company's staff",
    "regulated": "Regulated: payments, lending, health (combine with another type)",
}
ORDER = list(TYPES)

# Priority per type, in ORDER: N now, S soon, L later, - not needed.
#   id, chapter, practice, priorities, evidence: paths (regex on the file's path)
#   and/or code (regex on the contents of code and config files, not Markdown).
CHECKS = [
    # Chapters 1-2: something that runs, the same way everywhere
    ("tests", 1, "Automated tests", "NNNNNNN", {"paths": r"(^|/)(test_[^/]+\.py|[^/]+_test\.(py|go)|[^/]+\.(test|spec)\.[jt]sx?)$"}),
    ("readme", 1, "A README that says how to run it", "NNNNNNN", {"paths": r"(^|/)README(\.md)?$"}),
    ("env_config", 2, "Settings from the environment, with an example file", "NNNNNNN", {"paths": r"(^|/)\.env\.example$"}),
    ("container", 2, "Built as a container image", "SSSSSLS", {"paths": r"(^|/)(Dockerfile|Containerfile)$"}),
    ("health", 2, "A health/readiness endpoint", "NNNNNSN", {"code": r"[\"'](/healthz|/readyz|/health|/livez)[\"']"}),
    ("ci", 2, "CI runs the checks on every change", "NNNNNSN", {"paths": r"^(\.github/workflows/[^/]+\.ya?ml|\.gitlab-ci\.yml|\.circleci/config\.yml)$"}),
    # Chapter 3: seeing what it does
    ("logs", 3, "Structured (JSON) logs", "NNNNNSN", {"code": r"(LOG_FORMAT|JsonFormatter|structlog|python-json-logger|pino\b|zap\.New)"}),
    ("telemetry", 3, "Traces and metrics", "SSSSSLS", {"code": r"(opentelemetry|prometheus_client|prom-client)"}),
    ("alerts", 3, "Alerts that reach a person", "NNNNNSN", {"code": r"(aws_cloudwatch_metric_alarm|PrometheusRule|alertmanager|google_monitoring_alert_policy)"}),
    ("errors", 3, "Error tracking", "NNNNNSN", {"code": r"(sentry[_-]sdk|@sentry/|bugsnag|rollbar)"}),
    # Chapter 4: environments
    ("iac", 4, "Infrastructure as code", "SSSSSLN", {"paths": r"\.(tf|tf\.json)$|(^|/)(Pulumi\.ya?ml|cdk\.json)$"}),
    ("environments", 4, "Separate staging and production", "SSSSSLN", {"paths": r"(^|/)staging/.+\.(tf|ya?ml|json)$"}),
    # Chapter 5: data
    ("migrations", 5, "Versioned schema migrations", "NNNNNNN", {"paths": r"(alembic/versions|migrations/versions|prisma/migrations|db/migrate|migrations)/[^/]+\.(py|sql|rb|ts)$"}),
    ("backups", 5, "Automated backups with a retention you chose", "NNNNNNN", {"code": r"(backup_retention_period|point_in_time_recovery|PointInTimeRecovery|backup_policy)"}),
    ("restore", 5, "A restore that has actually been tested", "SSSSSLN", {"paths": r"(^|/)(restore|backup)_?drill[^/]*\.(py|sh|ps1)$"}),
    # Chapter 6: work that takes time
    ("queue", 6, "Slow work on a queue, not in the request", "SSNSSLS", {"code": r"(aws_sqs_queue|celery|\brq\b|bullmq|sidekiq|pgmq)"}),
    ("dead_letters", 6, "Dead letters for jobs that keep failing", "SSSSSLS", {"code": r"(redrive_policy|dead.?letter)"}),
    # Chapter 7: identity and isolation
    ("idp", 7, "Sign-in through an identity provider", "NNSNSNN", {"code": r"(openid-configuration|OIDC_DISCOVERY|oidc_discovery|cognito|auth0|@clerk/|supabase\.auth)", "not_in": r"^\.github/"}),
    ("isolation", 7, "Each customer's data isolated (RLS or enforced scoping)", "NNNNNSN", {"code": r"(ENABLE ROW LEVEL SECURITY|CREATE POLICY|row_level_security)"}),
    # Chapter 8: security
    ("rate_limits", 8, "Rate limits", "NNNNNLN", {"code": r"(RATE_LIMITS|rate_limit|ratelimit|slowapi|express-rate-limit)"}),
    ("secret_scan", 8, "Secret scanning in CI", "NNNNNNN", {"code": r"(gitleaks|trufflehog|detect-secrets)", "in": r"^\.github/workflows/|\.gitlab-ci"}),
    ("dependency_scan", 8, "Dependency updates and vulnerability scans", "NNNNNSN", {"paths": r"(^|/)(dependabot\.yml|renovate\.json)$", "code": r"(pip-audit|npm audit|snyk|osv-scanner)"}),
    ("headers", 8, "Security headers (CSP, HSTS)", "NNSNSSN", {"code": r"(Content-Security-Policy|Strict-Transport-Security)"}),
    ("encryption", 8, "Sensitive fields encrypted, keys outside the code", "SSSSSLN", {"code": r"(Fernet|aws_kms_key|kms_key_id|encrypt\()"}),
    ("signing", 8, "Signed images / build provenance", "LLLLL-S", {"code": r"(cosign|sigstore|attest-build-provenance|slsa)"}),
    # Chapters 9-10: models and agents
    ("evals", 9, "Evals gate model and prompt changes", "--N----", {"paths": r"(^|/)[^/]*evals?[^/]*\.(py|ts|ya?ml)$"}),
    ("injection", 9, "Prompt-injection defences", "--N----", {"code": r"(prompt.?injection|injection_flags|possible_prompt_injection)"}),
    ("llm_cost", 9, "Model cost tracked per call", "--N----", {"code": r"(cost_usd|usage_metadata|input_tokens|prompt_tokens)"}),
    ("approval", 10, "People approve what agents propose", "--S---S", {"code": r"(waiting_for_approval|requires_approval|human_in_the_loop)"}),
    # Chapter 11: reliability
    ("slos", 11, "SLOs with burn-rate alerts", "SSSSNLS", {"code": r"burn.?rate"}),
    ("load_test", 11, "A load test you've run", "SNSSS-S", {"code": r"(locust|\bk6\b|artillery|upload_many|vegeta)"}),
    # Chapter 12: cost
    ("metering", 12, "Usage metered from a ledger", "S-SSN-L", {"code": r"(usage_events|usage_records|metering)"}),
    ("budgets", 12, "Cloud budgets and anomaly alerts", "NNNNNSN", {"code": r"(aws_budgets_budget|aws_ce_anomaly|google_billing_budget|azurerm_consumption_budget)"}),
    ("payments", 12, "Payment webhooks verified and idempotent", "LS-NS-S", {"code": r"(stripe\.Webhook|construct_event|razorpay.*verify|verify_webhook_signature)"}),
    # Chapter 13: enterprise and privacy
    ("sso", 13, "Customer SSO (their identity provider)", "S--LS-S", {"code": r"(sso_connections|saml|SSOConnection)"}),
    ("audit_log", 13, "An append-only audit log", "NLSNSSN", {"code": r"(audit_events|audit_log|AuditEvent)"}),
    ("audit_export", 13, "Audit log export customers can verify", "L---L-S", {"code": r"(audit_export|export_audit)"}),
    ("deletion", 13, "Data export and deletion on request", "SNSNSLN", {"code": r"(request.?deletion|delete_account|purge_tenant|right.to.erasure|tenant_data)"}),
    # Product-specific
    ("abuse", 15, "Abuse and spam controls (captcha, moderation)", "LNSNS-S", {"code": r"(captcha|turnstile|recaptcha|hcaptcha|moderation)"}),
    ("analytics", 15, "Product analytics (what people actually do)", "SNSNSLS", {"code": r"(posthog|mixpanel|amplitude|segment\.io|analytics\.track)"}),
    ("cdn", 15, "Static assets and pages cached at the edge", "LNLSS-L", {"code": r"(aws_cloudfront_distribution|cloudflare_zone|fastly_service|vercel\.json)"}),
    ("api_versions", 15, "A versioned public API", "L-LLN-L", {"code": r"(@\w+\.(get|post|put|patch|delete|route)|router\.\w+|app\.(get|post))\(\s*[\"']/(api/)?v[0-9]+/"}),
    ("api_keys", 15, "API keys customers can create and revoke", "L-LLN-L", {"code": r"(api_keys|x-api-key|ApiKey\b)"}),
    ("flags", 15, "Feature flags", "LSLSL-L", {"code": r"(launchdarkly|unleash|growthbook|feature_flag|flagsmith)"}),
    # Chapter 14: team
    ("branch_rules", 14, "Main changes only by pull request, checks required", "SSSSSSN", {"paths": r"^\.github/rulesets/[^/]+\.json$"}),
    ("codeowners", 14, "Code owners for risky paths", "LLLLLLS", {"paths": r"(^|/)CODEOWNERS$"}),
    ("runbooks", 14, "Runbooks linked from alerts", "SSSSSLS", {"paths": r"(^|/)runbooks/[^/]+\.md$"}),
    ("postmortems", 14, "Blameless postmortems", "SSSSSLS", {"paths": r"(^|/)(incidents|postmortems)/[^/]+\.md$"}),
    ("adrs", 14, "Decision records", "LLLLLLS", {"paths": r"(^|/)(adr|decisions)/[0-9]{4}[^/]*\.md$"}),
    ("setup", 14, "One-command setup for a new developer", "SSSSSSS", {"paths": r"(^|/)(setup\.(sh|ps1)|devcontainer\.json)$"}),
    ("delivery_metrics", 14, "Delivery metrics you look at", "LLLLLLL", {"paths": r"(^|/)dora[^/]*\.py$"}),
]

LEVEL = {"N": "now", "S": "soon", "L": "later"}
RANK = {"N": 0, "S": 1, "L": 2, "-": 3}
SKIP_DIRS = {".git", "node_modules", ".terraform", "__pycache__", ".venv", "venv", "dist", "build",
             "guide", "data", ".pytest_cache", ".ruff_cache"}
CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rb", ".java", ".kt", ".cs", ".rs",
                 ".tf", ".yml", ".yaml", ".json", ".toml", ".sql", ".sh", ".ps1", ".html", ".txt",
                 ".in", ".cfg", ".ini", ".hcl", ".tftpl"}
SELF = Path(__file__).name


def files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            yield p.relative_to(root).as_posix(), p


def scan(root: Path) -> dict[str, str]:
    """For each check, the first file that's evidence for it."""
    found: dict[str, str] = {}
    compiled = [(cid, ev, re.compile(ev["paths"]) if "paths" in ev else None,
                 re.compile(ev["code"]) if "code" in ev else None,
                 re.compile(ev["in"]) if "in" in ev else None,
                 re.compile(ev["not_in"]) if "not_in" in ev else None) for cid, _, _, _, ev in CHECKS]
    for rel, path in files(root):
        # Never read local secrets files (.env is the developer's, not the repository's).
        if path.name == SELF or (path.name.startswith(".env") and path.name != ".env.example"):
            continue
        text = None
        for cid, _, path_re, code_re, in_re, not_in_re in compiled:
            if cid in found:
                continue
            if path_re and path_re.search(rel):
                found[cid] = rel
                continue
            if (code_re and path.suffix in CODE_SUFFIXES and (not in_re or in_re.search(rel))
                    and not (not_in_re and not_in_re.search(rel))):
                if text is None:
                    try:
                        if path.stat().st_size > 1_000_000:
                            text = ""
                        else:
                            text = path.read_text(encoding="utf-8", errors="ignore")
                    except OSError:
                        text = ""
                m = code_re.search(text)
                if m:
                    line = text.count("\n", 0, m.start()) + 1
                    found[cid] = f"{rel}:{line}"
    return found


def priority(prios: str, types: list[str]) -> str:
    return min((prios[ORDER.index(t)] for t in types), key=RANK.__getitem__)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--type", help="one or more of: " + ", ".join(ORDER) + " (comma-separated)")
    ap.add_argument("--path", default=".", help="the repository (default: here)")
    ap.add_argument("--json", help="also write the result as JSON to this file")
    ap.add_argument("--list-types", action="store_true")
    a = ap.parse_args()
    if a.list_types or not a.type:
        for t, d in TYPES.items():
            print(f"  {t:<12} {d}")
        return 0 if a.list_types else 2
    types = [t.strip() for t in a.type.split(",") if t.strip()]
    bad = [t for t in types if t not in TYPES]
    if bad:
        print(f"Unknown type: {', '.join(bad)}. Choose from: {', '.join(ORDER)}", file=sys.stderr)
        return 2
    root = Path(a.path).resolve()
    if not root.is_dir():
        print(f"Not a folder: {root}", file=sys.stderr)
        return 2

    found = scan(root)
    rows = []
    for cid, chapter, label, prios, _ in CHECKS:
        p = priority(prios, types)
        if p != "-":
            rows.append({"id": cid, "chapter": chapter, "practice": label, "priority": LEVEL[p],
                         "found": cid in found, "evidence": found.get(cid)})

    print(f"Readiness of {root.name} as: {', '.join(TYPES[t].split(':')[0] for t in types)}")
    for level in ("now", "soon", "later"):
        group = [r for r in rows if r["priority"] == level]
        if not group:
            continue
        have = sum(r["found"] for r in group)
        print(f"\n{level.upper()}  {have} of {len(group)}")
        for r in sorted(group, key=lambda r: (r["found"], r["chapter"])):
            mark = "✓" if r["found"] else "✗"
            where = r["evidence"] if r["found"] else ""
            print(f"  {mark} {r['practice']:<55} ch {r['chapter']:<3} {where}")
    missing_now = [r for r in rows if r["priority"] == "now" and not r["found"]]
    print()
    if missing_now:
        print("Next: " + "; ".join(f"{r['practice']} (ch {r['chapter']})" for r in missing_now[:3]))
    else:
        nxt = [r for r in rows if r["priority"] == "soon" and not r["found"]]
        print("Everything marked 'now' has evidence." + (
            f" Next: {nxt[0]['practice']} (ch {nxt[0]['chapter']})." if nxt else ""))
    print("Evidence is a heuristic: read each ✗ as a question, not a verdict.")
    if a.json:
        Path(a.json).write_text(json.dumps({"path": str(root), "types": types, "checks": rows}, indent=2),
                                encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
