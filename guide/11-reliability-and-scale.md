# Chapter 11: Reliability and scale

> **In this chapter:** service level objectives and error budgets, burn-rate alerts that page for real problems and not for single errors, load testing to find what breaks first, failure drills, timeouts and failing fast, back-pressure and outboxes, and scaling workers on the backlog an SLO allows.
>
> **Part 2, [Reliability in practice](11b-reliability-demos.md),** gives Ledgerline four SLOs, a burn-rate report and Grafana alerts, then breaks it on purpose. Stopping the database turned every upload into a 500 with a traceback, each after 4 seconds. Freezing the queue froze the **whole API**, health checks included. A load test showed uploads holding 10 a second while extraction fell 600 jobs behind. Each finding has a fix, and the drills ran again to prove it. On AWS, workers now scale on backlog per worker, sized from the SLO; for a small batch from zero that turned out *slower* than Chapter 6's simpler rule, and the reason is in the numbers.

---

## 11.1 Why it matters

Everything fails eventually: the database restarts, the queue hangs, a model provider returns 503s, traffic doubles at month end. Reliability isn't avoiding failure. It's deciding **how much failure users can tolerate**, measuring it, and making the system degrade in ways they can live with:

- A clear "try again in a few seconds" instead of a spinning page or a stack trace.
- A saved upload whose processing waits, instead of a lost one.
- One slow dependency slowing one feature, instead of the whole service.
- Being told when users are actually hurting, not every time a single request fails.

> **You can't make a system that never fails, but you can choose how it fails.** Every timeout, retry, queue and health check is a decision about failure. Make those decisions on purpose, then break the system to check them.

---

## 11.2 The words

| Term | Means |
|---|---|
| **SLI** (indicator) | A measured ratio of good events to all events: uploads that didn't fail, jobs that started within a minute |
| **SLO** (objective) | A target for an SLI over a window: 99.5% of uploads succeed over 30 days |
| **Error budget** | The failures the SLO allows: 0.5% of uploads over 30 days |
| **Burn rate** | How fast the budget is being spent: 1 spends exactly the budget over the window; 14.4 spends 2% of it in an hour |
| **SLA** | A contract with consequences (refunds). Set it looser than the SLO you run to |
| **Load test** | Traffic at controlled rates, to find limits before users do |
| **Failure drill** | Breaking a dependency on purpose, to watch what users would see |
| **Fail fast** | Answer quickly that something is unavailable, instead of waiting on it |
| **Circuit breaker** | After failures, stop trying for a while, then let one request check (half-open) |
| **Back-pressure** | Telling callers to slow down or come back later (429, 503 with `Retry-After`) |
| **Outbox** | Record the work to do in the database; send it to the queue separately, retrying until it's sent |
| **Backlog per worker** | Jobs waiting ÷ workers: the number queue workers scale on |

---

## 11.3 SLOs: promises about what users experience

Choose SLIs from what users notice, not from what's easy to measure:

| SLO | User sees when it breaks | Objective (30 days) |
|---|---|---|
| Uploads succeed | An error page instead of "uploaded" | 99.5% not 5xx |
| Uploads are fast | The upload button spins for more than a second | 99% under 1 s |
| Extraction starts promptly | An invoice sits at "uploaded" for more than a minute | 95% start within 60 s |
| Extraction succeeds | "Extraction failed" on an invoice | 99% |

Guidelines:

- **Count events, not minutes.** "99.5% of uploads" weights a busy hour more than a quiet one, as users do.
- **4xx is usually not your failure.** A bad file, a rate limit or a CSRF rejection is a correct answer.
- **Thresholds must be histogram bucket edges.** An SLO can only count "under 60 s" if 60 is a bucket boundary. Ledgerline's job-wait histogram didn't have one until this chapter.
- **Start loose, tighten with data.** An SLO you miss every week teaches people to ignore it.
- **Write down what the budget is for.** When it's healthy, ship faster and take risks; when it's spent, slow down and fix reliability. The budget is how product and engineering agree on that.

---

## 11.4 Burn-rate alerts

Alerting on every error pages for noise. Alerting on a 30-day average notices a disaster days late. Burn-rate alerts sit in between. Two windows must both be over the line: the long one says it's been going on for a while, the short one says it's still happening, so the alert clears soon after the problem does.

| Severity | Long window | Short window | Burn rate | Spends |
|---|---|---|---|---|
| Page | 1 hour | 5 minutes | 14.4 | 2% of the 30-day budget per hour |
| Page | 6 hours | 30 minutes | 6 | 5% per 6 hours |
| Ticket | 3 days | 6 hours | 1 | the whole budget over 30 days |

These numbers are from Google's SRE workbook. In the demos:
- a 3-minute database outage paged within minutes (burn 190x over 5 minutes)
- the load test paged for job wait (15x)
- nothing paged at rest, where there was no traffic to measure

> **No traffic isn't an outage.** With nothing to measure, a ratio is 0 ÷ 0. Ledgerline's rules treat no data as OK. A separate check (Chapter 3's uptime canary) covers "nobody can reach it at all".

---

## 11.5 Load testing: find what breaks first

A load test answers "at what rate does an SLO break, and which part breaks first?" Make it realistic enough to trust:

- **Exercise the real path.** Ledgerline's k6 test signs in, then uploads unique PDFs, because identical files are, by design, the same invoice.
- **Use an arrival rate, not a number of users.** "10 uploads a second" stays 10 a second when the server slows; a fixed set of virtual users quietly sends fewer, which hides the problem.
- **Step the rate up** (1, 2, 5, 10 a second) and watch every SLO, not only the endpoint under test.
- **Lift limits that protect real users,** like the per-user upload limit, but only in the test environment, and refuse that setting in production.
- **Write the test's thresholds as the SLOs,** so a run passes or fails on what users would notice.

What broke first in Ledgerline wasn't the API: uploads held 10 a second with no errors. **It was extraction.** One worker at 10 seconds a job clears 6 a minute; the test brought 600. That's normal for queue-based systems: the front door stays fast while the backlog grows behind it. It's why the job-wait SLO exists. Without it, the load test would have "passed".

---

## 11.6 Failure drills

Break one dependency at a time, under steady load, and watch four things: what users get, what health checks say, what happens to work in progress, and how it recovers.

| Drill | Before | After the fixes |
|---|---|---|
| Database stopped | Every upload a 500 with a traceback, after ~4 s; with a backlog, jobs went to the dead-letter queue | 503 `Retry-After` in milliseconds; the worker pauses; 0 jobs lost |
| Database hangs (packets dropped) | Requests hang until the client gives up (30 s) | Fails in ~3 s (connect and TCP timeouts) |
| Queue frozen | **The whole API froze, `/livez` included**; 95% of uploads failed | Uploads saved; `/livez` stays ~10 ms; missed jobs sent later |
| 10x load | Uploads fine; extraction 600 jobs behind | Workers scale on backlog (part 2) |

Two lessons that apply everywhere:

- **A blocking call in async code freezes everything.** Ledgerline's upload handler was `async def` but made blocking database and queue calls. One hung queue call stopped the event loop, and with it every request, health checks included. A load balancer would then mark healthy tasks unhealthy and replace them: a restart storm caused by a hung queue. Run blocking work in threads (a plain `def` in FastAPI), or use async clients throughout.
- **Liveness and readiness answer different questions.** `/livez` asks whether the process works; restart it if not. `/readyz` asks whether it can serve right now; send traffic elsewhere if not. During the database drill `/readyz` said 503 and `/livez` said 200. That's right: restarting wouldn't bring the database back.

---

## 11.7 Timeouts, failing fast and circuit breakers

Every call to another system needs a timeout. The default is often "forever", and forever is what a network partition gives you.

| Call | Ledgerline's setting | Why |
|---|---|---|
| Database connect | 3 s | A dropped connection fails instead of hanging |
| Database TCP data | 5 s unacknowledged | Catches a connection that went silent mid-query |
| Waiting for a pooled connection | 5 s | Beyond that, the database is overloaded: say so |
| Queue send (web app) | 2 s connect, 3 s read, one try | The outbox retries later, so retrying in the request only makes the person wait |
| Queue receive (worker) | 30 s read | Must exceed the 20 s long poll |

Then fail fast. After a database connection fails, Ledgerline answers 503 for the next 5 seconds without trying. When the 5 seconds are up, **one** request checks whether it's back (half-open) while the rest keep failing fast. Without that half-open step, every request arriving during the check also waited on the dead host: about 8 seconds each on Docker Desktop.

**The trade-off you're left with:** the request that does the check still waits. Checking in the background instead removes that wait for users, but adds a few seconds of 503s after the database comes back. Choose by which hurts your users more.

---

## 11.8 Back-pressure and outboxes

When a dependency is down, decide where the work waits:

- **In the queue** (the worker can't reach the database): don't take jobs. Each job a worker takes and fails uses up one of its deliveries, and three failures send it to the dead-letter queue. Ledgerline's worker checks the database before taking a job and backs off while it's down. A 3-minute outage with 79 jobs waiting lost none.
- **In the database** (the web app can't reach the queue): the invoice is already saved, so record that its job wasn't sent (`queued_at` is empty) and send it later. That's an outbox. Ledgerline's worker sends missed jobs every minute; after the queue drill, 40 were sent automatically.
- **With the caller** (the system is overloaded or a dependency is down): answer 429 or 503 with `Retry-After`, so clients and load balancers back off instead of hammering.

> **A queue protects you from slow consumers, not from a missing queue.** "Save, then send" has a gap between the two steps. Close it with an outbox, or by sending in the same transaction (a transactional outbox table read by a relay), or accept the gap and have a sweep that notices.

---

## 11.9 Scaling on what the SLO allows

For queue workers, the number to scale on is **backlog per worker**, and the target comes straight from the SLO:

```
target backlog per worker = acceptable wait ÷ time per job
                          = 60 s ÷ 15 s = 4 jobs waiting per worker
```

Target tracking then keeps waiting ÷ workers near the target, sizing the fleet in one step. Ledgerline counts workers as **jobs in progress**, because each worker handles one job at a time, so it needs only SQS's free metrics, not Container Insights.

What the staging run showed:

- **It sized correctly in one step:** 30 waiting → the maximum of 3 at once (the formula wanted about 8).
- **It decided later than the simple rule did:** 5½ minutes, against Chapter 6's 3. Its alarm waits for three one-minute data points; the old one acted on one. For a small batch from zero, the old rule finished first: 8½ minutes against 11½.
- **The input was wrong:** jobs took about 28 s on a worker, not the 15 s assumed, so the target should have been 2. Measure the time per job (Ledgerline records it: `ExtractionDuration` in CloudWatch, `ledgerline.extraction.duration` locally) and allow for the work around it; don't guess it.

So the usual production shape is both:
- a **step rule to wake a worker from zero** (fast start for the first job)
- **target tracking to size the fleet** for a real backlog
- a **conservative scale-in rule** that never stops a worker mid-job

If a minute of start-up matters to users, keep a minimum of 1 worker, as production does.

---

## 11.10 By stage

| Stage | Practice |
|---|---|
| MVP | Health checks (`/livez`, `/readyz`); timeouts on every outside call; errors logged once with context, not as tracebacks per request |
| Early production | 2–4 SLOs from user-visible events; burn-rate alerts; one load test per release that touches a hot path; drills for the database and the queue |
| Growth | Autoscaling on the right signal (backlog per worker, requests per task); an outbox for anything sent after a commit; load tests in CI against a staging copy; an error budget policy that product signs |
| Enterprise | SLOs per customer tier; SLAs set looser than SLOs; game days across teams; capacity plans for known peaks (month end); dependency SLOs with vendors |

---

## 11.11 By product type

- **Document processing (Ledgerline):** the front door is cheap and the work behind it is slow. Watch job wait, not just HTTP latency; scale workers on backlog; keep uploads safe when processing can't run.
- **Interactive SaaS:** page latency SLOs per key page; protect the database with pool limits and timeouts; shed load with 503s before the database falls over.
- **APIs for developers:** publish the SLO; use 429 with `Retry-After`; give each customer their own rate limits so one can't use up everyone's capacity.
- **AI features:** model providers fail and slow down often. Use Chapter 9's fallbacks, budget for 503s and rate limits, and give extraction its own SLO.
- **Batch and data pipelines:** freshness SLOs ("today's report by 9 am"); idempotent steps so a retry is safe; dead-letter queues that someone actually watches.

---

## 11.12 Challenges and watch-outs

- **SLOs on things users don't feel** (CPU, error counts), or so many that none gets attention.
- **Alerts on single errors,** which page all night and train people to ignore pages.
- **Load tests that test the cache,** the same file, or a fixed set of users that slows down with the server.
- **Missing timeouts.** The default is often infinite.
- **Blocking calls in async handlers.** One slow dependency freezes everything.
- **Retries that make it worse:** retrying in the request when a later retry exists, or every client retrying at once without backoff.
- **A red pipeline nobody watches.** Ledgerline's staging deploys failed for three weeks while staging was paused, safely, but nobody was told.
- **Scaling on the wrong signal,** or on a guessed job time.
- **Signals to act on:** burn rate over 1 on any SLO for a day; dead-letter messages; p99 latency creeping toward the threshold; job wait rising at the same traffic; failed deploys.

---

## 11.13 Exercise

1. A customer says uploads "sometimes take forever". Your HTTP latency SLO is green. Where do you look?
2. The database is restarted for a minor version upgrade (about 60 s). What should users and the worker experience?
3. Your queue provider has a regional outage for 20 minutes. What happens to uploads, and what do you need to recover?
4. Month end brings 20x the usual uploads for two days. What do you change?

<details>
<summary>Suggested answers</summary>

1. At what "forever" means to them. If it's the invoice staying at "uploaded", that's job wait, not HTTP latency: check that SLO, the queue's backlog and the worker count. If it's the button, check p99 upload latency during their busy hours; a 99% SLO allows 1 in 100 to be slow.
2. Uploads get a 503 "try again in a few seconds" for about a minute, failing fast; pages load as soon as it's back. The worker stops taking jobs and resumes by itself; nothing goes to the dead-letter queue. Readiness says 503, liveness 200, and nothing restarts.
3. Uploads keep working: invoices are saved, their jobs aren't sent (`queued_at` empty), and the requests return within a few seconds. After the outage the worker sends the missed jobs within a minute or two. Watch the job-wait SLO burn, and check that nothing is left unsent.
4. Raise the worker maximum (and check that the database's connection limit covers it), keep a minimum of 1 or 2 workers during the peak, run the load test at 20x first, and agree with product what job wait is acceptable during the peak.

</details>

---

## 11.14 Cost

| Item | Cost |
|---|---|
| SLOs, report, Grafana alerts, k6 load tests, drills (local) | $0 |
| AWS demo: staging database for about a day (it restarted itself 7 days after being stopped), workers for about 20 minutes | about $1, from free-plan credits |
| Burn-rate alerts in CloudWatch (Ledgerline's 4 SLOs x 3 alerts, if built as CloudWatch alarms) | about $0.10 per alarm per month (metric math alarms cost more per metric used) |
| Target tracking on SQS metrics | $0 (SQS metrics are free; no Container Insights) |
| Container Insights, if you choose it for task counts | per-metric charges; worth it only if you use the data |

The cost that matters more is **capacity held for spikes**. A minimum of 1 worker costs a small Fargate task all month (about $10). Paying that is how you buy "the first job starts in seconds, not minutes".

---

## 11.15 Demo

[Part 2, Reliability in practice](11b-reliability-demos.md):

1. **SLOs:** four SLOs, a burn-rate report, a Grafana dashboard and 12 alert rules, all from one file.
2. **Database drill:** from 500s and tracebacks to fast 503s, a paused worker and no lost jobs, including a database that hangs instead of refusing.
3. **Queue drill:** from a frozen API to saved uploads and an outbox that catches up.
4. **Load test:** uploads at 10 a second; extraction falls behind first.
5. **Autoscaling on AWS:** backlog per worker from the SLO, measured against Chapter 6's rule.

---

## 11.16 Checklist

Your service is reliable at scale when:

- [ ] 2–4 SLOs describe what users experience, with objectives and an error budget policy
- [ ] Burn-rate alerts (two windows each) page for fast burns and ticket slow ones
- [ ] Histogram buckets include each SLO's threshold
- [ ] A load test at stepped arrival rates runs before releases that touch hot paths
- [ ] Drills for the database and the queue have been run, and fixed
- [ ] Every outside call has a timeout; pooled connections have a wait limit
- [ ] Unavailable dependencies give 503 with `Retry-After`, fast, with one log line
- [ ] No blocking calls in async handlers
- [ ] Workers don't take jobs they can't finish; dead letters are watched
- [ ] Work sent after a commit has an outbox, or a sweep that notices
- [ ] Workers scale on backlog per worker, from a measured job time, with a safe scale-in
- [ ] Failed deploys alert someone

---

**Next:** Chapter 12, Cost and pricing: what Ledgerline costs per invoice and per customer, unit economics, and pricing that covers the model bills.

Sources: [Google SRE workbook: Alerting on SLOs](https://sre.google/workbook/alerting-on-slos/) · [Google SRE book: Service Level Objectives](https://sre.google/sre-book/service-level-objectives/) · [Amazon ECS: scale on an SQS queue (backlog per task)](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-autoscaling-queue.html) · [Amazon ECS service auto scaling](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-auto-scaling.html) · [Application Auto Scaling: target tracking with metric math](https://docs.aws.amazon.com/autoscaling/application/userguide/application-auto-scaling-target-tracking-metric-math.html) · [k6: arrival-rate executors](https://grafana.com/docs/k6/latest/using-k6/scenarios/executors/ramping-arrival-rate/) · [libpq connection parameters](https://www.postgresql.org/docs/current/libpq-connect.html#LIBPQ-PARAMKEYWORDS) · [Grafana alerting provisioning API](https://grafana.com/docs/grafana/latest/developers/http_api/alerting_provisioning/)
