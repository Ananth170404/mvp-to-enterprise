# ADR 0011: Offboarding as a privileged, certified operation

| | |
|---|---|
| Status | Accepted |
| Chapter | 13 |

## Context

Customers leaving expect their data back, then deleted, provably.

## Decision

Export runs as the app inside the tenant (RLS). Deletion runs as an operator role (schema owner, version-deleting S3 role) after a grace period, deletes by storage prefix, and writes a signed certificate.

## Consequences

Deletion can't happen by accident from the app. It found files the database didn't know about. Costs: a second, more powerful role to guard; backups hold deleted data until they expire.
