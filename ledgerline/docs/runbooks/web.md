# Web runbooks

## availability-burn

**Means:** more 5xx responses than the availability SLO (99.5%) allows, fast (1 h / 5 min
windows: page) or slow (6 h / 30 min: ticket). Chapter 11.

**First:** the dashboard's request panel: which routes, since when; `Ledgerline/<Env>/Errors` saved
query; Sentry for the stack trace. Did a deploy just happen (`scripts/dora.py`)?

**Usual causes**
- *A bad deploy:* roll back: redeploy the previous image (re-run the last good "Deploy to
  staging" job, or `scripts/deploy_ecs.sh` with its image).
- *Database unreachable or out of connections:* 503s with `Retry-After` (Chapter 11's breaker).
  RDS status in the console; `ledgerline.db.pool.connections` on the dashboard.
- *A dependency down (queue, sign-in provider):* see [deploys.md#sign-in-provider-down](deploys.md#sign-in-provider-down).

**Escalate:** still burning after a rollback, or any sign of data exposure (Sev 1).

## latency-p95

**Means:** p95 response time over 2 s for 15 minutes.

**First:** `Ledgerline/<Env>/Slowest routes`. One route or all? CPU and memory of the app tasks.

**Usual causes:** a slow query (a missing index: Chapter 5's `EXPLAIN` tools); blocking work in a
request (Chapter 11: uploads froze the event loop); one tenant's unusual volume (rate limits).
Short-term: scale the app service's desired count up.

## no-healthy-targets

**Means:** no app task passes `/readyz`: the site is down, or the app can't reach the database.

**First:** ECS service events (`aws ecs describe-services ... --query "services[0].events[:5]"`);
RDS status: **staging's database is stopped between sessions on purpose** (Chapter 3); `/readyz`
fails then. Start it: `aws rds start-db-instance --db-instance-identifier ledgerline-staging`.

**Usual causes:** database stopped or failing over; a deploy whose tasks crash on start (config
validation refusing: read the task's last log lines); out of memory.

## uptime

**Means:** the external canary couldn't load `/readyz` through CloudFront twice in a row. Users
can't reach the site, whatever the inside looks like.

**First:** load the site yourself. If it works: CloudFront or DNS trouble, or the canary itself
(its logs in CloudWatch Synthetics). If it doesn't: as **no-healthy-targets**.

## error-logs

**Means:** more than 10 ERROR log lines in 15 minutes.

**First:** Sentry groups them; `Ledgerline/<Env>/Errors` for the raw lines. New since a deploy?
Errors with no user impact are still worth a ticket: they hide the next real one.
