# Cost runbooks

## budget

**Means:** AWS usage (before credits) passed 80% or 100% of the monthly budget, or the forecast
passed 100%. Chapter 12.

**First:** `.\scripts\aws_costs.ps1 -GroupBy USAGE_TYPE`: which line grew? Compare with last month.
A forecast alert early in the month after a busy few days often settles; an actual-spend alert
doesn't.

## cost-anomaly

**Means:** AWS Cost Anomaly Detection saw a service spend at least $5 more than its usual pattern.

**First:** the anomaly email names the service and the usage type. Look for something left
running: a NAT gateway, a forgotten load-balanced environment, a log group flooding, a task that
never stops. CloudTrail shows who created it.
