# ADR 0009: Reliability targets as SLOs with burn-rate alerts

| | |
|---|---|
| Status | Accepted |
| Chapter | 11 |

## Context

Alerting on every error wakes people for nothing; alerting on averages misses real outages.

## Decision

Four SLOs (upload availability and latency, job wait, extraction success); multi-window burn-rate alerts page only when the error budget burns fast.

## Consequences

Alerts mean something. Costs: SLOs measured at job pickup can't see a stopped worker; queue-age alarms cover that gap.
