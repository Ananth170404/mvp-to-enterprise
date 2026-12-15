output "url" {
  description = "Open this. The browser first asks for the shared site password (any username), then the app's sign-in (Cognito)."
  value       = "https://${aws_cloudfront_distribution.app.domain_name}"
}

output "ecs_cluster" {
  value = aws_ecs_cluster.main.name
}

output "db_endpoint" {
  description = "Hostname of the database (reachable only from inside the VPC)."
  value       = aws_db_instance.main.address
}

output "db_master_secret_arn" {
  description = "Secrets Manager secret holding the master (schema owner) credentials."
  value       = aws_db_instance.main.master_user_secret[0].secret_arn
}

output "app_security_group_id" {
  value = aws_security_group.app.id
}

output "documents_bucket" {
  value = module.documents.name
}

output "secret_parameters" {
  description = "Parameter Store names. Values are never shown by Terraform."
  value = {
    app_db_password   = aws_ssm_parameter.app_db_password.name
    site_password     = aws_ssm_parameter.site_password.name
    gemini_api_key    = aws_ssm_parameter.gemini_api_key.name
    encryption_key    = aws_ssm_parameter.encryption_key.name
    audit_signing_key = aws_ssm_parameter.audit_signing_key.name
    sentry_dsn        = aws_ssm_parameter.sentry_dsn.name
  }
}

output "dashboard_url" {
  value = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${aws_cloudwatch_dashboard.main.dashboard_name}"
}

output "alerts_topic_arn" {
  value = aws_sns_topic.alerts.arn
}

output "canary_name" {
  value = aws_synthetics_canary.uptime.name
}

output "job_queue_url" {
  value = aws_sqs_queue.jobs.url
}

output "job_dead_letter_queue_url" {
  value = aws_sqs_queue.jobs_dlq.url
}

output "worker_service" {
  value = aws_ecs_service.worker.name
}

output "cognito_user_pool_id" {
  description = "Create users here (guide 7B): aws cognito-idp admin-create-user --user-pool-id <this> ..."
  value       = aws_cognito_user_pool.main.id
}

output "sign_in_domain" {
  value = "https://${aws_cognito_user_pool_domain.main.domain}.auth.${var.region}.amazoncognito.com"
}

output "offboard_role_arn" {
  description = "The role tenant export and deletion run with: scripts/offboard.ps1 (Chapter 13)."
  value       = aws_iam_role.offboard.arn
}
