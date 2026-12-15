# Chapter 12: Cost and pricing

> **In this chapter:** what a unit of your product costs, and which costs are fixed and which grow with use; measuring model cost per call and cloud cost per service; budgets and anomaly alerts that warn before the bill does; plans, quotas and metering; and the levers that actually move the numbers.
>
> **Part 2, [Cost in practice](12b-cost-demos.md),** puts Ledgerline's real numbers on all of it. AWS staging cost **$31.65 in November**, and the load balancer alone was 58% of it; the parts that grow with use (containers, queue, storage) were cents. A Gemini extraction cost **$0.0013 per invoice** on average, with a tail 3½ times that. So at today's volume an invoice costs **$0.37 all-in**, almost all of it fixed infrastructure, and at 10,000 invoices a month the same setup would cost $0.0045. Ledgerline gets three plans, an insert-only usage meter and quotas. Without a lock, 40 uploads at once let a 25-invoice trial take 28; with one, exactly 25. The levers measured: routing cost a third less than sending everything to the strong model; skipping duplicates saved a quarter; output tokens were 78% of model cost. The 1 January 2027 price change will add 15%.

---

## 12.1 Why it matters

An MVP's costs are noise next to the founder's time. Then customers arrive and three questions start to matter:

- **Do we make money on each customer?** A plan priced below what the customers on it cost loses more with every sale.
- **What happens to cost when usage grows tenfold?** Some costs barely move, some grow with every unit, and some jump in steps.
- **Will we find out about a cost problem from an alert, or from the invoice?** A runaway job, a forgotten load balancer or a model price change costs money every hour until someone notices.

> **Cost is a property of the design, like latency.** You can measure it per request, per customer and per month, set objectives for it, and alert when it drifts. Teams that only look at the monthly bill find out a month late and can't say which feature or customer caused it.

---

## 12.2 The words

| Term | Means |
|---|---|
| **Unit** | The thing customers pay for and you do work for: here, one invoice processed |
| **Unit cost** | What one unit costs you: its variable cost plus a share of fixed costs |
| **Fixed cost** | Paid whether there's one unit or a thousand: a load balancer, a database instance, a canary |
| **Variable cost** | Grows with each unit: model calls, compute per job, storage per file |
| **Step cost** | Fixed until a limit, then jumps: one more worker, a bigger database |
| **COGS** | Cost of goods sold: what it costs to *serve* customers (hosting, models, payment fees, support), not to build the product |
| **Gross margin** | (Revenue − COGS) ÷ revenue. SaaS investors expect 70–80%+ |
| **Contribution** | What one more customer adds after their variable costs: what's left to pay for the fixed ones |
| **Allocation** | Sharing a cost that isn't per unit (the AWS bill) across customers, by some driver |
| **Metering** | Recording each billable thing a customer does, so the bill can be computed and explained |
| **Entitlement** | What a plan allows: a feature, a quota |
| **Quota / cap** | A limit per period. Hard: refused past it. Soft: allowed, and billed or warned |
| **Overage** | Usage past the plan's allowance, billed per unit |
| **Budget** | A spending threshold that alerts on actual or forecast spend |
| **Cost anomaly** | Spend that departs from a service's usual pattern, found by a model rather than a threshold |
| **Cost allocation tag** | A resource tag switched on for billing, so the bill can be split by it |
| **Credits** | Prepaid or promotional money that pays the bill. They hide usage, and they expire |

---

## 12.3 Where the money goes: fixed and variable

The first question isn't "how much", it's "**what kind**". A month of Ledgerline's staging (Part 2, Demo B), before credits:

| Cost | November | Kind |
|---|---|---|
| Load balancer (hours) | $18.24 | Fixed: billed every hour it exists |
| Public IPv4 addresses | $3.79 | Fixed: per address per hour |
| Database instance + storage | $6.12 | Fixed (and only that low because it was stopped most days) |
| Uptime canary | $1.94 | Fixed: every 15 minutes, used or not |
| Alarms, secrets, registry | $1.02 | Fixed |
| Containers (Fargate) | $0.20 | Variable: only while running |
| Queue, storage, Lambda | ~$0.00 | Variable, and inside free allowances |
| **Total** | **$31.65** | **about 99% fixed** |

At small scale, almost all of the bill is fixed. That has two consequences:

1. **Cost per unit falls steeply with volume**, until a step cost (another worker, a bigger database) or the variable cost takes over. Ledgerline's fixed $31.65 over 100 invoices is $0.32 each; over 100,000 it's $0.0003, and the model cost ($0.0013) dominates.
2. **Cutting fixed costs is where small products save money**, and cutting variable costs is where large ones do. Optimising model tokens at 85 invoices a month saves fractions of a cent; removing an idle load balancer saves $18 a month.

> **Know your fixed floor.** The cost of running the product with zero customers is the floor every plan has to climb over. Ledgerline's is about $32 a month for staging. Production would add its own, larger floor (Chapter 6's multi-AZ database and NAT gateways alone are more).

---

## 12.4 Unit economics

Unit cost = **variable cost per unit + fixed costs ÷ units**. Both halves need real numbers:

- **Variable**: measured per unit, where it happens. Ledgerline records every model call with its tokens and that day's price (Chapter 9), so a month's model cost per invoice, per tenant, is a query.
- **Fixed**: from the cloud bill, by service (Section 12.6), shared out by a **driver**.

### Choosing an allocation driver

| Driver | Fair when | Ledgerline |
|---|---|---|
| Units (invoices) | Units take similar effort | ✔ Simple and explainable |
| Compute time (worker-seconds) | Units vary a lot in effort | Next step if large PDFs dominate |
| Equal share per tenant | Costs are per tenant (a dedicated database) | No: shared infrastructure |
| Revenue | Never for cost: it hides unprofitable customers | ✘ |

### What COGS includes

Not just hosting. For a SaaS product: cloud infrastructure for production (not development), model and API calls, third-party per-use services, **payment processing** (about 2% of revenue with common Indian gateways, more for international cards), the share of **support** and on-call time spent serving customers, and customer-facing monitoring. Tax collected (GST) isn't revenue and isn't cost: it passes through.

### Distributions, not averages

An average hides the expensive units. Ledgerline's model cost per invoice: mean $0.0013, median $0.0012, **p95 $0.0045**, max $0.0049. The tail is the invoices the cheap model couldn't handle, which escalated to the strong one. If a customer's invoices are all hard, their cost is 3–4× the average. Know the p95, and know which customers live there.

---

## 12.5 Pricing

Cost sets the **floor**. Price is set by **value**: what the customer would otherwise pay. For an accounts-payable clerk who spends five minutes keying each invoice, processing one is worth far more than $0.37, let alone $0.0013. Price on that value, not cost-plus.

Then check the floor:

- **Every paid plan must cover its customers' variable cost at full use, with room.** Room for retries, escalations, support, payment fees and the next price change.
- **Enough customers must cover the fixed floor.** Ledgerline's Starter (₹2,499 ≈ $26.90 a month) contributes about $26.50 after model costs at full use; 1.2 Starter customers cover staging's $31.65.
- **A free tier must be bounded.** A trial with no cap is an open-ended cost. Ledgerline's trial is 25 invoices a month: at most $0.03 of model cost, plus its share of the fixed floor.

### Plan shapes

| Shape | Good for | Watch for |
|---|---|---|
| Flat monthly fee | Predictable bills | Heavy users can cost more than they pay |
| Included allowance + overage | Predictable base, scales with use | Overage must stay above unit cost |
| Pure usage (per unit) | Matches cost exactly | Customers can't predict bills; revenue is volatile |
| Seats | Collaboration products | Doesn't track cost if usage per seat varies |
| Feature tiers | Separating segments | Every gate is code to maintain (an entitlement) |

Ledgerline uses allowance + overage, with the agent (Chapter 10) as a Pro feature:

| Plan | Price | Includes | Past that |
|---|---|---|---|
| Trial | Free | 25 invoices a month | Refused (hard cap) |
| Starter | ₹2,499/month | 300 invoices | ₹10 per invoice |
| Pro | ₹9,999/month | 1,500 invoices, the agent | ₹7 per invoice |

> **Prices live in one file** ([`app/plans.py`](../ledgerline/app/plans.py)), never in the code that uses them. They'll change more often than anything else.

---

## 12.6 Seeing the cloud bill

### Cost Explorer: by service, by usage type, before credits

Cost Explorer shows the bill grouped by service, by **usage type** (the line items inside a service: `LoadBalancerUsage`, `PublicIPv4:InUseAddress`, `InstanceUsage:db.t4g.micro`), by region, or by tag. Its API costs $0.01 per request.

**Look at usage before credits.** Grouped by record type, Ledgerline's November was `Usage 31.6478`, `Credit −31.6478`: a net bill of zero. Every view that includes credits shows $0 right up to the month the credits run out or expire, and the real cost arrives all at once. Plan and price with usage.

### Splitting by tag, and its catch

Tags like `environment = staging` (Chapter 2's `default_tags`) can split the bill by environment, team or feature. **But only once they're switched on for billing**, and they only apply from then on (allow up to a day for a tag to appear, another to activate).

> **Only an organisation's management account can switch them on.** Ledgerline's account is a member of an organisation that AWS's sign-up created; the call failed with "Linked account doesn't have access to cost allocation tags". In a company, that's the finance or platform team's account: ask them early, because tags can't be applied to past months. Until then, **one account per environment** gives the same split for free, and is better isolation anyway (Chapter 13).

### Budgets and anomaly detection

| | Budget | Anomaly detection |
|---|---|---|
| Catches | "More than planned this month" | "This service costs more per day than it usually does" |
| Alerts on | Actual spend, and **forecast** spend, against a threshold | A model of each service's normal spend |
| Finds a runaway job | When the month's total gets there | Within a day or two |
| Price | Free without automatic actions | Free |

Ledgerline has both, in [`infra/staging/budgets.tf`](../ledgerline/infra/staging/budgets.tf): a $40 monthly budget on **usage before credits** (the default counts credits and would never fire), emailing at 80% and 100% actual and 100% forecast; and an anomaly monitor per service, emailing daily for anomalies of $5 or more. The forecast is the early warning: on 15 December it already predicted $37.39 of $40.

### Model costs are your own meter

Model providers bill per token, per key, with little detail. Your own records are the detailed view: every call with its tenant, invoice, model, tokens and cost (Chapter 9's `extraction_runs`), and an hourly cost alarm (Chapter 3). Reconcile them against the provider's bill each month; a gap means calls you aren't recording.

---

## 12.7 Metering

Metering is what the bill is computed from. It needs to be right in the way accounting is right:

- **An event per billable thing, written in the same transaction as the thing.** If the invoice is saved and the event isn't (or the other way round), the meter drifts.
- **Insert-only.** Ledgerline's database user can't update or delete `usage_events` (as with the audit log, Chapter 8). A mistake is corrected by adding an event, so any bill can be recomputed and explained line by line.
- **Idempotent.** A unique key per billable thing (tenant, kind, invoice), so a retried request can't count twice.
- **A billing period fixed when the event happens, in the customer's time zone.** An upload at 00:30 on 1 December in India is 19:00 on 30 November in UTC. Stored as `"2026-12"` at write time, it can't drift into another month when a report runs late.
- **Count the free things too.** Duplicates (answered without work) and refusals (past a cap) are metered with their own kinds: duplicates show what deduplication saves; refusals are the trial customers ready to upgrade.
- **Bill from events, not counters.** A counter can be incremented twice or lost; events can be recounted.

Customers see their usage; you see your cost. Ledgerline's invoice page showed "LLM spend so far" until this chapter. It now shows "Pro plan: 12 of 1500 invoices this month". What an invoice costs Ledgerline is in the cost report, not on the customer's screen.

---

## 12.8 Quotas and entitlements

### Check twice, the second time under a lock

A quota check is a **read, then a write**. Two requests at once can both read "24 of 25", and both write. In Part 2, 40 uploads 10 at a time against a 25-invoice trial were accepted 28, 28 and 26 times without a lock; with a per-tenant lock (a Postgres advisory lock held until the transaction commits), exactly 25, three times out of three.

Ledgerline checks:

1. **Early, without a lock**, after the duplicate check and before storing the file: refuses cheaply.
2. **Just before saving, holding the tenant's lock**: makes the limit exact.

### Saying no well

- **402 Payment Required**, not 429 (slow down) or 403 (not allowed): the request is fine, it needs a different plan. Say what the limit is and how to lift it.
- **Warn before the wall.** The invoice page says "nearly used up" at 80% of a hard cap.
- **Don't refuse what costs nothing.** A duplicate upload at the cap is still answered.
- **Paid plans bill, don't block.** Stopping a paying customer's invoices at month end is worse than an overage line they agreed to.

### Introducing plans to existing customers

Existing tenants were put on **Pro** by the migration, not the trial: introducing plans mustn't take away something a customer already uses (the agent). Moving them is a deliberate, audited decision (`python -m app.metering set-plan`), with notice. That's **grandfathering**.

### Entitlements are code

Each gated feature is a check in code (`metering.require_feature(tenant, "agent")`) and a test. Keep the list short. Every gate is a branch to maintain and a support question.

---

## 12.9 Cost levers

Order them by what dominates *your* bill. At Ledgerline's size that's fixed infrastructure; at scale it's the model.

### Fixed infrastructure

| Lever | Saves (Ledgerline, Sydney) | Trade-off |
|---|---|---|
| Remove idle load balancers in non-production | ~$18/month each | Rebuild time (minutes with Terraform) |
| Stop idle databases (Chapter 3) | Most of the instance cost | RDS restarts them after 7 days by itself |
| Fewer public IPv4 addresses | ~$3.60/month each | Needs private networking (NAT or endpoints, which cost more) |
| Canaries less often in non-production | Proportional ($1.94 at every 15 min) | Slower to notice an outage |
| Scale workers to zero (Chapter 6) | All idle compute | Cold start on the first job |
| One shared non-production environment | A whole fixed floor | Teams wait for each other |

### Model spend

| Lever | Measured on Ledgerline (Part 2) | Note |
|---|---|---|
| Route cheap-first, escalate on low quality (Chapter 9) | **−32%**: $0.050 instead of $0.074 with the strong model for everything | Needs evals to prove quality holds |
| Skip duplicates (content hash) | **−25%**: $0.050 instead of $0.067 (13 repeats) | Depends on customer behaviour |
| Shorter outputs | Output was **78%** of cost | Ask only for the fields needed, compactly |
| Smaller inputs | Input was 22% | Fewer pages, lower image resolution |
| Batch or Flex tiers | **−50%** | Hours (Batch) or minutes (Flex): only for work that can wait. Not uploads with a 60-second SLO (Chapter 11) |
| Prompt caching | Depends on shared prefix length | Pays off with long, repeated instructions |
| Don't redo work | Re-extraction is pure cost | Ledgerline's re-extraction isn't billed to the customer |

### Price changes are a cost lever too

Prices change, both ways. Gemini 3.8 Flash's price doubles on 1 January 2027. Recomputing December's calls at January prices: **+15%** on Ledgerline's traffic (only the escalations use 3.8 Flash). Keep the price table dated ([`app/llm/pricing.py`](../ledgerline/app/llm/pricing.py)) so past costs stay right and future ones can be projected.

---

## 12.10 Credits and free tiers

Credits and free allowances are useful, and dangerous in a specific way: **they make the bill read $0**, so nobody looks at it.

- Budget on usage **before** credits.
- Know the expiry. Ledgerline's AWS credits ($114.76 at the start of Chapter 11) expire on 28 April 2027; at ~$32 a month they'd have run out around March anyway.
- Free tiers of AI providers are for experiments: they're rate-limited, may train on your data, and refuse Batch and Flex. Synthetic data only (Chapter 9).
- Read every line once. Small unexplained lines are how you find forgotten resources: Ledgerline's November bill had $0.30 of NAT gateway hours that nothing running today explains.

---

## 12.11 What Ledgerline does

| Piece | Where |
|---|---|
| Plans: price, allowance, overage, features | [`app/plans.py`](../ledgerline/app/plans.py) |
| Metering, quotas, the per-tenant lock, `set-plan` | [`app/metering.py`](../ledgerline/app/metering.py), migration [`0010`](../ledgerline/migrations/versions/0010_plans_and_usage.py) |
| Usage on the invoice page; 402 past a cap; the agent for Pro | [`app/main.py`](../ledgerline/app/main.py) |
| Unit economics per tenant and month | [`app/cost_report.py`](../ledgerline/app/cost_report.py) |
| Cost levers, recomputed from real calls | [`app/cost_levers.py`](../ledgerline/app/cost_levers.py) |
| AWS usage by service or usage type, before credits | [`scripts/aws_costs.ps1`](../ledgerline/scripts/aws_costs.ps1) |
| Budget and anomaly alerts | [`infra/staging/budgets.tf`](../ledgerline/infra/staging/budgets.tf) |

---

## 12.12 Checklist

Your costs and prices are under control when:

- [ ] You know your fixed floor per month, and the variable cost per unit, from measurements
- [ ] Unit cost is known per customer and per month, with its p95, not just an average
- [ ] Every paid plan covers its variable cost at full use with room; the free tier is capped
- [ ] Usage is metered in the same transaction as the work, insert-only and idempotent
- [ ] Billing months are in the customer's time zone, fixed when the event happens
- [ ] Quotas are exact under concurrency, answer 402 with a way forward, and warn first
- [ ] A budget watches usage before credits, with a forecast alert
- [ ] Anomaly detection is on
- [ ] Cost allocation tags are active (or environments are separate accounts)
- [ ] Model costs are recorded per call and reconciled with the provider's bill
- [ ] Known price changes are projected before they happen
- [ ] Customers see their usage, not your costs

---

**Next:** Chapter 13, Enterprise readiness: single sign-on for customers, audit exports, data residency, security questionnaires, and the contract terms (SLAs, DPAs) that come with large customers.

Sources: [AWS Budgets pricing](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/) · [AWS cost allocation tags](https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/cost-alloc-tags.html) · [AWS Cost Anomaly Detection](https://docs.aws.amazon.com/cost-management/latest/userguide/manage-ad.html) · [Cost Explorer API pricing](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/) · [Elastic Load Balancing pricing](https://aws.amazon.com/elasticloadbalancing/pricing/) · [Amazon VPC pricing (public IPv4)](https://aws.amazon.com/vpc/pricing/) · [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Gemini Batch API](https://ai.google.dev/gemini-api/docs/batch-mode) · [PostgreSQL advisory locks](https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS) · [HTTP 402 Payment Required](https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/402)
