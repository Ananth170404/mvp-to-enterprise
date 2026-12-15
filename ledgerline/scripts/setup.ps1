<#
From a fresh clone to a running Ledgerline, in one command (guide Chapter 14).

    .\scripts\setup.ps1
    .\scripts\setup.ps1 -Project ledgerline-fresh     # a separate copy (its own containers and data)

Checks Docker, creates .env from .env.example if there isn't one (the fake
model, development sign-in: nothing to sign up for), builds and starts the
stack, waits until the app and sign-in are ready, checks a page, and says how
long each step took. Safe to run again.
#>
param([string]$Project = "")
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
# -Project applies to this script only: set in the session, it would point every
# later `docker compose` in this window at the copy (guide 14B.5).
$previousProject = $Env:COMPOSE_PROJECT_NAME
if ($Project) { $Env:COMPOSE_PROJECT_NAME = $Project }
try {
$total = [Diagnostics.Stopwatch]::StartNew()
$timings = [ordered]@{}

function Step($name, [scriptblock]$block) {
    Write-Host "== $name"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & $block
    $timings[$name] = [math]::Round($sw.Elapsed.TotalSeconds)
}

function WaitFor($url, $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 5
            if ($r.StatusCode -eq 200) { return }
        } catch { }
        Start-Sleep -Seconds 3
    }
    $service = if ($url -match ":8180/") { "keycloak" } else { "api" }
    Write-Host "Last lines of the $service log:" -ForegroundColor Yellow
    docker compose ps -a $service
    docker compose logs --tail 40 $service
    throw "$url did not answer within $seconds s (log above)."
}

Step "Docker is running" {
    docker info --format "{{.ServerVersion}}" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Docker isn't running. Start Docker Desktop, then run this again." }
}

Step "Settings (.env)" {
    if (Test-Path .env) { Write-Host ".env exists; keeping it" }
    else { Copy-Item .env.example .env; Write-Host "created .env from .env.example (fake model, development sign-in)" }
}

Step "Build and start" {
    docker compose up -d --build
    if ($LASTEXITCODE -ne 0) { throw "docker compose up failed; see the output above." }
}

Step "App ready" { WaitFor "http://localhost:8007/readyz" 300 }
Step "Sign-in ready (Keycloak's first start takes ~2 minutes)" {
    WaitFor "http://localhost:8180/realms/ledgerline/.well-known/openid-configuration" 420
}

Step "Smoke check" {
    $page = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:8007/login"
    if ($page.Content -notmatch "Work email") { throw "The sign-in page doesn't look right." }
}

Step "Sample invoices" {
    if (Test-Path data\generated) { Write-Host "data\generated exists; keeping it" }
    else {
        docker compose run --rm --no-deps api python -m scripts.generate_invoices --count 10
        if ($LASTEXITCODE -ne 0) { throw "Generating sample invoices failed." }
    }
}

Write-Host ""
Write-Host "Ledgerline is running." -ForegroundColor Green
foreach ($k in $timings.Keys) { "{0,-55} {1,5} s" -f $k, $timings[$k] }
"{0,-55} {1,5} s" -f "Total", [math]::Round($total.Elapsed.TotalSeconds)
Write-Host ""
Write-Host "  App:      http://localhost:8007/login  (Development sign-in: pick any user, e.g. Priya, Acme's clerk)"
Write-Host "  Invoices: data\generated\ (synthetic; upload one)"
Write-Host "  Grafana:  http://localhost:3000"
Write-Host "  Next:     .\scripts\check.ps1 before you push; CONTRIBUTING.md for how we work"
} finally { $Env:COMPOSE_PROJECT_NAME = $previousProject }
