# From MVP to Enterprise

A practical, developer-focused guide to taking software from a working MVP to a production system that enterprises can trust — and knowing **when** to invest in each step, not just how.

The guide is product-agnostic. It applies to B2B SaaS, AI/LLM products, agentic systems, internal tools and consumer apps. Throughout, **Ledgerline** — an AI accounts-payable agent — is used as a worked example and reference implementation. Ledgerline sections are clearly marked and can be skipped.

## Who this is for

Developers who can build an MVP and want to understand what comes next: reliability, deployment, data, security, AI in production, cost, pricing and enterprise readiness.

## How each chapter is structured

1. **Why it matters** — what breaks if you ignore it
2. **By stage** — MVP → early production → growth → enterprise
3. **By product type** — B2B SaaS, AI/agentic, internal tool, consumer
4. **Challenges and watch-outs** — failure modes and signals you've outgrown your setup
5. **How to build it** — recommended approach, alternatives, trade-offs
6. **Cost** — rough numbers per stage
7. **Demo** — a small, runnable piece of Ledgerline
8. **Checklist** — "you're ready when…"

## Contents

| # | Chapter | Status |
|---|---|---|
| 0 | [Foundations](guide/00-foundations.md) | Draft |
| 1 | [The honest MVP](guide/01-honest-mvp.md) | Draft |
| 2 | [Production readiness](guide/02-production-readiness.md) — and part 2: [Staging on AWS with Terraform](guide/02b-staging-on-aws.md) | Draft |
| 3 | [Observability](guide/03-observability.md) — and part 2: [Observability on AWS](guide/03b-observability-on-aws.md) | Draft |
| 4 | [Deployment models and infrastructure](guide/04-deployment-models.md) — and part 2: [Deployment models in practice](guide/04b-deployment-demos.md) | Draft |
| 5 | [The data layer](guide/05-data-layer.md) — and part 2: [The data layer in practice](guide/05b-data-layer-demos.md) | Draft |
| 6 | [Architecture evolution](guide/06-architecture-evolution.md) — and part 2: [Architecture evolution in practice](guide/06b-architecture-demos.md) | Draft |
| 7 | [Auth, identity and multi-tenancy](guide/07-auth-identity-multitenancy.md) — and part 2: [Auth and tenancy in practice](guide/07b-auth-demos.md) | Draft |
| 8 | [Security](guide/08-security.md) — and part 2: [Security in practice](guide/08b-security-demos.md) | Draft |
| 9 | [LLMs in production](guide/09-llms-in-production.md) — and part 2: [LLMs in practice](guide/09b-llm-demos.md) | Draft |
| 10 | [Agentic workflows in production](guide/10-agentic-workflows.md) — and part 2: [Agents in practice](guide/10b-agent-demos.md) | Draft |
| 11 | [Reliability and scale](guide/11-reliability-and-scale.md) — and part 2: [Reliability in practice](guide/11b-reliability-demos.md) | Draft |
| 12 | [Cost and pricing](guide/12-cost-and-pricing.md) — and part 2: [Cost in practice](guide/12b-cost-demos.md) | Draft |
| 13 | [Enterprise readiness](guide/13-enterprise-readiness.md) — and part 2: [Enterprise features in practice](guide/13b-enterprise-demos.md) | Draft |
| 14 | [Team and process](guide/14-team-and-process.md) — and part 2: [Team and process in practice](guide/14b-team-demos.md) | Draft |
| 15 | [Playbooks by product type](guide/15-playbooks-by-product-type.md) — and part 2: [Playbooks in practice](guide/15b-playbook-demos.md) | Draft |

## Repository layout

```
guide/        The guide, one Markdown file per chapter
ledgerline/   Reference implementation (see ledgerline/README.md)
```

## Running the demos

Demos run locally with Docker; see [ledgerline/README.md](ledgerline/README.md). Cloud demos (from Chapter 4) use AWS and are designed to fit within new-account free-tier credits.
