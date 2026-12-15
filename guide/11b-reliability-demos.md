# Chapter 11, part 2: Reliability in practice

> **In this part:** Ledgerline gets four SLOs, a burn-rate report and Grafana alerts, then gets broken on purpose: the database stopped and hung, the queue frozen, uploads stepped up to 10 a second. The first drills found three serious problems. A database outage was a 500 and a traceback per request, each after 4 seconds. A frozen queue froze the whole API, health checks included. And with a backlog, a database outage sent jobs to the dead-letter queue. Each got a fix, and the drills ran again. The load test then showed what breaks first: not the API, but extraction. On AWS, workers scale on backlog per worker, sized from the SLO; for a small batch from zero that was slower than Chapter 6's simple rule. Concepts are in [part 1](11-reliability-and-scale.md).

Run between 9 and 15 December 2026, on a Windows laptop (PowerShell 5, Docker Desktop) and AWS staging (ap-southeast-2), with the fake model (no model costs). Some measurements were also taken in my Linux workspace, against Postgres, a fake SQS (moto), Prometheus and k6 binaries, before sending each change. Those are labelled "(workspace)".

---

## Contents

- [11B.1 What changed in the code](#11b1-what-changed-in-the-code)
- [11B.2 Demo A: SLOs, a report and alerts](#11b2-demo-a-slos-a-report-and-alerts)
- [11B.3 Demo B: the database goes away](#11b3-demo-b-the-database-goes-away)
- [11B.4 Demo C: the queue freezes](#11b4-demo-c-the-queue-freezes)
- [11B.5 Demo D: load test](#11b5-demo-d-load-test)
- [11B.6 Demo E: workers scale on backlog per worker (AWS)](#11b6-demo-e-workers-scale-on-backlog-per-worker-aws)
- [11B.7 What went wrong](#11b7-what-went-wrong)
- [11B.8 Troubleshooting](#11b8-troubleshooting)
- [11B.9 Checklist](#11b9-checklist)

---

## 11B.1 What changed in the code

| File | What it does |
|---|---|
| [`app/slo.py`](../ledgerline/app/slo.py) | New. Four SLOs as PromQL (good ÷ total), and the multiwindow burn-rate alerts (1h/5m at 14.4, 6h/30m at 6, 3d/6h at 1). |
| [`scripts/slo_report.py`](../ledgerline/scripts/slo_report.py) | New. Each SLO's good-event share over 5m, 30m, 1h and 6h, burn rates, and which alerts would be firing. `--watch 30` repeats. |
| [`scripts/setup_grafana.py`](../ledgerline/scripts/setup_grafana.py) | New. Creates the "Ledgerline SLOs" dashboard and 12 alert rules through Grafana's API, from `app/slo.py`. Safe to run again. |
| [`deploy/load/uploads.js`](../ledgerline/deploy/load/uploads.js), `k6` service | New. Signs in, then uploads the same PDF with a unique comment after `%%EOF`, so every request is a new invoice. Stepped arrival rates (`RATES=1,2,5,10`); thresholds are the upload SLOs. Waits for `/readyz` first. |
| [`app/observability.py`](../ledgerline/app/observability.py) | Job-wait histogram gets a 60 s bucket edge (the SLO threshold); a gauge of database connections in use. |
| [`app/main.py`](../ledgerline/app/main.py) | Upload and PO import are plain `def` (run in a thread), not `async def`. Database errors and pool timeouts become 503 with `Retry-After: 5`, one log line each. A failed queue send logs a warning; a successful one sets `queued_at`. |
| [`app/db.py`](../ledgerline/app/db.py) | Pool size, overflow and wait (5 s) configurable. libpq timeouts: connect 3 s, unacknowledged TCP data 5 s. A breaker: 5 s of failing fast after a connection failure, then one request checks (half-open). |
| [`app/jobs.py`](../ledgerline/app/jobs.py) | Queue clients per purpose: sending has 2 s to connect, 3 s to answer and one try; receiving has a 30 s read timeout for long polls. `mark_queued`. |
| Migration [`0009`](../ledgerline/migrations/versions/0009_invoice_queued_at.py) | `invoices.queued_at`, and a partial index on invoices still "uploaded" and never queued. |
| [`app/maintenance.py`](../ledgerline/app/maintenance.py), [`app/worker.py`](../ledgerline/app/worker.py) | The outbox: every minute the worker sends jobs for invoices saved but never queued. Before taking a job, the worker checks the database; while it's down, it waits (2, 5, 10, 30 s) instead of taking jobs. |
| [`app/config.py`](../ledgerline/app/config.py), [`app/security.py`](../ledgerline/app/security.py) | `RATE_LIMITS` overrides for load tests (refused in production); `DB_POOL_*`. |
| [`infra/modules/environment/worker.tf`](../ledgerline/infra/modules/environment/worker.tf) | Scale-out becomes target tracking on jobs waiting ÷ jobs in progress (SQS metrics, metric math), target = job-wait SLO ÷ seconds per job. Chapter 6's scale-in rule kept. The worker may send to the queue (the outbox). |
| [`app/make_work.py`](../ledgerline/app/make_work.py), [`scripts/make_work.ps1`](../ledgerline/scripts/make_work.ps1) | Queue re-extraction for N saved invoices, as a one-off ECS task inside the VPC: load for staging's workers without a sign-in. |
| Tests | `test_slo.py`, `test_reliability.py` (503 and fail-fast, half-open, the outbox, the worker pausing, client timeouts), `test_make_work.py`. 140 tests in all. |

---

## 11B.2 Demo A: SLOs, a report and alerts

**Cost:** nothing.

```powershell
cd ledgerline
Add-Content .env "`nRATE_LIMITS=upload=100000/3600"
docker compose up -d --build
docker compose run --rm --no-deps api python -m scripts.setup_grafana
docker compose run --rm --no-deps api python -m scripts.slo_report
```

`setup_grafana` creates the dashboard at `http://localhost:3000/d/ledgerline-slos` (good-event share and burn rate per SLO, connections in use, uploads per second by status) and 12 alert rules in the folder "Ledgerline SLOs". The local Grafana lets the API container in without a login.

`slo_report` after the first database drill (11B.3):

```
SLO                     target     good 5m    good 30m     good 1h     good 6h   burn 5m / 1h / 6h
upload_availability      99.5%       5.06%      28.74%      28.74%      28.74%   189.9 / 142.5 / 142.5
upload_latency           99.0%       5.06%      28.74%      28.74%      28.74%   94.9 / 71.3 / 71.3
job_wait                 95.0%     100.00%     100.00%     100.00%     100.00%   0.0 / 0.0 / 0.0
extraction_success       99.0%     100.00%     100.00%     100.00%     100.00%   0.0 / 0.0 / 0.0

Alerts that would be firing:
  PAGE   Uploads succeed: burn 142.5x over 1h and 189.9x over 5m, above 14.4x (2% of the 30-day budget per hour)
  PAGE   Uploads are fast: burn 71.3x over 1h and 94.9x over 5m, above 14.4x (2% of the 30-day budget per hour)
  ...
```

"Uploads are fast" paged too, though nothing was slow: failures took 4 seconds each (11B.3). Failing slowly hurts two SLOs.

---

## 11B.3 Demo B: the database goes away

**Cost:** nothing. Two windows: steady uploads in one, the outage in the other.

```powershell
# Window 1: one upload a second for 4 minutes
docker compose --profile load run --rm -e RATES=1 -e STAGE=240s k6 run /scripts/uploads.js

# Window 2, about 60 s in
docker compose stop db
1..8 | % { curl.exe -s -o NUL -w "readyz %{http_code} in %{time_total}s  " http://localhost:8007/readyz; curl.exe -s -o NUL -w "livez %{http_code}`n" http://localhost:8007/livez; Start-Sleep 15 }
docker compose start db
Start-Sleep 30
docker compose run --rm --no-deps api python -m app.jobs status
docker compose logs worker --since 10m | Select-String "Database"
```

**Results, before and after:**

| Database down ~3 min, 1 upload/s | Before | Fix 1 | Fix 2 |
|---|---|---|---|
| Failed uploads | 174 of 250 | 160 of 249 | 164 of 249 |
| Answered as | **500**, a full traceback each | 503 `Retry-After` | 503 `Retry-After` |
| Upload time, median / p95 / p99 | 3.88 s / 4.01 s / 4.33 s | 47 ms / 7.91 s / 7.92 s | **16 ms / 4.59 s / 7.87 s** |
| `/readyz` / `/livez` | 503 / 200 | 503 / 200 | 503 / 200 (`/readyz` took 4–8 s) |
| Jobs waiting at the start | 0 | n/a | **79** |
| Jobs dead-lettered | 0 | n/a | **0** |

- **Before:** every request did a fresh name lookup for the stopped container, `failed to resolve host 'db'`, and failed after about 4 s with a traceback in the log: 174 of them for one outage. Uploads came back the moment the database did (17:45:04), so the high failure share was simply the outage's length.
- **Fix 1** (503, 5 s of failing fast): every failure became a clean 503, and the median dropped to 47 ms. But when each fail-fast window ended, every request arriving during the next database check also waited on it, about 8 s each on Docker Desktop: p95 7.9 s.
- **Fix 2** (half-open, timeouts): one request checks while the rest keep failing fast; median 16 ms, p95 4.6 s. The tail that's left is the checking request itself: about one upload in every cycle waits for the lookup to fail.
- **The worker:** "Database unreachable; not taking jobs until it's back" at 06:07:36, then "Database is back after 172 s; taking jobs again". The 79 waiting jobs stayed in the queue; none were dead-lettered.

**Why the worker change mattered (workspace):** with the original worker, a 2-minute outage with 21 jobs waiting sent **all 21 to the dead-letter queue**. Each was taken, failed in a second, and used up its 3 deliveries within 90 s. With the fix, an outage with 743 jobs waiting lost none.

**A database that hangs instead of refusing (workspace).** Dropping packets to Postgres (as in a network partition) for 40 s, under 1 upload a second:

| | Before the timeouts | After (connect 3 s, TCP 5 s) |
|---|---|---|
| Failed uploads | 15, each **hanging 30 s** until k6 gave up | 38, all 503 |
| p95 upload time | 30 s | 3.0 s |
| Slowest | 30 s | 8.3 s (a pooled connection's 5 s timeout, then a 3 s connect) |

Nothing failed before the timeouts, so nothing (the breaker, the 503s, the alerts on errors) could react. A hang is worse than a refusal.

---

## 11B.4 Demo C: the queue freezes

**Cost:** nothing. `docker compose pause` freezes the queue's container: connections open but nothing answers, as with a hung dependency.

```powershell
# Window 1
docker compose restart elasticmq api worker mcp
docker compose --profile load run --rm -e RATES=1 -e STAGE=180s k6 run /scripts/uploads.js

# Window 2, about 60 s in
docker compose pause elasticmq
1..9 | % { curl.exe -s -o NUL -m 30 -w "livez %{http_code} in %{time_total}s`n" http://localhost:8007/livez; Start-Sleep 5 }
docker compose unpause elasticmq
Start-Sleep 90
docker compose exec db psql -U ledgerline -d ledgerline -c "select status, queued_at is null as never_sent, count(*) from invoices where created_at > now() - interval '10 minutes' group by 1, 2"
docker compose logs worker --since 10m | Select-String "never sent|still unreachable"
```

**Results:**

| Queue frozen | Before | After |
|---|---|---|
| `/livez` | `000` after **30 s**, 8 times in a row | 200 in **~10 ms**, every time |
| Uploads | 169 of 178 failed (30 s timeouts) | **190 of 190 succeeded** |
| Upload time during the freeze | 30 s (then failed) | up to 7.2 s (p95 6.9 s), then saved |
| Invoices never queued | Left "uploaded" until the hourly sweep marked them failed | "Queued 40 invoice(s) whose extraction was never sent", then 0 left |

**What happened before:** the upload handler was `async def` but called the queue (and the database, and file storage) with blocking calls. The first upload to wait on the frozen queue blocked the server's only event loop, and every other request queued behind it, `/livez` included. On AWS, the load balancer would mark healthy tasks unhealthy and ECS would replace them, while the real problem was the queue.

**The pause lasted 5 minutes, not 45 seconds:** each `livez` probe waited its full 30 s timeout, so the probe loop itself ran long.

**What's left:** the 40 uploads made during the freeze waited up to 7 s each for the queue client to give up. With the outbox in place, the request could skip that wait entirely (save, return, let the worker send it), at the cost of a minute's delay for every upload while the queue is down.

---

## 11B.5 Demo D: load test

**Cost:** nothing. The local fake model takes 10 s per extraction, like a real one.

```powershell
docker compose restart elasticmq api worker mcp
docker compose --profile load run --rm -e RATES=1,2,5,10 -e STAGE=30s k6 run /scripts/uploads.js
docker compose run --rm --no-deps api python -m app.jobs status
docker compose run --rm --no-deps api python -m scripts.slo_report
docker compose up -d --scale worker=4
Start-Sleep 120
docker compose run --rm --no-deps api python -m app.jobs status
docker compose up -d --scale worker=1
docker compose restart elasticmq api worker mcp        # empties the local queue
```

**Results** (1, 2, 5 and 10 uploads a second, 30 s each):

| | Value |
|---|---|
| Uploads | **674 of 674** succeeded, 0 errors |
| Upload time, median / p95 / p99 | 53 ms / 622 ms / **1.5 s** (the 1 s SLO line is crossed at 10/s) |
| Jobs waiting afterwards | **665** |
| Job wait, good in the last 5 min | **24.5%** (target 95%): burn 15.1x over 5m, 14.9x over 1h, which pages |
| Four workers for 2 minutes | 665 → 640 waiting |

**What breaks first is extraction, not the API.** One worker clears about 6 jobs a minute; the peak brought 600. Keeping job wait under a minute at 10 uploads a second, with 10-second jobs, needs about 100 extractions at once. Worker count has to follow the backlog, and so does the database connection limit and the model provider's rate limit that 100 workers would hit. Without the job-wait SLO this test would have passed.

An earlier run looked like a success for the wrong reason (11B.7): the model delay hadn't taken effect, so extraction was instant and job wait stayed at 100%.

---

## 11B.6 Demo E: workers scale on backlog per worker (AWS)

**Cost:** about $1 from free-plan credits. The staging database had restarted itself 7 days after being stopped and ran for about a day; workers ran for about 20 minutes.

The change (Terraform plan: 1 to add, 1 to change, 2 to destroy):
- scale-out becomes target tracking on **jobs waiting ÷ jobs in progress**, with target 60 s ÷ 15 s = **4**
- the old scale-out alarm goes
- the worker's IAM policy gains `sqs:SendMessage` for the outbox

Load: `make_work.ps1 -Count 30` queues 30 re-extraction jobs from inside the VPC. Uploading needs a Cognito sign-in, so it can't come from a script. 30 jobs matches Chapter 6's run.

```powershell
cd ledgerline\infra\staging
terraform plan -var alarms_enabled=false
terraform apply -var alarms_enabled=false
cd ..\..\..
git push                                  # wait for Deploy to staging

cd ledgerline
Unblock-File .\scripts\make_work.ps1
.\scripts\make_work.ps1 -Count 30
# the watch loop from Chapter 6, every 20 s, in a second window
aws application-autoscaling describe-scaling-activities --service-namespace ecs --resource-id service/ledgerline-staging/ledgerline-staging-worker --max-items 4 --query "ScalingActivities[].[StartTime,Description,StatusCode]" --output table
aws rds stop-db-instance --db-instance-identifier ledgerline-staging --query "DBInstance.DBInstanceStatus" --output text
```

**Results, minute by minute:**

```
12:40:48  jobs waiting/in progress: 30  0   workers desired/running: 0  0    <- queued
12:46:21  jobs waiting/in progress: 30  0   workers desired/running: 0  0
12:46:47  jobs waiting/in progress: 30  0   workers desired/running: 3  0    <- target tracking: 0 -> 3
12:47:11  jobs waiting/in progress: 30  0   workers desired/running: 3  3
12:47:37  jobs waiting/in progress: 27  3   workers desired/running: 3  3    <- first jobs start
12:49:45  jobs waiting/in progress: 15  3   workers desired/running: 3  3
12:51:29  jobs waiting/in progress: 3   3   workers desired/running: 3  3
12:52:20  jobs waiting/in progress: 0   0   workers desired/running: 3  3    <- all done
13:04:49  jobs waiting/in progress: 0   0   workers desired/running: 3  3
13:05:15  jobs waiting/in progress: 0   0   workers desired/running: 0  0    <- scaled in
```

The alarm target tracking created: `ALARM`, "3 datapoints [30.0 (07:14), 30.0 (07:13), 30.0 (07:12)] were greater than the threshold (4.0)". With no worker busy, the formula divides by 1, so 30 waiting reads as 30 per worker. Scaling activities: "Setting desired count to 3" at 12:46:22, "Setting desired count to 0" at 13:04:53.

**Against Chapter 6, same 30 jobs, same maximum of 3:**

| | Ch 6: step scaling | Ch 11: target tracking |
|---|---|---|
| Scale-out decision | +2 at ~3 min, +1 three minutes later | **0 → 3 in one step**, at **5 min 34 s** |
| First job starts | ~3½ min | ~6¾ min |
| All 30 done | ~8½ min | **~11½ min** |
| Back to 0 | ~12 min after the last job | ~12½ min after the last job |

What this shows:

1. **Target tracking scaled from zero** (some sources say it can't), and sized the fleet in one step. The formula wanted about 8 workers; the staging maximum of 3 capped it.
2. **It decided later.** Its alarm needs three one-minute data points above the target; Chapter 6's needed one. SQS metrics also arrive a minute or so late. For a small batch from zero, the simple rule finished 3 minutes sooner.
3. **The job time was a guess, and wrong.** Three workers cleared 30 jobs in about 4¾ minutes: about **28 s per job**, not the 15 s of the fake model alone. The target should have been 60 ÷ 28 ≈ 2. Measure it (`ExtractionDuration` in CloudWatch) and allow for everything around the model call.
4. **So use both:** a step rule to wake one worker from zero quickly, target tracking to size the fleet for a real backlog, and the safe scale-in rule. Or keep a minimum of one worker (production does) and skip the wake-up delay altogether.

---

## 11B.7 What went wrong

> **Staging deploys had failed for three weeks, and nobody knew.** Every push since 22 November failed at "Migrate, then roll out the new version": the migration task couldn't reach the stopped database (`connection timeout expired`, later `server closed the connection unexpectedly`). The pipeline did the safe thing, "Migration failed … The app was NOT updated", so staging kept running the code of its last good deploy, on 22 November. But `main` was red for three weeks and no alert went anywhere. Pausing an environment should pause its deploys too (or skip them with a clear message), and a failed deploy should notify someone. The first green deploy in this chapter shipped Chapters 9, 10 and 11 at once.

> **`alembic check` caught a mistake in migration 0009.** The migration created a partial index (`ix_invoices_unqueued`) that the `Invoice` model didn't declare, so CI's "Migrations on real Postgres" job failed with "New upgrade operations detected: remove_index". The migration itself was fine; it was tested up and down, but `alembic check` wasn't run before sending it. The fix declares the index on the model too. That check exists to stop the model and the database from drifting apart.

> **`make_work` wasn't in the production image.** The first run ended "No module named scripts.make_work": the production image contains only `app/` and the migrations, by design. It moved to `app/make_work.py`, as Chapter 5's drill lives in `app/drill.py`.

> **"Cannot be loaded … not digitally signed."** `Expand-Archive` copies a downloaded zip's "from the internet" mark onto every file, and the execution policy refuses such scripts. `Unblock-File .\scripts\make_work.ps1` clears it for that file only.

> **A load test that measured the wrong thing.** After Drill C, `docker compose up -d` failed with "cannot start a paused container" (the queue was still paused at that moment), so the API and worker weren't recreated, and the new model delay never took effect. The load test then ran with instant extraction, and job wait looked perfect. Check `docker compose ps` after changing settings, before trusting a test.

> **k6 started before the API.** Right after a rebuild, k6's first request got "connection refused" and the script crashed with `Cannot read property 'match' of undefined`. The script now waits for `/readyz` and says clearly if the API isn't up.

> **"The API didn't recover"... but it had.** After the first database drill, the last 5 minutes showed 5% good, which looked like uploads failing after the database was back. Counting uploads per minute from the logs showed the truth: failures stopped at 17:45:04, seconds before the test ended. Get the per-minute numbers before concluding anything from a window average.

> **The staging database restarted itself.** RDS starts a stopped instance again after 7 days; staging's had been running (and costing) for about a day when this chapter needed it. It's stopped again; the next automatic restart is 7 days later.

---

## 11B.8 Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| k6: `connection refused`, then `Cannot read property 'match'` | The API was still starting (older script) | Wait for `/readyz`; the current script waits by itself |
| k6: every upload 429 | The per-user upload limit | `RATE_LIMITS=upload=100000/3600` in `.env` (local only) |
| `docker compose up -d`: "cannot start a paused container" | A drill left a container paused | `docker compose unpause elasticmq`, then `up -d` again |
| Job wait stays at 100% under load | The model delay isn't set, or the worker wasn't recreated | `docker compose ps`; check `FAKE_LLM_DELAY_SECONDS` isn't 0 |
| `slo_report`: "no traffic" | No events in that window | Run some uploads; no traffic isn't an outage |
| `setup_grafana` prints nothing | Grafana unreachable or not ready | `curl.exe http://localhost:3000/api/health`; run it again |
| Uploads 503 for 5 s after the database is back | The fail-fast window | Expected; then one request checks and traffic resumes |
| Invoices stay "uploaded" after a queue outage | The outbox hasn't run yet, or the worker can't send | Wait a minute; worker log "never sent"; on AWS, the worker role needs `sqs:SendMessage` |
| CI: "New upgrade operations detected" | The model and migrations disagree | Declare the index or column on the model; `alembic check` locally |
| ECS task: "No module named scripts…" | `scripts/` isn't in the production image | Put task entry points in `app/` |
| PowerShell: "not digitally signed" | The downloaded-file mark | `Unblock-File` on that script |
| Workers take ~6 min to start from zero | Target tracking waits for 3 data points | Add a step rule to wake one worker, or keep a minimum of 1 |

---

## 11B.9 Checklist

You've seen reliability and scale in practice when you can:

- [ ] Read the SLO report and say which SLO is burning, how fast, and what users see
- [ ] Stop the database under load and get fast 503s, a paused worker and no dead letters
- [ ] Explain why a hung database needs timeouts and a refused one needs a breaker
- [ ] Freeze the queue and keep `/livez` fast, uploads saved, and missed jobs sent later
- [ ] Explain why one blocking call in an `async def` froze the whole API
- [ ] Run a stepped load test and name what broke first, and why it wasn't the API
- [ ] Size a worker autoscaling target from an SLO and a measured job time
- [ ] Say when target tracking is slower than a step rule, and how to combine them
- [ ] Notice a deploy pipeline that has been failing, and make sure someone would be told

---

**Next:** Chapter 12, Cost and pricing.
