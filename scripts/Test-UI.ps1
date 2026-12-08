<#
.SYNOPSIS
  Browser smoke test of the defence demo path (login + 11 pages).
.DESCRIPTION
  Drives an installed Chrome/Edge headlessly (no npm install needed) and fails
  if any demo page errors, is redirected to login, or misses its content.
  Screenshots and report.json go to .\e2e-results.
.EXAMPLE
  .\scripts\Test-UI.ps1
  .\scripts\Test-UI.ps1 -Url http://localhost:3000 -User admin -Pass admin123
#>
param(
    [string]$Url = 'http://localhost:3000',
    [string]$User = 'admin',
    [string]$Pass = 'admin123'
)
$root = Split-Path -Parent $PSScriptRoot
$env:UI_URL = $Url
$env:E2E_USER = $User
$env:E2E_PASS = $Pass
$env:E2E_OUT = Join-Path $root 'e2e-results'
Write-Host "== IBCP-SCADA UI smoke test against $Url ==" -ForegroundColor Cyan
node (Join-Path $PSScriptRoot 'e2e\demo-smoke.mjs')
$code = $LASTEXITCODE
if ($code -eq 0) { Write-Host 'ALL UI STEPS PASSED' -ForegroundColor Green }
else { Write-Host "UI SMOKE TEST FAILED (exit $code) - see e2e-results" -ForegroundColor Red }
exit $code
