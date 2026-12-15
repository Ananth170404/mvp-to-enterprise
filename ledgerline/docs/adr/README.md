# Architecture decision records

One page per decision that shaped Ledgerline: the context, what was decided, and what it costs.
A new decision gets a new record ([template](template.md)); a changed decision gets a new record that
*supersedes* the old one, which stays: the reasoning at the time is the point.

| # | Decision | Chapter |
|---|---|---|
| 0001 | [One deployable app, one database](0001-one-deployable-app-one-database.md) | 1-2 |
| 0002 | [Tenant isolation in the database, with row-level security](0002-tenant-isolation-in-the-database-with-row-level-security.md) | 7 |
| 0003 | [Extraction runs on a queue, with an outbox](0003-extraction-runs-on-a-queue-with-an-outbox.md) | 6, 11 |
| 0004 | [Containers on ECS Fargate, infrastructure in Terraform](0004-containers-on-ecs-fargate-infrastructure-in-terraform.md) | 2-4, 6 |
| 0005 | [Every change is checked, signed and deployed by CI](0005-every-change-is-checked-signed-and-deployed-by-ci.md) | 2, 8 |
| 0006 | [Sign-in through an identity provider (OIDC)](0006-sign-in-through-an-identity-provider-oidc.md) | 7, 13 |
| 0007 | [Cheap model first, escalate on low quality, evals as the gate](0007-cheap-model-first-escalate-on-low-quality-evals-as-the-gate.md) | 9 |
| 0008 | [Agents propose, people approve](0008-agents-propose-people-approve.md) | 10 |
| 0009 | [Reliability targets as SLOs with burn-rate alerts](0009-reliability-targets-as-slos-with-burn-rate-alerts.md) | 11 |
| 0010 | [Billing from an insert-only usage ledger](0010-billing-from-an-insert-only-usage-ledger.md) | 12 |
| 0011 | [Offboarding as a privileged, certified operation](0011-offboarding-as-a-privileged-certified-operation.md) | 13 |
