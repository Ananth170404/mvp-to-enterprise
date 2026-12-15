# ADR 0004: Containers on ECS Fargate, infrastructure in Terraform

| | |
|---|---|
| Status | Accepted |
| Chapter | 2-4, 6 |

## Context

Needed repeatable environments without managing servers, on a small budget.

## Decision

Docker images run on ECS Fargate behind an ALB and CloudFront; RDS Postgres; everything in Terraform, one module for every environment (staging and production differ only in inputs).

## Consequences

Staging is production's shape. No servers to patch. Costs: an always-on load balancer is most of staging's bill (Chapter 12, 58%); Fargate is pricier per vCPU than EC2 at steady high load.
