# ADR 0008: Agents propose, people approve

| | |
|---|---|
| Status | Accepted |
| Chapter | 10 |

## Context

An agent that can change invoices or contact vendors can do damage at machine speed.

## Decision

The exception agent investigates with read tools and returns proposals; a person approves before anything changes. Runs are durable, budgeted and evaluated on outcome and path.

## Consequences

Safe by construction; every action is attributable to a person. Cost: slower than full automation; the approval step is the bottleneck by design.
