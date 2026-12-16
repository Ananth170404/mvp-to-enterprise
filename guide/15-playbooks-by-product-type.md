# Chapter 15: Playbooks by product type

> **In this chapter:** the same path from MVP to enterprise, in a different order for each kind of product. Ledgerline is a B2B SaaS with an AI feature, and the guide followed the order that suits it. A consumer app, a marketplace, an API, an internal tool or a regulated product would have done some chapters first, some much later and some never. For each type: what kills it, what to do first, what can wait, and the mistakes that type usually makes. Then the whole guide as one table, and a script that checks a repository against it.
>
> **Part 2, [Playbooks in practice](15b-playbook-demos.md),** runs that script over Ledgerline's own history: version 0, Chapter 7 and today, and then the same code judged as a different kind of product.

---

## 15.1 One path, many orders

Every chapter of this guide answers a question a real product eventually faces. What differs between products is **which question arrives first**, and that's decided by what kills each kind of product:

| Type | What usually kills it | So it does first |
|---|---|---|
| B2B SaaS | A data leak between customers; failing a security review; one big customer's bad day | Tenant isolation, audit, backups; later SSO and the enterprise list |
| Consumer | Nobody comes back; or everyone comes at once and it falls over; abuse | Analytics, onboarding, scale and cost per user, abuse controls |
| AI product | Wrong answers nobody measured; a cost per request bigger than the price | Evals, cost per call, guardrails, a person in the loop |
| Marketplace | Fraud and disputes; money in the wrong place | Payments done properly, trust and safety, an audit trail of money |
| API / dev tool | Breaking your customers' code; being down while they're up | Versioning, keys, rate limits, SLOs, docs |
| Internal tool | Nobody uses it; or it becomes critical and nobody owns it | Company sign-in, backups, an owner; little else at first |
| Regulated | A rule broken before you knew it applied | The rules first, then everything else built to show you follow them |

The questions in Chapters 1–14 don't change. A practice that's "now" for one type is "later" or "never" for another, and doing a "later" thing first isn't free: every hour on SSO for a product with no customers is an hour not spent finding them.

---

## 15.2 Five questions to place a product

Before reaching for a playbook, answer these. Most products are a mix, and the answers say which mix:

1. **Who pays, and who uses it?** Companies paying for their staff (SaaS, internal), individuals (consumer), both sides of a deal (marketplace), developers (API).
2. **What does a failure cost them?** A retry, a lost afternoon, lost money, a broken law, harm to a person.
3. **What's the shape of the load?** Steady business hours (SaaS, internal), spiky and unpredictable (consumer, launches), machine-driven and relentless (API).
4. **Whose data is it, and how sensitive?** Business records, personal data, money, health.
5. **Is there a model in the loop?** If yes, the AI playbook applies on top of whatever else it is.

Types combine. Ledgerline is **B2B SaaS + AI**; a lending app is **consumer + regulated**; an AI coding assistant sold to companies is **API + AI + SaaS**. For each practice, the most urgent of your types wins.

---

## 15.3 B2B SaaS

*Companies pay; their staff use it. Ledgerline.*

**What decides it:** trust. A customer is putting their business data in your hands, and their procurement team will check.

| Now | Soon | Later | Usually not |
|---|---|---|---|
| Tenant isolation in the database (7), backups (5), audit log of who did what (1, 13), sign-in through an IdP (7), alerts (3), CI with tests and secret scans (2, 8) | Staging and IaC (2, 4), queue for slow work (6), SLOs (11), data export and deletion (13), runbooks (14), customer SSO when the first big customer asks (13) | Signed audit export, SCIM, data residency (13), code owners, ADRs (14), payment automation (start with invoices) | Edge caching for scale, viral loops, feature-flag platforms |

**The usual mistakes**

- **Isolation by convention.** `WHERE tenant_id = ?` in every query works until one query forgets. Put it in the database (row-level security, Chapter 7) before the second customer.
- **SSO and the enterprise list too early.** Build them when a deal needs them, and not before: but know what they are, because "do you support SSO?" will come on a sales call and "yes, in two weeks" is a good answer; "what's SSO?" isn't.
- **Pricing nobody can compute.** Meter usage from day one, even before billing for it (Chapter 12), or you'll never know which customers lose you money.
- **Admin by support ticket.** Every "please add our new clerk" email is a feature request for the tenant admin page (13).

**Ledgerline's path** followed this order: isolation and audit in Chapters 1 and 7, the enterprise list in 13, process in 14. The one it took late: every query filtered by tenant from version 0, but the database only enforced it from Chapter 7 (row-level security). Fine with demo data; with a second real customer, it would have been the first thing to fix.

---

## 15.4 Consumer apps

*Individuals, often many, often not paying.*

**What decides it:** whether people come back, and whether it stays up and affordable when they do.

| Now | Soon | Later | Usually not |
|---|---|---|---|
| Product analytics (what people actually do), error tracking, sign-in (via a provider: social sign-in), per-user data isolation, rate limits and abuse controls, account deletion (privacy law), a load test before any launch, CDN for static assets, cloud budgets | Queue for slow work, feature flags for staged rollouts, SLOs, payments (in-app purchase or subscriptions) with verified webhooks | Audit logs (mostly for your own support), ADRs, delivery metrics | Customer SSO, tenant admin, audit export, SCIM |

**The usual mistakes**

- **No analytics until after launch.** You can't fix a funnel you can't see. Product events (sign-up, first success, return visit) belong in version 0.
- **Load-testing after the launch post.** Consumer traffic is spiky: a mention can bring a month of traffic in an hour. Know the breaking point (Chapter 11) and the cost of a million requests (Chapter 12) beforehand.
- **Abuse as an afterthought.** Free sign-up means bots, spam and fake accounts on the first day anyone notices you. Rate limits, a captcha on sign-up, moderation for anything users publish.
- **Cost per user ignored.** A free user costs storage, bandwidth and, with AI, model calls. Know it before it's multiplied by a hundred thousand.
- **Privacy law treated as B2B's problem.** Consumer apps hold personal data by definition. Deletion and export on request are table stakes (India's DPDP Act, the EU's GDPR, California's CCPA).

---

## 15.5 AI products (an overlay)

*Any product where a model's output matters. Combine with the type it's sold as.*

**What decides it:** whether the answers are right often enough, and cheap enough, and what happens when they aren't.

| Now | Soon | Later |
|---|---|---|
| An eval set and a harness, run before any model or prompt change (9); cost recorded per call (9, 12); input treated as untrusted (prompt injection, 9); output validated against a schema; model calls on a queue, not in the request: they take seconds (6); timeouts and a fallback model | A person approves what agents propose (10); per-tenant/per-user spend limits (12); model routing, cheap first (9); dead letters for failed extractions | Agent evals over trajectories (10); fine-tuning (only with evals proving the gain); an MCP or API surface for other agents |

**The usual mistakes**

- **Vibes instead of evals.** "It looked better on the three examples I tried" is how regressions ship. Chapter 9's harness ran 30 invoices on every change; that's the minimum.
- **Pricing that loses money per request.** A model call can cost more than a customer pays for that action. Measure cost per unit of value (per invoice, per answer) before choosing a price.
- **Agents with write access and no brakes.** Let agents propose; let people approve anything that sends money, emails customers or deletes (Chapter 10).
- **One provider, no fallback.** Providers have bad hours (Chapter 12's demo hit "model overloaded" at 503). A second model or a queue that waits it out.
- **Real customer data in a free tier.** Free API tiers may train on what you send. Synthetic data until the contract says otherwise (this guide's rule throughout).

The EU AI Act's obligations for high-risk systems (hiring, credit, education and similar uses) now apply from 2 December 2027, after the 2026 "Digital Omnibus" postponed the original August 2026 date. If your AI makes or shapes decisions about people in those areas, that's a regulated product too.

---

## 15.6 Marketplaces

*Two sides, and money or trust moves between them.*

**What decides it:** whether both sides trust it enough to transact, and whether the money is always right.

| Now | Soon | Later | Usually not |
|---|---|---|---|
| Payments through a provider (never card numbers on your servers), webhooks verified and idempotent, an append-only ledger of money movements, audit log, abuse and fraud controls, identity checks for the side that gets paid, analytics on both sides, account deletion (both sides are people with privacy rights) | Disputes and refunds as a workflow, queue for payouts and notifications, SLOs on checkout, search that stays fast | SSO for business sellers, public API for large sellers | Most of the enterprise list |

**The usual mistakes**

- **Balances as a number you update.** Money should be an insert-only ledger (the same idea as Chapter 12's `usage_events`): every balance is a sum, every change has a reason, nothing is overwritten.
- **Trusting the webhook.** Verify the signature, handle it twice without paying twice (idempotency keys), and reconcile against the provider's records daily.
- **Building for one side.** Analytics, support and trust tools for both buyers and sellers.
- **Becoming a payments company by accident.** Holding other people's money can make you a regulated entity (payment aggregator rules in India, money transmission in the US). Use a provider's marketplace product, and ask a lawyer before holding funds.

---

## 15.7 APIs and developer tools

*Other software is the user; developers are the customer.*

**What decides it:** never breaking their code, and being up when they are.

| Now | Soon | Later | Usually not |
|---|---|---|---|
| Versioned endpoints (`/v1/`), API keys customers create and revoke, per-key rate limits with clear 429s, SLOs from day one (your outage is their outage), usage metering (usage-based pricing is the norm), docs and examples, idempotency keys on writes | Status page, webhooks with retries and signatures, SDKs, audit log of key use, SSO for the dashboard when teams buy | Data residency, private networking | Consumer-style analytics, feature flags visible to users |

**The usual mistakes**

- **Changing a response shape.** Adding a field is fine; renaming one breaks thousands of integrations you can't see. Version, announce deprecations with dates, and keep old versions running.
- **Rate limits without a contract.** Publish them, return `Retry-After`, and give big customers higher limits deliberately, not by accident.
- **Errors that don't help.** A developer at 2 a.m. needs `{"error": "invoice_number is required", "field": "invoice_number"}`, not `500`.
- **Measuring requests, not customers.** One customer's runaway loop can be 90% of your traffic and cost. Meter and alert per key.

---

## 15.8 Internal tools

*Your own company's staff; no revenue of its own.*

**What decides it:** whether people use it instead of the spreadsheet, and what happens the day it becomes critical.

| Now | Soon | Later | Usually not |
|---|---|---|---|
| Company sign-in (the company's IdP: one place to remove leavers), backups, migrations, tests, an owner's name in the README | CI, error tracking, a health check and an alert once others depend on it, audit log if it touches money or people's data | IaC, staging, runbooks, if it becomes critical | Multi-tenancy, pricing, metering, customer SSO, abuse controls, edge caching |

**The usual mistakes**

- **No owner.** The internal tool built by someone who left is the classic outage. Name an owner; give it a runbook when it starts to matter.
- **Shared admin passwords.** Company SSO from the start costs an afternoon and solves leavers forever.
- **Not noticing it became critical.** When a team can't work without it, it gets the "soon" column: alerts, backups tested, staging.
- **Over-building.** Most of this guide is for products that strangers pay for. An internal tool for twenty people needs Chapters 1, 2, 5 and 7, and a sense of when that's no longer true.

---

## 15.9 Regulated products (an overlay)

*Payments, lending, insurance, health, children's data, or AI making decisions about people.*

**What decides it:** showing, at any time, that you follow rules you may not have chosen. *Not legal advice: the specific rules depend on your country, your licence and your customers. A lawyer who knows your sector is part of the stack.*

| Now | Soon | Later |
|---|---|---|
| Know which rules apply (before writing code); personal data mapped (what, where, why, how long); encryption of sensitive fields with keys outside the code (8, 13); audit log that can't be edited (1, 13); access by role, reviewed; backups with tested restores (5); branch rules, IaC, separate environments: changes provable | Runbooks and postmortems (14); retention and deletion schedules (13); vendor and sub-processor list; incident notification procedures (time limits are often hours, not days); penetration test | Certifications the market expects (SOC 2, ISO 27001, PCI DSS for card data, HIPAA in US health); data residency |

**The usual mistakes**

- **Discovering the rule after building.** Card data (PCI DSS) is the classic: store card numbers yourself and you're in scope for hundreds of controls. Use a provider's hosted fields and you're mostly not.
- **Logs full of personal data.** Every log line with a name, an account number or a diagnosis is personal data you now retain. Log IDs, not content (Ledgerline's rule since Chapter 3).
- **No evidence.** A control you can't show didn't happen, as far as an auditor is concerned. That's why this guide keeps ending in signed exports, certificates and postmortems: they're evidence by construction.

**Dates worth knowing (as of December 2026):**

- **India, DPDP Act 2023:** the Rules were notified on 13 November 2025, with a phased timeline. Consent manager registration from November 2026, and most obligations on data fiduciaries (notice, security safeguards, breach reporting, retention and erasure) from May 2027.
- **EU AI Act:** high-risk obligations from 2 December 2027 (Annex III uses: employment, credit, education and others), and 2 August 2028 for AI embedded in regulated products.

---

## 15.10 The whole guide, by product type

Every practice in the guide, and when each type needs it. The ones marked 15 aren't from earlier chapters: they're the type-specific practices from this chapter. The same table is in [`scripts/readiness.py`](../ledgerline/scripts/readiness.py), which checks a repository against it (15.11).

| Practice | Ch | SaaS | Consumer | AI | Marketplace | API | Internal | Regulated |
|---|---|---|---|---|---|---|---|---|
| Automated tests | 1 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| A README that says how to run it | 1 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| Settings from the environment, with an example file | 2 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| Built as a container image | 2 | soon | soon | soon | soon | soon | later | soon |
| A health/readiness endpoint | 2 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| CI runs the checks on every change | 2 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Structured (JSON) logs | 3 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Traces and metrics | 3 | soon | soon | soon | soon | soon | later | soon |
| Alerts that reach a person | 3 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Error tracking | 3 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Infrastructure as code | 4 | soon | soon | soon | soon | soon | later | **now** |
| Separate staging and production | 4 | soon | soon | soon | soon | soon | later | **now** |
| Versioned schema migrations | 5 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| Automated backups with a retention you chose | 5 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| A restore that has actually been tested | 5 | soon | soon | soon | soon | soon | later | **now** |
| Slow work on a queue, not in the request | 6 | soon | soon | **now** | soon | soon | later | soon |
| Dead letters for jobs that keep failing | 6 | soon | soon | soon | soon | soon | later | soon |
| Sign-in through an identity provider | 7 | **now** | **now** | soon | **now** | soon | **now** | **now** |
| Each customer's data isolated (RLS or enforced scoping) | 7 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Rate limits | 8 | **now** | **now** | **now** | **now** | **now** | later | **now** |
| Secret scanning in CI | 8 | **now** | **now** | **now** | **now** | **now** | **now** | **now** |
| Dependency updates and vulnerability scans | 8 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Security headers (CSP, HSTS) | 8 | **now** | **now** | soon | **now** | soon | soon | **now** |
| Sensitive fields encrypted, keys outside the code | 8 | soon | soon | soon | soon | soon | later | **now** |
| Signed images / build provenance | 8 | later | later | later | later | later | · | soon |
| Evals gate model and prompt changes | 9 | · | · | **now** | · | · | · | · |
| Prompt-injection defences | 9 | · | · | **now** | · | · | · | · |
| Model cost tracked per call | 9 | · | · | **now** | · | · | · | · |
| People approve what agents propose | 10 | · | · | soon | · | · | · | soon |
| SLOs with burn-rate alerts | 11 | soon | soon | soon | soon | **now** | later | soon |
| A load test you've run | 11 | soon | **now** | soon | soon | soon | · | soon |
| Usage metered from a ledger | 12 | soon | · | soon | soon | **now** | · | later |
| Cloud budgets and anomaly alerts | 12 | **now** | **now** | **now** | **now** | **now** | soon | **now** |
| Payment webhooks verified and idempotent | 12 | later | soon | · | **now** | soon | · | soon |
| Customer SSO (their identity provider) | 13 | soon | · | · | later | soon | · | soon |
| An append-only audit log | 13 | **now** | later | soon | **now** | soon | soon | **now** |
| Audit log export customers can verify | 13 | later | · | · | · | later | · | soon |
| Data export and deletion on request | 13 | soon | **now** | soon | **now** | soon | later | **now** |
| Abuse and spam controls (captcha, moderation) | 15 | later | **now** | soon | **now** | soon | · | soon |
| Product analytics (what people actually do) | 15 | soon | **now** | soon | **now** | soon | later | soon |
| Static assets and pages cached at the edge | 15 | later | **now** | later | soon | soon | · | later |
| A versioned public API | 15 | later | · | later | later | **now** | · | later |
| API keys customers can create and revoke | 15 | later | · | later | later | **now** | · | later |
| Feature flags | 15 | later | soon | later | soon | later | · | later |
| Main changes only by pull request, checks required | 14 | soon | soon | soon | soon | soon | soon | **now** |
| Code owners for risky paths | 14 | later | later | later | later | later | later | soon |
| Runbooks linked from alerts | 14 | soon | soon | soon | soon | soon | later | soon |
| Blameless postmortems | 14 | soon | soon | soon | soon | soon | later | soon |
| Decision records | 14 | later | later | later | later | later | later | soon |
| One-command setup for a new developer | 14 | soon | soon | soon | soon | soon | soon | soon |
| Delivery metrics you look at | 14 | later | later | later | later | later | later | later |

**now** = before or with the first real users of that type; soon = once it's in use and growing; later = when a customer, a regulator or scale asks; · = not needed for that type.

Reading across a row is as useful as reading down a column: "backups" and "secret scanning" are *now* for everyone, and nothing in this guide is *now* for an internal tool that isn't also *now* for everything else.

---

## 15.11 Checking a repository against it

[`scripts/readiness.py`](../ledgerline/scripts/readiness.py) looks through a repository for evidence of each practice (a file such as `CODEOWNERS` or a runbooks folder; a pattern in code, CI or Terraform, such as `ENABLE ROW LEVEL SECURITY` or `aws_budgets_budget`) and sorts what's missing by the priorities above for the types you name:

```powershell
docker run --rm -v "${PWD}:/w" -w /w python:3.12-slim python ledgerline/scripts/readiness.py --type saas,ai
```
```
NOW  22 of 22
  ✓ Automated tests                          ch 1   ledgerline/tests/...
  ...
SOON  17 of 19
  ✗ Abuse and spam controls (captcha, moderation)  ch 15
  ...
Everything marked 'now' has evidence. Next: Abuse and spam controls (captcha, moderation) (ch 15).
```

What it can and can't tell you:

- **Evidence, not proof.** A `backup_retention_period` in Terraform says backups are configured, not that a restore works. That's why "a restore that has actually been tested" is its own line, looking for a drill script.
- **Your way may not be recognised.** It knows common tools (Sentry, gitleaks, Dependabot, OpenTelemetry, SQS, Celery...). A practice done with something else shows ✗. Read each ✗ as "do we have this, and where?", not as a fail.
- **Markdown isn't evidence.** A README that *mentions* gitleaks doesn't scan anything; only code, config and CI count (except for the practices that *are* documents: runbooks, postmortems, ADRs).
- **It doesn't know your product.** The types do that. The same repository gets different "next" lines as a SaaS and as a consumer app; part 2 shows both.

Run it at the start of each quarter, or before a big customer's security review, and pick from the top of the list.

---

## 15.12 After this guide

Fifteen chapters took one product from a script that read invoices to something a large company could buy: running in two environments, observable, secure, reliable under load, priced, enterprise-ready, and changed by a process that catches its own mistakes. Three ideas ran through all of it:

- **Make the right thing the default.** Row-level security instead of remembering `WHERE`; required checks instead of remembering to run them; derived keys instead of remembering not to commit them. Each time Ledgerline relied on someone remembering, the guide's demos found the day they didn't.
- **Measure before you decide.** Evals before switching models, a load test before scaling, the cost report before pricing, delivery metrics before changing the pipeline. Most of the surprises in the part 2s were found by measuring, not by thinking.
- **Keep the evidence.** Audit logs, signed exports, certificates, postmortems, ADRs. Enterprise customers, auditors and your future self all ask the same question, "how do you know?", and the answer should already exist.

The order you meet these in depends on what you're building. That's what this chapter is for: find your type, find your row, start at the top of your list.

---

## 15.13 Checklist

- [ ] Placed your product with the five questions (15.2), including the types it combines
- [ ] Know what usually kills that kind of product, and what you're doing about it now
- [ ] Every *now* practice for your types has evidence, or a reason it doesn't apply
- [ ] Know which rules apply to your data and sector, and when they take effect
- [ ] Ran `readiness.py` on your repository, and turned the top three ✗ into work

---

**Next:** [Part 2, Playbooks in practice](15b-playbook-demos.md).
