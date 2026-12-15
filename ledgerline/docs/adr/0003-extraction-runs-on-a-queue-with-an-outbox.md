# ADR 0003: Extraction runs on a queue, with an outbox

| | |
|---|---|
| Status | Accepted |
| Chapter | 6, 11 |

## Context

Extraction takes seconds to minutes and calls an unreliable provider. Doing it in the upload request made uploads slow and failures user-facing.

## Decision

Uploads enqueue a job (SQS; ElasticMQ locally) and return. Workers extract. `queued_at` records whether the send succeeded; a sweep re-sends what never left (Chapter 11).

## Consequences

Uploads stay fast when the provider is slow; work survives crashes; workers scale on backlog per worker. Costs: eventual results (the UI polls), at-least-once delivery (jobs must be idempotent), and a dead-letter queue to watch.
