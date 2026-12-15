<#
Export or delete a tenant in AWS (guide Chapter 13). Runs
`python -m app.tenant_data <arguments>` as a one-off ECS task, inside the VPC:

  * from the MIGRATE task definition: the deployed image, and the database
    owner's credentials (the app's user can't delete audit or usage events)
  * with the OFFBOARD role (infra/modules/environment/offboard.tf) in place of
    the migrate task's role: it can delete files, including old versions

then waits, prints the output, and says how to download what it stored.

    .\scripts\offboard.ps1 export "Globex Retail LLP"
    .\scripts\offboard.ps1 request-deletion "Globex Retail LLP"
    .\scripts\offboard.ps1 purge <tenant id>

Needs: AWS CLI v2, `aws login --profile ledgerline` ($Env:AWS_PROFILE = "ledgerline"),
staging running (the database started), and a deployed image with Chapter 13.
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Command,
    [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Rest,
    [string]$Cluster = "ledgerline-staging"
)
$ErrorActionPreference = "Stop"

$tmp = Join-Path $env:TEMP "ledgerline-offboard"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

# The newest migrate revision that a deploy made. (Terraform's own revisions
# use a placeholder image ending in :template until the next deploy.)
$arns = aws ecs list-task-definitions --family-prefix "$Cluster-migrate" --sort DESC --max-items 20 `
    --query "taskDefinitionArns" --output json | ConvertFrom-Json
$taskDef = $null
foreach ($arn in $arns) {
    $image = aws ecs describe-task-definition --task-definition $arn `
        --query "taskDefinition.containerDefinitions[0].image" --output text
    if ($image -notlike "*:template") { $taskDef = $arn; break }
}
if (-not $taskDef) { throw "No deployed migrate task definition found. Deploy staging first." }
Write-Host "task definition: $($taskDef.Split('/')[-1])"

$role = aws iam get-role --role-name "$Cluster-offboard" --query "Role.Arn" --output text
if ($LASTEXITCODE -ne 0) { throw "No $Cluster-offboard role: terraform apply first." }

# The worker service's subnets and security group: it can reach the database.
$network = aws ecs describe-services --cluster $Cluster --services "$Cluster-worker" `
    --query "services[0].networkConfiguration" --output json
$commandLine = @("python", "-m", "app.tenant_data", $Command) + $Rest
$overrides = @{
    taskRoleArn        = $role
    containerOverrides = @(@{ name = "migrate"; command = $commandLine })
} | ConvertTo-Json -Depth 5
# Files, not inline JSON: PowerShell 5 mangles quotes in native-command arguments.
[IO.File]::WriteAllText("$tmp\network.json", ($network -join "`n"))
[IO.File]::WriteAllText("$tmp\overrides.json", $overrides)

$task = aws ecs run-task --cluster $Cluster --task-definition $taskDef --launch-type FARGATE `
    --network-configuration "file://$tmp/network.json" --overrides "file://$tmp/overrides.json" `
    --started-by "offboard" --query "tasks[0].taskArn" --output text
if ($LASTEXITCODE -ne 0 -or -not $task -or $task -eq "None") { throw "The task could not be started." }
$taskId = $task.Split("/")[-1]
Write-Host "task $taskId started ($($commandLine -join ' ')); waiting for it to finish..."

aws ecs wait tasks-stopped --cluster $Cluster --tasks $task
$result = aws ecs describe-tasks --cluster $Cluster --tasks $task `
    --query "tasks[0].[containers[0].exitCode, stoppedReason]" --output text
Write-Host "exit code, reason: $result"

$log = aws logs get-log-events --log-group-name "/ecs/$Cluster" --log-stream-name "migrate/migrate/$taskId" `
    --start-from-head --query "events[].message" --output json
$lines = ($log -join "`n") | ConvertFrom-Json
$stored = @()
foreach ($line in $lines) {
    if ($line -match "opentelemetry") { continue }
    Write-Host $line
    if ($line -match "stored as (offboarding/\S+)") { $stored += $Matches[1].TrimEnd(".", ";") }
}

if ($stored) {
    $bucket = "$Cluster-documents-$(aws sts get-caller-identity --query Account --output text)"
    Write-Host ""
    Write-Host "Download (exports expire from the bucket after 30 days):"
    foreach ($key in $stored) { Write-Host "  aws s3 cp s3://$bucket/$key data\$(Split-Path $key -Leaf)" }
}
