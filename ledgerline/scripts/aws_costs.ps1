<#
.SYNOPSIS
  This account's AWS usage by service (or usage type), before credits (guide Chapter 12).

.DESCRIPTION
  One Cost Explorer call: $0.01 each time it runs. Usage before credits is
  what the account would cost without them, which is the number to plan and
  price with: credits end (ours on 2027-04-28).

    .\scripts\aws_costs.ps1                              # this month so far, by service
    .\scripts\aws_costs.ps1 -From 2026-11-01 -To 2026-12-01
    .\scripts\aws_costs.ps1 -GroupBy USAGE_TYPE -Top 15  # what inside each service

  Needs `aws login --profile ledgerline` first.
#>
param(
    [string]$From = (Get-Date -Day 1).ToString("yyyy-MM-dd"),
    [string]$To = (Get-Date).ToString("yyyy-MM-dd"),
    [ValidateSet("SERVICE", "USAGE_TYPE", "REGION")][string]$GroupBy = "SERVICE",
    [int]$Top = 12,
    [string]$Profile = "ledgerline"
)
$ErrorActionPreference = "Stop"
if ($From -eq $To) { Write-Host "Nothing to report yet: -From and -To are the same day."; exit 0 }

# PowerShell 5 strips the quotes from JSON passed to a program, so the filter goes in a file.
$filter = Join-Path $env:TEMP "ledgerline-usage-only.json"
Set-Content -Encoding ascii $filter '{"Not":{"Dimensions":{"Key":"RECORD_TYPE","Values":["Credit","Refund"]}}}'

$json = aws ce get-cost-and-usage --profile $Profile --region us-east-1 `
    --time-period "Start=$From,End=$To" --granularity MONTHLY --metrics UnblendedCost `
    --filter "file://$filter" --group-by "Type=DIMENSION,Key=$GroupBy" --output json
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$result = $json | Out-String | ConvertFrom-Json

# Add the months together, per service (or usage type).
$totals = @{}
foreach ($period in $result.ResultsByTime) {
    foreach ($group in $period.Groups) {
        $key = $group.Keys[0]
        $amount = [double]$group.Metrics.UnblendedCost.Amount
        if ($totals.ContainsKey($key)) { $totals[$key] += $amount } else { $totals[$key] = $amount }
    }
}
$sum = ($totals.Values | Measure-Object -Sum).Sum
$days = ([datetime]$To - [datetime]$From).TotalDays

Write-Host "AWS usage before credits, $From to $To ($days days), by $($GroupBy.ToLower()):"
$totals.GetEnumerator() | Sort-Object Value -Descending | Select-Object -First $Top | ForEach-Object {
    $share = if ($sum -gt 0) { $_.Value / $sum } else { 0 }
    "{0,-48} {1,9:N2} {2,5:P0}" -f $_.Key, $_.Value, $share
}
"{0,-48} {1,9:N2}" -f "Total (USD)", $sum
if ($days -gt 0) { "{0,-48} {1,9:N2}" -f "Per 30 days at this rate", ($sum / $days * 30) }
