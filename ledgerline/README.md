# Ledgerline

An AI accounts-payable assistant: upload a vendor invoice, an LLM extracts the data, plain code checks it (arithmetic, GSTIN checksum, purchase-order match, duplicates), a person reviews and approves, and every step lands in an append-only audit log.

This is the reference implementation for the guide. It grows chapter by chapter:

| Version | Chapter | What it adds |
|---|---|---|
| v0.1 | [1. The honest MVP](../guide/01-honest-mvp.md) | Core flow, data model, LLM wrapper, checks, audit log, synthetic data, evals |
| v0.2 | [2. Production readiness](../guide/02-production-readiness.md) | Migrations as a separate step, least-privilege DB user, recovery of interrupted work, liveness/readiness, S3 storage, pinned builds, CI, secret scanning, backup drill |

## Run it

You need Docker. No API key is needed to start: the default `fake` provider answers from the synthetic data's ground truth.

```bash
cd ledgerline
cp .env.example .env
mkdir -p data
docker compose run --rm --no-deps api python -m scripts.generate_invoices   # 30 synthetic invoices + POs
docker compose up --build
```

`docker compose up` starts Postgres, runs the one-off `migrate` job (migrations, then the restricted app user, then demo data), and only then starts the API and the **worker**. Uploads put an extraction job on a queue (ElasticMQ, an SQS-compatible server); the worker takes it off and does the slow part. Open http://localhost:8000 and sign in: **Sign in** goes to a local Keycloak (the stand-in for staging's Amazon Cognito; users and passwords in [`deploy/keycloak/README.md`](deploy/keycloak/README.md)), and the development sign-in below it picks a seeded user without a password.

On Linux, if the generator can't write to `data/`, run `sudo chown 1000 data` (the container runs as a non-root user).

Things to try:

- Upload `013-po_mismatch-…pdf` and read the checks.
- Upload the same file twice: you land on the existing invoice.
- Upload a `duplicate-…` file after its original: flagged as a duplicate.
- Approve an invoice with errors as Arjun: you have to give a reason, and it's in the audit trail.
- Switch to **Meera (Globex)**: she sees none of Acme's invoices.
- Sign in as `outsider@example.com`: Keycloak knows her, Ledgerline doesn't (nobody invited her), so she gets no account (guide Chapter 7).
- `docker compose run --rm api python -m scripts.rls_check`: the database itself refuses to show or change another tenant's rows, even to a query that forgot its tenant filter.
- Stop the database (`docker compose stop db`) and compare http://localhost:8000/livez with http://localhost:8000/readyz.
- Upload, then `docker compose kill worker` while the invoice says "extracting"; `docker compose up -d worker`, and about 30 seconds later the job is retried (guide Chapter 6).
- `docker compose up -d --scale worker=3`, then `docker compose run --rm api python -m scripts.upload_many --count 20 --url http://api:8000`, and watch `docker compose run --rm api python -m app.jobs status`.

## Use a real model

```bash
# .env
LLM_PROVIDER=gemini
LLM_MODEL=gemini-3.5-flash-lite      # or gemini-3.8-flash, gemini-3.1-flash-lite
GEMINI_API_KEY=your-key
```

A free-tier key is fine for the synthetic invoices. Google may use free-tier inputs to improve its products, so **never send real invoices on a free key**.

## Measure the model

```bash
docker compose run --rm --no-deps api python -m scripts.run_evals --provider gemini \
  --models gemini-3.5-flash-lite,gemini-3.8-flash --sleep 4
```

Prints field-level accuracy, accuracy per scenario, accuracy on valid outputs only, failed calls grouped by cause (rate limit, retired model, timeout, …), cost per invoice and latency. Results are saved to `data/eval-results/`. Add `--min-accuracy 0.9` to make it exit with an error below 90%, as CI does.

Harder cases and attacks (Chapter 9):

```bash
docker compose run --rm --no-deps api python -m scripts.generate_invoices --suite hard      # multi-page, bad scans, missing fields
docker compose run --rm --no-deps api python -m scripts.generate_invoices --suite attacks   # prompt injection
docker compose run --rm --no-deps api python -m scripts.run_evals --provider gemini \
  --manifest data/generated-hard/manifest.json --sleep 4 \
  --models "gemini-3.5-flash-lite,gemini-3.8-flash,gemini-3.5-flash-lite>gemini-3.8-flash"
docker compose run --rm --no-deps api python -m scripts.run_evals --provider gemini \
  --manifest data/generated-attacks/manifest.json --sleep 4 --prompts extract-v1,extract-v2
```

`a>b` is the production route: `a` first, `b` when `a`'s answer fails the quality checks or `a` can't answer (`app/llm/router.py`). `--faults "gemini-3.5-flash-lite:503"` makes a model fail on purpose, to see the fallback.

## The exception agent and the MCP server (Chapter 10)

On an invoice in review, **Investigate with the agent** starts a run: it looks up the purchase order, the vendor and similar invoices with read-only tools, may propose a correction or a vendor email (you approve or reject them on the run's page), and finishes with a recommendation. With `LLM_PROVIDER=fake` it's a fixed checklist; with `gemini` it's `AGENT_MODEL`.

```bash
docker compose run --rm --no-deps api python -m scripts.run_agent_evals                       # harness check, free
docker compose run --rm --no-deps api python -m scripts.run_agent_evals --provider gemini --repeat 3
docker compose run --rm api python -m scripts.mcp_client --start                              # MCP: sign in, call tools
```

The MCP server runs at `http://localhost:8008/mcp` (OAuth bearer tokens from Keycloak; see `deploy/keycloak/README.md`).

## SLOs, load tests and failure drills (Chapter 11)

The service level objectives live in `app/slo.py`; the same definitions drive a report, a Grafana dashboard and burn-rate alerts.

```bash
docker compose run --rm --no-deps api python -m scripts.setup_grafana     # dashboard + alert rules (http://localhost:3000)
docker compose run --rm --no-deps api python -m scripts.slo_report        # where each SLO stands now

# Load test the upload path with k6 (needs RATE_LIMITS=upload=100000/3600 in .env)
docker compose run --rm --no-deps api python -m scripts.generate_invoices --count 5 --seed 11 --out data/load
docker compose --profile load run --rm k6 run /scripts/uploads.js        # RATES=1,2,5,10,20 uploads/s, 60 s each
```

## Operational tasks

```bash
# Backup and restore drill: dump, restore into a scratch DB, verify, time it
docker compose run --rm api python -m scripts.backup_drill

# The job queue: how many waiting, in progress, and in the dead-letter queue
docker compose run --rm api python -m app.jobs status
# After fixing whatever made jobs fail: move dead letters back to the queue
docker compose run --rm api python -m app.jobs redrive

# Fail (and re-queue) extractions that never finished (the worker also does this every 5 minutes)
docker compose run --rm api python -m app.maintenance recover-stuck --retry

# Re-apply the least-privilege app user (safe to repeat)
docker compose run --rm api python -m app.db_roles
```

## Checks before code reaches the repo

```bash
pip install pre-commit && pre-commit install   # from the repository root
```

Every commit is then scanned for secrets (gitleaks) and linted (ruff). CI (`.github/workflows/ci.yml`) runs the same checks plus tests, migrations on real Postgres, a dependency audit and a production image build.

## Tests

```bash
docker compose run --rm --no-deps api pytest -q
```

Tests use SQLite, moto (fake S3) and the fake LLM provider, so they need no database, cloud account or key.

## Dependencies

`requirements.in` and `requirements-dev.in` list what we depend on; `requirements.txt` and `requirements-dev.txt` are the exact, locked versions every build installs. To change a dependency, edit the `.in` file and regenerate:

```bash
uv pip compile requirements.in --python-version 3.12 -o requirements.txt
uv pip compile requirements-dev.in --python-version 3.12 -o requirements-dev.txt
```

## Layout

```
app/
  main.py              routes, health checks, staging password gate
  models.py            data model (tenant_id everywhere, money in minor units)
  jobs.py              the job queue: enqueue, run a job, SQS or inline
  worker.py            the worker process: receive, heartbeat, retry, dead letters
  extraction.py        the extraction job: claim, call model, validate, check, transition
  extraction_schema.py the contract with the model (schema + prompt, versioned)
  checks.py            deterministic checks: arithmetic, GSTIN, PO match, duplicates
  workflow.py          invoice state machine
  maintenance.py       sweep for extractions that never finished
  db_roles.py          creates the least-privilege app database user
  llm/                 provider wrapper: gemini, fake, pricing table
  auth.py              sign-in: OpenID Connect (Cognito / Keycloak), sessions; the dev login
  db.py                database sessions, and the tenant context row-level security reads
  storage.py           local disk or S3, same interface
migrations/            Alembic; advisory-locked; audit log protected by a DB trigger
scripts/
  generate_invoices.py synthetic GST invoices with ground truth
  run_evals.py         accuracy / cost / latency report, CI gate
  backup_drill.py      backup + restore + verification + timing
  load_volume.py       a million synthetic invoices, for performance work (Chapter 5)
  explain_queries.py   EXPLAIN + pg_stat_statements for the app's queries
  upload_many.py       a batch of fresh uploads, to make work for the workers (Chapter 6)
  rls_check.py         proves the database keeps tenants apart (Chapter 7; CI runs it)
  drill.ps1            runs app.drill as a one-off ECS task (Chapter 5)
deploy/keycloak/       the local identity provider's realm: users, the app's client
  db_roles.sql         the app user's permissions
tests/
Dockerfile             `runtime` image (ships) and `dev` image (compose)
```

## What it deliberately doesn't do yet

Single sign-on with customers' own identity providers, email ingestion, ERP integration, payments, agents taking actions. Each has a chapter.
