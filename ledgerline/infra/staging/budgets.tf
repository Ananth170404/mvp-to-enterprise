# Knowing what AWS will charge before the bill does (Chapter 12).
#
# Account-wide, like shared.tf: a budget and an anomaly monitor watch the
# whole account, and this account only runs Ledgerline. (Splitting the bill by
# the `environment` tag needs the tag switched on for billing, which only an
# organisation's management account can do: guide 12, part 2.)
#
# Both are free: budgets without automatic actions cost nothing, nor does
# Cost Anomaly Detection.

variable "monthly_budget_usd" {
  description = "Monthly AWS usage (before credits) to warn at. Staging used $31.65 in November 2026."
  type        = number
  default     = 40
}

# Email at 80% and 100% of the month's budget as it's spent, and as soon as
# the month's forecast goes over: the forecast is the early warning, days
# before the actual crosses.
resource "aws_budgets_budget" "monthly" {
  name         = "ledgerline-monthly-usage"
  budget_type  = "COST"
  limit_amount = format("%.2f", var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Usage before credits. With credits included (the default), an account
  # living on credits shows $0 all month and the budget never fires, right up
  # to the day the credits run out or expire.
  cost_types {
    include_credit = false
    include_refund = false
  }

  notification {
    notification_type          = "ACTUAL"
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    notification_type          = "ACTUAL"
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    notification_type          = "FORECASTED"
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    subscriber_email_addresses = [var.alert_email]
  }
}

# A budget catches "more than planned this month". An anomaly monitor
# catches "this service suddenly costs more per day than it usually does",
# which a budget only notices once the month's total gets there (a NAT
# gateway left running, a log group flooding, a runaway task).
resource "aws_ce_anomaly_monitor" "services" {
  name              = "ledgerline-services"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"
}

resource "aws_ce_anomaly_subscription" "email" {
  name             = "ledgerline-cost-anomalies"
  frequency        = "DAILY" # email subscribers get daily or weekly summaries
  monitor_arn_list = [aws_ce_anomaly_monitor.services.arn]

  subscriber {
    type    = "EMAIL"
    address = var.alert_email
  }

  # Only anomalies worth reading: at least $5 of unexpected spend.
  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = ["5"]
    }
  }
}
