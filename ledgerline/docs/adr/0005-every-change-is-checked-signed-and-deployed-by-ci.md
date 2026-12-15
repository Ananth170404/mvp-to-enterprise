# ADR 0005: Every change is checked, signed and deployed by CI

| | |
|---|---|
| Status | Accepted |
| Chapter | 2, 8 |

## Context

Manual deploys drift and skip checks; an unsigned image could be swapped.

## Decision

GitHub Actions runs lint, tests, migrations on real Postgres, secret and dependency scans, then builds, signs (cosign) and deploys by digest. Deploys refuse unsigned images.

## Consequences

What runs is exactly what was tested. Since Chapter 14, changes reach main only by pull request with the checks required. Cost: about 10 minutes per change, and a failing check blocks everything behind it (Chapter 14's secret-scan incident).
