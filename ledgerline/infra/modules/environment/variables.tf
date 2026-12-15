# ---------------------------------------------------------------- identity

variable "environment" {
  description = "staging, production, ... Used in every name."
  type        = string
}

variable "region" {
  type = string
}

# ---------------------------------------------------------------- network

variable "vpc_id" {
  type = string
}

variable "alb_subnet_ids" {
  description = "Public subnets for the load balancer (at least two AZs)."
  type        = list(string)
}

variable "app_subnet_ids" {
  description = "Where the app tasks run: public subnets with assign_public_ip, or private subnets with NAT."
  type        = list(string)
}

variable "db_subnet_ids" {
  description = "Subnets for the database (at least two AZs, even for single-AZ)."
  type        = list(string)
}

variable "assign_public_ip" {
  description = "true when app_subnet_ids are public subnets without NAT (staging)."
  type        = bool
}

# ---------------------------------------------------------------- app

variable "ecr_repository_url" {
  type = string
}

variable "llm_provider" {
  description = "fake (no API calls) or gemini (set the gemini_api_key parameter first)."
  type        = string
  default     = "fake"
}

variable "cloudwatch_agent_image" {
  description = "CloudWatch agent image (needs 1.300070.0+ for OTLP). Pin a version or digest once you've seen it work."
  type        = string
  default     = "public.ecr.aws/cloudwatch-agent/cloudwatch-agent:latest"
}

variable "dev_login" {
  description = "The demo 'pick a user' login, next to real sign-in (Cognito). The app refuses it when APP_ENV=production."
  type        = bool
  default     = false
}

variable "seed_demo_data" {
  description = "Load demo tenants and users on every migration. Never in production (the app refuses)."
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- database

variable "free_plan" {
  description = "true while the AWS account is on the Free plan; set false after upgrading."
  type        = bool
  default     = true
}

variable "multi_az" {
  description = "A synchronous standby in a second AZ, with automatic failover. Roughly doubles the database cost."
  type        = bool
  default     = false
}

variable "deletion_protection" {
  description = "Refuse to delete the database. true for production with real data."
  type        = bool
  default     = false
}

# ---------------------------------------------------------------- secrets and observability

variable "secret_versions" {
  description = "Increase a number to send a new value for that secret (rotation). Write-only values are only re-sent when their version changes."
  type        = map(number)
  default = {
    app_db_password = 1
    site_password   = 1
    gemini_api_key  = 1
  }
}

variable "alert_email" {
  description = "Where alarm notifications go. Put it in terraform.tfvars (git-ignored), not in code."
  type        = string
}

variable "alarms_enabled" {
  description = "false silences notifications (e.g. while staging is paused). Alarms still change state."
  type        = bool
  default     = true
}

variable "llm_cost_alarm_usd_per_hour" {
  description = "Alert when estimated LLM spend in one hour exceeds this."
  type        = number
  default     = 1
}

# ---------------------------------------------------------------- background jobs (Chapter 6)

variable "worker_min_count" {
  description = "Fewest worker tasks. 0 scales to zero when the queue is empty (cheap; the first job waits a few minutes for a worker to start). Production: 1 or more."
  type        = number
  default     = 0
}

variable "worker_max_count" {
  description = "Most worker tasks. Also caps how many extractions (LLM calls, database connections) run at once."
  type        = number
  default     = 3
}

variable "worker_job_wait_slo_seconds" {
  description = "The job-wait SLO (app/slo.py): extraction should start within this many seconds. With worker_seconds_per_job, it sets the autoscaling target."
  type        = number
  default     = 60
}

variable "worker_seconds_per_job" {
  description = "Roughly how long one extraction takes on a worker (measure it: ExtractionDuration in CloudWatch, plus the job's own overhead; staging measured ~28 s with a 15 s fake model). Target backlog per worker = job_wait_slo / this."
  type        = number
  default     = 15
}

variable "fake_llm_delay_seconds" {
  description = "With llm_provider = fake, wait this long per call, to behave like a real model. 0 = instant."
  type        = number
  default     = 0
}

variable "runbook_base_url" {
  description = "Where the on-call runbooks are (ledgerline/docs/runbooks); every alarm's description links its section. A URL people can open from the alert email."
  type        = string
  default     = "ledgerline/docs/runbooks"
}
