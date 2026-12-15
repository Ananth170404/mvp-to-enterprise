<#
The checks CI runs, on your machine, before you push (guide Chapter 14).

    .\scripts\check.ps1          lint, tests, secret scan
    .\scripts\check.ps1 -Quick   lint and the secret scan only (seconds)

Uses the dev image (docker compose) and gitleaks's own image, so nothing else
needs installing. Chapter 13's leaked-looking keys would have stopped here,
instead of breaking main for every push after them.
#>
param([switch]$Quick)
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$failed = @()
Push-Location (Join-Path $PSScriptRoot "..")   # docker-compose.yml lives in ledgerline/
try {
Write-Host "== build the dev image from this checkout (the tests are baked into it)"
docker compose build -q api
if ($LASTEXITCODE -ne 0) { Write-Host "FAILED: build" -ForegroundColor Red; exit 1 }

Write-Host "== lint (ruff)"
docker compose run --rm --no-deps api ruff check .
if ($LASTEXITCODE -ne 0) { $failed += "lint" }

if (-not $Quick) {
    Write-Host "== tests (pytest)"
    docker compose run --rm --no-deps api python -m pytest -q
    if ($LASTEXITCODE -ne 0) { $failed += "tests" }
}

Write-Host "== secrets (gitleaks, whole history, as CI does)"
docker run --rm -v "${repo}:/repo" ghcr.io/gitleaks/gitleaks:v8.30.1 git /repo --redact
if ($LASTEXITCODE -ne 0) { $failed += "secrets" }

} finally { Pop-Location }

if ($failed) { Write-Host "FAILED: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host "All checks passed." -ForegroundColor Green
