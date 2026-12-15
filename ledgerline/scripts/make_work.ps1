<#
Make work for staging's workers (guide Chapter 11, part 2). Runs
`python -m scripts.make_work --count N` as a one-off ECS task, inside the VPC,
with the WORKER's task definition (its role can read the database and send
jobs), waits for it, and prints its output.

    .\scripts\make_work.ps1 -Count 30

Needs: AWS CLI v2, credentials (e.g. $Env:AWS_PROFILE = "ledgerline"), and an
image that contains scripts/make_work.py deployed to staging.
#>
param(
    [int]$Count = 30,
    [string]$Cluster = "ledgerline-staging"
)
$ErrorActionPreference = "Stop"

$tmp = Join-Path $env:TEMP "ledgerline-make-work"
New-Item -ItemType Directory -Force -Path $tmp | Out-Null

# The worker service's subnets and security group (one source of truth).
$network = aws ecs describe-services --cluster $Cluster --services "$Cluster-worker" `
    --query "services[0].networkConfiguration" --output json
if ($LASTEXITCODE -ne 0) { throw "Could not read the worker service's network configuration." }

$overrides = @{ containerOverrides = @(@{ name = "worker"; command = @("python", "-m", "scripts.make_work", "--count", "$Count") }) } |
    ConvertTo-Json -Depth 5
# Files, not inline JSON: PowerShell 5 mangles quotes in native-command arguments.
[IO.File]::WriteAllText("$tmp\network.json", ($network -join "`n"))
[IO.File]::WriteAllText("$tmp\overrides.json", $overrides)

$task = aws ecs run-task --cluster $Cluster --task-definition "$Cluster-worker" --launch-type FARGATE `
    --network-configuration "file://$tmp/network.json" --overrides "file://$tmp/overrides.json" `
    --started-by "make-work" --query "tasks[0].taskArn" --output text
if ($LASTEXITCODE -ne 0 -or -not $task -or $task -eq "None") { throw "The task could not be started." }
$taskId = $task.Split("/")[-1]
Write-Host "task $taskId started; waiting for it to finish (about a minute)..."

aws ecs wait tasks-stopped --cluster $Cluster --tasks $task
$result = aws ecs describe-tasks --cluster $Cluster --tasks $task `
    --query "tasks[0].[containers[?name=='worker'].exitCode | [0], stoppedReason]" --output text
Write-Host "exit code, reason: $result"

$log = aws logs get-log-events --log-group-name "/ecs/$Cluster" --log-stream-name "worker/worker/$taskId" `
    --start-from-head --query "events[].message" --output json
$lines = ($log -join "`n") | ConvertFrom-Json
foreach ($line in $lines) { if ($line -notmatch "opentelemetry") { Write-Host $line } }
