# Chapter 12, part 2: Cost in practice

> **In this part:** Ledgerline gets plans, an insert-only usage meter and quotas, then real numbers for everything. Without a lock, a 25-invoice trial took 28 invoices when uploads raced; with one, exactly 25. AWS staging cost $31.65 in November before credits, 58% of it the load balancer; everything that grows with use cost cents. Real Gemini extractions cost $0.0013 per invoice (p95 $0.0045), so an invoice costs $0.37 all-in today and would cost under half a cent at 10,000 a month. The first model run was mostly lost to Gemini's "high demand" 503s, on both models at once. A budget and an anomaly monitor now watch the account, on usage before credits. Concepts are in [part 1](12-cost-and-pricing.md).

Run on 15 December 2026, on a Windows laptop (PowerShell 5, Docker Desktop), AWS (ap-southeast-2) and the Gemini API with a free-tier key and synthetic invoices. The race measurement was taken in my Linux workspace against Postgres, and is labelled "(workspace)".

---

## Contents

- [12B.1 What changed in the code](#12b1-what-changed-in-the-code)
- [12B.2 Demo A: plans, quotas and metering](#12b2-demo-a-plans-quotas-and-metering)
- [12B.3 Demo B: the AWS bill, budgets and anomalies](#12b3-demo-b-the-aws-bill-budgets-and-anomalies)
- [12B.4 Demo C: cost per invoice and per tenant](#12b4-demo-c-cost-per-invoice-and-per-tenant)
- [12B.5 Demo D: cost levers, measured](#12b5-demo-d-cost-levers-measured)
- [12B.6 What went wrong](#12b6-what-went-wrong)
- [12B.7 Troubleshooting](#12b7-troubleshooting)
- [12B.8 Checklist](#12b8-checklist)

---

## 12B.1 What changed in the code

| File | What it does |
|---|---|
| [`app/plans.py`](../ledgerline/app/plans.py) | New. Trial (free, 25 invoices, hard cap), Starter (₹2,499, 300, then ₹10 each), Pro (₹9,999, 1,500, then ₹7 each, plus the agent). Prices in one place. |
| [`app/metering.py`](../ledgerline/app/metering.py) | New. Billing month in the customer's time zone; usage per tenant; the quota check (with a per-tenant Postgres advisory lock); entitlements; `python -m app.metering usage` and `set-plan` (audited). |
| [`app/models.py`](../ledgerline/app/models.py), migration [`0010`](../ledgerline/migrations/versions/0010_plans_and_usage.py) | `tenants.plan`; the `usage_events` table: kind, invoice, billing month, plan at the time, unique per (tenant, kind, invoice), row-level security. Existing tenants are put on Pro, new ones start on the trial. |
| [`scripts/db_roles.sql`](../ledgerline/scripts/db_roles.sql) | The app's database user can't update or delete usage events, as with the audit log. |
| [`app/main.py`](../ledgerline/app/main.py) | Each accepted upload writes a usage event in the same transaction as the invoice; duplicates and refusals are metered too. Past a hard cap: 402 with the reason. The agent needs Pro. The invoice page shows plan usage instead of LLM spend. |
| [`app/cost_report.py`](../ledgerline/app/cost_report.py) | New. Per tenant and month: invoices, model calls and cost, a share of the AWS bill, revenue, margin; the per-invoice distribution; cost at other volumes; each plan against the model cost. |
| [`app/cost_levers.py`](../ledgerline/app/cost_levers.py) | New. Recomputes the month's real calls: the strong model for everything, duplicates, input and output tokens, January 2027 prices, Batch/Flex. |
| [`app/llm/pricing.py`](../ledgerline/app/llm/pricing.py) | Batch and Flex discounts (half price) for projections. |
| [`infra/staging/budgets.tf`](../ledgerline/infra/staging/budgets.tf) | New. A $40 monthly budget on usage before credits (80%, 100%, forecast 100%); a cost anomaly monitor per service with a daily email from $5. |
| [`scripts/aws_costs.ps1`](../ledgerline/scripts/aws_costs.ps1) | New. Usage before credits, by service or usage type, for any dates. One Cost Explorer call ($0.01). |
| [`scripts/upload_many.py`](../ledgerline/scripts/upload_many.py) | `--duplicates N`, `--parallel N`, `--keep-going` (counts the answers instead of stopping at the first refusal). |
| `requirements.in` | `tzdata`: the slim image has no time-zone database. |
| Tests | `test_metering.py`: the billing month across midnight, plan charges, one event per upload, free duplicates, the cap and 402, overage, audited plan changes, the agent gate, both reports. 147 tests in all. |

---

## 12B.2 Demo A: plans, quotas and metering

After `docker compose up -d --build` (which runs migration 0010):

```powershell
docker compose run --rm --no-deps api python -m app.metering usage
```
```
Tenant                       Plan     Month    Invoices Included  Over Dupes Refused  Bill (INR)
Acme Manufacturing Pvt Ltd   pro      2026-12         0     1500     0     0       0       9,999
Globex Retail LLP            pro      2026-12         0     1500     0     0       0       9,999
```

Both existing tenants are on Pro (grandfathered), and the meter starts at zero: usage before the migration was never metered, and isn't invented now.

Globex moves to the trial, then sends 30 new invoices and 3 repeats, 10 at a time:

```powershell
docker compose run --rm --no-deps api python -m app.metering set-plan "Globex Retail LLP" trial
docker compose run --rm api python -m scripts.upload_many --url http://api:8000 --email meera@globex.example --count 30 --duplicates 3 --parallel 10 --keep-going
```
```
Sent 33 uploads (30 new, 3 repeats) in 5.9 s (180 ms each). Answers: 28 x HTTP 303, 5 x HTTP 402
First refusal: upload 26: HTTP 402 Your Trial plan includes 25 invoices a month, and this month's are used. Uploads start again on the 1st, or upgrade your plan to keep going.
```
```
Globex Retail LLP            trial    2026-12        25       25     0     3       5           0
```

Exactly 25 accepted, 5 refused with a reason and a way forward, and the 3 repeats answered (a duplicate costs nothing, so it isn't refused even at the cap). Duplicates and refusals are in the meter: 3 and 5.

### The race, with and without the lock (workspace)

The quota check reads a count and then writes an event. Without a lock, two uploads can both read "24 of 25". To measure it, the lock was switched off in the code and 40 uploads were sent 10 at a time to a 25-invoice trial, three times; then again with the lock:

| Run | Without the lock | With the lock |
|---|---|---|
| 1 | 28 accepted | 25 |
| 2 | 28 | 25 |
| 3 | 26 | 25 |

Unit tests can't show this (SQLite, one request at a time); only concurrent requests against Postgres can. The lock is `pg_advisory_xact_lock` on the tenant, held until the upload's transaction commits, so uploads for *other* tenants never wait.

### The meter can't be edited

As the app's database user (workspace):

```
ledgerline=> UPDATE usage_events SET quantity = 0;
ERROR:  permission denied for table usage_events
```

---

## 12B.3 Demo B: the AWS bill, budgets and anomalies

### Tags: not from this account

The plan was to switch on the `project`, `environment` and `stack` tags for billing:

```powershell
aws ce update-cost-allocation-tags-status --profile ledgerline --region us-east-1 --cost-allocation-tags-status TagKey=project,Status=Active TagKey=environment,Status=Active TagKey=stack,Status=Active
```
```
An error occurred (AccessDeniedException) when calling the UpdateCostAllocationTagsStatus operation:
Failed to update Cost Allocation Tag: Linked account doesn't have access to cost allocation tags.
```

AWS's newer sign-up puts the account in an organisation it manages; this is a **member** account, and only the management account can activate tags. Getting that access would mean upgrading the organisation, which this guide avoids. This account only runs Ledgerline, and only staging is deployed, so the account's bill is staging's bill. Splitting by service and usage type answers the real question anyway: what kind of cost is it?

### Usage and credits

```powershell
aws ce get-cost-and-usage --profile ledgerline --region us-east-1 --time-period Start=2026-11-01,End=2026-12-15 --granularity MONTHLY --metrics UnblendedCost --group-by Type=DIMENSION,Key=RECORD_TYPE
```

| Month | Usage | Credit | Net |
|---|---|---|---|
| November | $31.65 | −$31.65 | $0.00 |
| 1–14 December | $17.60 | −$17.60 | $0.00 |

The bill says $0. The product costs about $32 a month.

### By service and by usage type

```powershell
.\scripts\aws_costs.ps1 -From 2026-11-01 -To 2026-12-01
.\scripts\aws_costs.ps1 -From 2026-11-01 -To 2026-12-01 -GroupBy USAGE_TYPE -Top 15
```
```
AWS usage before credits, 2026-11-01 to 2026-12-01 (30 days), by usage_type:
APS2-LoadBalancerUsage                               18.24   58%
APS2-PublicIPv4:InUseAddress                          3.79   12%
APS2-InstanceUsage:db.t4g.micro                       3.14   10%
APS2-RDS:GP2-Storage                                  2.76    9%
APS2-CW:Canary-runs                                   1.94    6%
APS2-CW:AlarmMonitorUsage                             0.56    2%
APS2-AWSSecretsManager-Secrets                        0.40    1%
APS2-NatGateway-Hours                                 0.30    1%
APS2-Multi-AZUsage:db.t4g.micro                       0.19    1%
APS2-Fargate-vCPU-Hours:perCPU                        0.14    0%
APS2-Fargate-GB-Hours                                 0.06    0%
APS2-TimedStorage-ByteHrs                             0.06    0%
APS2-RDS:Multi-AZ-GP2-Storage                         0.03    0%
APS2-NatGateway-Bytes                                 0.01    0%
APS2-Application-Signals-Bytes                        0.01    0%
Total (USD)                                          31.65
```

- **The load balancer is 58%**: billed per hour whether or not anything runs behind it. Staging's app and workers were at zero most of the month; the load balancer wasn't.
- **The database was stopped most of the month** (Chapter 3), so its instance cost only $3.14; its storage ($2.76) is billed stopped or not.
- **Fargate cost $0.20.** Everything that grows with invoices (containers, the queue, S3) is under 1%.
- **The canary** (Chapter 3, every 15 minutes) costs more than all the compute.
- **$0.30 of NAT gateway hours**: about five hours of a NAT gateway that nothing in staging uses. A small line, but exactly the kind that reveals a forgotten resource; CloudTrail's `CreateNatGateway` events would say who made it.

### The budget and the anomaly monitor

```powershell
cd infra\staging
terraform plan      # 3 to add (and 11 alarm changes: see 12B.6)
terraform apply
aws budgets describe-budgets --profile ledgerline --region us-east-1 --account-id <account> --query "Budgets[].[BudgetName,BudgetLimit.Amount,CalculatedSpend.ActualSpend.Amount,CalculatedSpend.ForecastedSpend.Amount]" --output table
```
```
|  ledgerline-monthly-usage |  40.0 |  18.11 |  37.391  |
```

On 15 December: $18.11 spent, **$37.39 forecast** for the month. The plan showed `include_credit = false`: with the default (`true`), this budget would read about $0 and never fire. Before this, `describe-budgets` and `get-anomaly-monitors` returned nothing: the account had run for two months with no cost alert of any kind.

---

## 12B.4 Demo C: cost per invoice and per tenant

Model costs need real model calls, so the local stack switched to Gemini (`LLM_PROVIDER=gemini`, free-tier key, synthetic invoices only), and Acme sent 30 invoices plus 5 repeats.

### The first run: Google was overloaded

The queue drained suspiciously fast: from 20 waiting to 0 in one 30-second step. The calls behind it:

```
 provider |           model            | route_role |  status   | count |   sum
 gemini   | gemini-3.5-flash-lite      | primary    | succeeded |     8 | 0.010186
 gemini   | gemini-3.5-flash-lite      | primary    | failed    |     9 |
 gemini   | gemini-3.5-flash-lite      | primary    | skipped   |    64 |
 gemini   | gemini-3.8-flash           | fallback   | skipped   |    65 |
 gemini   | gemini-3.8-flash           | fallback   | failed    |     6 |
```
```
 gemini-3.5-flash-lite | primary  | Gemini API error 503: 503 UNAVAILABLE. ... 'This model is currently experiencing high demand. ...' |  9
 gemini-3.8-flash      | fallback | Gemini API error 503: 503 UNAVAILABLE. ... |  5
 gemini-3.8-flash      | fallback | Gemini API error 504: 504 DEADLINE_EXCEEDED. ... |  1
```

Not a quota: Google's own capacity. Both models answered 503, so Chapter 9's fallback (another model, **same provider**) didn't help, and after a few failures both circuit breakers opened and the router skipped the rest without sending them. Only 8 invoices were extracted. A fallback protects against one model failing; a provider-wide overload needs a second provider, or a queue that waits it out.

### The rerun: re-extraction, which is our cost

Re-extracting the failed invoices needs no new uploads (Chapter 11's `make_work`), and it isn't metered: the customer uploaded once, and pays once.

```powershell
docker compose up -d --build
docker compose run --rm --no-deps api python -m app.make_work --count 30
```

That ran cleanly. Then:

```powershell
docker compose run --rm --no-deps api python -m app.cost_report --infra-usd 31.65
```
```
Tenant                       Plan     Invoices  Calls Agents     Model     Infra  Per inv.   Revenue  Margin
Acme Manufacturing Pvt Ltd   pro            60     49      0   $0.0500    $22.34   $0.3732   $107.63     79%
Globex Retail LLP            trial          25      6      0   $0.0000     $9.31   $0.3724     $0.00       -

Note: 47 of this month's 85 invoices have no successful real model call (still queued, failed, or
extracted by the fake provider). Per-invoice figures use the 38 that do.

Invoices: 85. Model cost per invoice: mean $0.0013, median $0.0012, p95 $0.0045, max $0.0049
Infrastructure: $31.65 for the month. All-in cost per invoice this month: $0.3729

The same infrastructure at other volumes (it barely changes until a worker or database is added):
      100 invoices a month: $0.3178 per invoice
    1,000 invoices a month: $0.0330 per invoice
   10,000 invoices a month: $0.0045 per invoice
  100,000 invoices a month: $0.0016 per invoice

Plans against the model cost per invoice:
  Plan        Price  Incl.  Per inv.  Overage Model @full  Contrib.  Tenants to cover infra
  trial       $0.00     25   $0.0000        -       $0.03   -$0.03                   never
  starter    $26.90    300   $0.0897  $0.1076       $0.40    $26.50                     1.2
  pro       $107.63   1500   $0.0718  $0.0753       $1.98   $105.66                     0.3
```

Reading it:

- **An invoice costs $0.37 today, and 99.6% of that is the AWS floor.** The model is $0.0013.
- **Volume is the lever.** At 10,000 invoices a month, all-in cost is $0.0045; at 100,000, $0.0016, and the model is now most of it. (At that volume, workers and the database would step up too; the table is the floor, not a forecast.)
- **The tail is 3½× the average.** p95 $0.0045 against a mean of $0.0013: the invoices that escalated to the stronger model.
- **Every paid plan clears its model cost by a wide margin**: Pro's $1.98 of model cost at full use against $107.63. The real question for this business is customers, not tokens: 1.2 Starter customers cover staging's floor. Production's floor will be higher (Chapter 6).
- **Acme's 79% margin** is after its share of the AWS bill ($22.34, shared by invoice count). Globex costs $9.31 and pays nothing: that's what a trial costs, bounded by its cap.
- **47 invoices are unpriced**, and the report says so: none of Globex's 25 got a successful real call (its 6 calls hit the overload), and the rest of the gap is Acme invoices from the overloaded run, or extracted by the fake model.

The numbers are December's and partial. This report is meant to run on the 1st of each month for the month before, with that month's AWS usage from `aws_costs.ps1`.

---

## 12B.5 Demo D: cost levers, measured

```powershell
docker compose run --rm --no-deps api python -m app.cost_levers
```
```
Cost levers for 2026-12: 55 model calls for 38 answered invoices (1.08 per invoice), $0.0500 ($0.00132 per invoice)
             also: 129 calls skipped by an open circuit breaker (not sent, not billed); 5 invoices got no answer

Routing      strong model (gemini-3.8-flash) for everything: $0.0738 (+47% vs actual). Saved $0.0238. Escalated 2, fell back 0 (estimate: same tokens)
Duplicates   13 re-uploads answered without a model call: saved about $0.0171
Failed calls 15 calls that didn't succeed cost $0.0000
Tokens       34,440 in ($0.0111, 22% of cost), 14,763 out ($0.0389)
Price change the same calls at 2027-01-01 prices: $0.0574 (+15%)
Batch/Flex   the same calls at half price: $0.0250, saving $0.0250 (only for work that can wait: backfills, re-extraction, evals)
```

| Lever | Result | What it means |
|---|---|---|
| Routing (Chapter 9) | $0.050 instead of $0.074 (−32%) | Only 2 of 38 invoices needed the strong model. The estimate prices the same tokens on the strong model |
| Duplicates | $0.050 instead of about $0.067 (−25%) | Customers do re-send files; a content hash makes it free |
| Failed calls | $0 for 15 | The 503s weren't billed; the cost is time, and the retries |
| Tokens | Output is 78% of cost | ~900 tokens in, ~390 out per invoice. Asking for less output saves more than sending less input |
| 1 January 2027 | +15% | 3.8 Flash doubles; only escalations use it. A higher escalation rate would feel this more |
| Batch/Flex | −50% | Not for uploads (a 60-second wait SLO); right for re-extraction like this demo's, and for eval runs |

At this volume, every model lever together is worth cents a month, and removing staging's idle load balancer is worth $18. At 100,000 invoices it reverses: the model is ~$130 a month, routing alone saves ~$60, and the load balancer is a rounding error. **Work on whichever dominates now.**

---

## 12B.6 What went wrong

> **The tag call failed, and the reason was the account, not the command.** "Linked account doesn't have access to cost allocation tags": only an organisation's management account can activate them. Worth checking on day one in any company account; tags can't be applied backwards to months already billed.

> **My apply step switched 11 alarms back on.** The plan showed "3 to add, 11 to change": every alarm going `actions_enabled = false -> true`. Staging is paused, so its alarms are silenced by applying with `-var alarms_enabled=false` (Chapter 4), and my instructions left that out. The apply went ahead, re-enabling emails about a site that's down on purpose; a second apply put them back. The lasting fix: `alarms_enabled = false` in `terraform.tfvars` (not committed), so a plain `terraform apply` can't undo it. Read the whole plan, not just the count of things added.

> **The first cost report said $0.0000.** It ran while 46 jobs were still queued, and then the switch back to the fake model let the fake provider finish them. The report averaged over all invoices, priced or not. It now prices only invoices with a successful real call, and says how many it left out.

> **A fix that "didn't change anything".** After unzipping a report fix, the output was byte-for-byte the same: `docker compose run` uses the image, and the code is copied into it at build time. `docker compose up -d --build` first.

> **Skipped calls counted as failures.** The first `cost_levers` output said "144 calls that didn't succeed". 129 of them were the router noting an open circuit breaker: no request sent, nothing billed. They're now reported separately.

> **Gemini's fallback was on the same provider.** See 12B.4: both models were overloaded at once.

---

## 12B.7 Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `AccessDeniedException ... Linked account doesn't have access to cost allocation tags` | A member account in an organisation | The management account activates tags; or one account per environment |
| Budget shows $0 while things run | Credits counted (the default) | `include_credit = false` (in `budgets.tf`) |
| `aws ce ...` JSON filter errors in PowerShell 5 | PowerShell strips quotes from JSON arguments | Put the JSON in a file: `--filter file://...` (`aws_costs.ps1` does) |
| Upload answers 402 | The tenant's plan limit | `python -m app.metering usage`; `set-plan` to change plans |
| Starting the agent answers 402 | The agent is a Pro feature | `set-plan <tenant> pro` |
| More invoices accepted than the cap | Quota checked without the lock (or SQLite) | Postgres, and the locked check before saving |
| Cost report: "no successful real model call" | Queue not drained, failures, or the fake provider | Wait for `app.jobs status` to show 0; check `extraction_runs` by provider |
| Report output unchanged after a code change | The image wasn't rebuilt | `docker compose up -d --build` |
| Many `skipped` rows in `extraction_runs` | A circuit breaker was open (the provider was failing) | Look at the `failed` rows' errors; re-extract with `make_work` later |
| Terraform wants to set `actions_enabled` true on paused staging | `alarms_enabled` not set | `alarms_enabled = false` in `terraform.tfvars` |

---

## 12B.8 Checklist

You've seen cost and pricing in practice when you can:

- [ ] Show a tenant's usage for a month, and explain every invoice in its bill from events
- [ ] Hit a trial's cap and get 402, with duplicates still answered
- [ ] Explain why the quota check needs a lock, with the numbers from the race
- [ ] Read the AWS bill by usage type and say which costs are fixed
- [ ] Explain why a budget must ignore credits, and what the forecast alert is for
- [ ] Say what one invoice costs today, at 10,000 a month, and what dominates each
- [ ] Name the model lever worth the most on your traffic, and the price change coming
- [ ] Say why a same-provider fallback didn't survive Google's overload

---

**Next:** Chapter 13, Enterprise readiness.
