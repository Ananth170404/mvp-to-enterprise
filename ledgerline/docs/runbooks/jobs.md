# Job runbooks

## dead-letters

**Means:** jobs failed 3 times and were moved to the dead-letter queue. Their invoices are stuck.

**First:** the worker's `job_failed` / `job_poison` log lines: same error for all? `python -m app.jobs status`.

**Fix the cause first, then** `python -m app.jobs redrive` to send them back. Redriving before
fixing just refills the dead-letter queue. A single malformed document: mark that invoice
`extraction_failed` and leave it for review.

## oldest-waiting

**Means:** the oldest waiting job is over 15 minutes old.

**First:** are workers running? `aws ecs describe-services --services ledgerline-staging-worker`.
Desired 0 with a backlog: autoscaling (Chapter 11, target tracking on backlog per worker) hasn't
reacted; set the desired count by hand. Workers running but slow: [extraction-slow](#extraction-slow).
Workers paused with "Database unreachable": the database (Chapter 11, drill A).

## extraction-slow

**Means:** p95 extraction time over 2 minutes in the last hour.

**First:** the model provider's latency (extraction_runs durations by model); escalations to the
strong model rising; worker count vs backlog. Large PDFs?

## extraction-failures

**Means:** over 20% of extractions failed in the last hour (at least 5).

**First:** `extraction_runs` errors by model:
`select model, route_role, left(error, 120), count(*) from extraction_runs where status = 'failed' and created_at > now() - interval '1 hour' group by 1,2,3 order by 4 desc;`
- **503 "high demand" / 504 from Gemini:** the provider is overloaded, on every model at once
  (Chapter 12 saw this). Nothing to fix on our side; the circuit breaker skips calls. Re-extract
  afterwards: `python -m app.make_work --count N`. See [llm.md#provider-overloaded](llm.md#provider-overloaded).
- **401/403:** the API key (rotated? out of credit: HTTP 402?).
- **Validation failures after a prompt change:** roll back the prompt version; run the evals (Chapter 9).
