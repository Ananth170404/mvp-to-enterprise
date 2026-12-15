# ADR 0007: Cheap model first, escalate on low quality, evals as the gate

| | |
|---|---|
| Status | Accepted |
| Chapter | 9 |

## Context

Model cost and quality vary 10x between models; prompts and models change.

## Decision

A router tries the cheap model, validates the result, escalates to a stronger model when checks fail, falls back on errors. An eval suite gates prompt and model changes in CI.

## Consequences

A third cheaper than the strong model for everything (Chapter 12). Costs: two code paths to test; a fallback on the same provider doesn't survive that provider's overload (Chapter 12).
