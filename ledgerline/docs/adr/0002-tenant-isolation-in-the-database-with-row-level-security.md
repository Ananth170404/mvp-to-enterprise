# ADR 0002: Tenant isolation in the database, with row-level security

| | |
|---|---|
| Status | Accepted |
| Chapter | 7 |

## Context

Every table holds several customers' data. A missed `WHERE tenant_id = ...` in one query is a data breach.

## Decision

Postgres row-level security on every tenant table, keyed by a per-transaction setting (`app.tenant_id`); the app connects as a role that can't bypass it. `scripts/rls_check.py` proves it in CI.

## Consequences

A forgotten filter returns nothing instead of another tenant's rows. Pre-sign-in lookups (users, tenants, SSO connections) live in tables outside RLS, kept small. Cost: every system job iterates tenants explicitly.
