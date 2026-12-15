# ADR 0010: Billing from an insert-only usage ledger

| | |
|---|---|
| Status | Accepted |
| Chapter | 12 |

## Context

Bills must be explainable and recomputable; counters drift.

## Decision

Each billable event is a row in `usage_events`, written in the same transaction as the work, idempotent per invoice, insert-only for the app. Plans live in one file.

## Consequences

Any bill can be recomputed and explained line by line. Quotas need a per-tenant lock (a race let a 25-invoice trial take 28 without it).
