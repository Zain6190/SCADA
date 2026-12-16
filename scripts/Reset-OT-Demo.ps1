#Requires -Version 5.1
<#
.SYNOPSIS
    Reset the Soft OT demo to TRACK mode without touching official observations.
.DESCRIPTION
    Logs in, anchors the software twin to the latest IRSA/FFD rows, clears scenario
    faults/setpoints, optionally runs one tick, and verifies no asset is left in
    SCENARIO mode. Safe to run before a defence demo.

    The reset calls only Soft OT endpoints:
      POST /water/ot/anchor
      POST /water/ot/hmi/fault  { asset_id, kind: "clear" }
      POST /water/ot/tick
    No hardware is addressed and no official observation rows are written.
.EXAMPLE
    .\scripts\Reset-OT-Demo.ps1
    .\scripts\Reset-OT-Demo.ps1 -VerifyOnly
    .\scripts\Reset-OT-Demo.ps1 -AssetId 4
#>
param(
    [string]$Base = 'http://localhost:8100',
    [string]$User = 'admin',
    [string]$Password = 'admin123',
    [int[]]$AssetId = @(),
    [switch]$VerifyOnly,
    [switch]$SkipTick
)
$ErrorActionPreference = 'Stop'

function Get-ProcessView {
    return Invoke-RestMethod -Uri ($Base + '/water/ot/process-view') -Headers $auth -Method Get
}

function Show-Modes($view) {
    $rows = @($view.assets)
    foreach ($row in $rows) {
        $mode = $row.mode
        if ($mode -eq 'SCENARIO') {
            Write-Host ("  asset {0} {1,-28} {2}" -f $row.asset_id, $row.asset_name, $mode) -ForegroundColor Yellow
        }
    }
    $scenario = @($rows | Where-Object { $_.mode -eq 'SCENARIO' }).Count
    Write-Host ("  assets={0}  scenario={1}" -f $rows.Count, $scenario)
}

Write-Host "== IBCP-SCADA Soft OT demo reset against $Base ==" -ForegroundColor Cyan

$loginBody = @{ username = $User; password = $Password }
try {
    $login = Invoke-RestMethod -Uri ($Base + '/auth/login') -Method Post -ContentType 'application/json' -Body ($loginBody | ConvertTo-Json)
} catch {
    Write-Host 'LOGIN FAILED - is the API up?  .\scripts\Start-All.ps1' -ForegroundColor Red
    throw
}
$token = $login.access_token
$auth = @{ Authorization = 'Bearer ' + $token }
Write-Host "Logged in as $User" -ForegroundColor Green

$before = Get-ProcessView
Write-Host ''
Write-Host 'Before:' -ForegroundColor Cyan
Show-Modes $before

if ($VerifyOnly) {
    $remaining = @($before.assets | Where-Object { $_.mode -eq 'SCENARIO' })
    if ($remaining.Count -gt 0) {
        Write-Host "VERIFY ONLY: $($remaining.Count) asset(s) still in SCENARIO." -ForegroundColor Yellow
        exit 1
    }
    Write-Host 'VERIFY ONLY: all Soft OT assets are TRACK.' -ForegroundColor Green
    exit 0
}

Write-Host ''
Write-Host 'Anchoring software twin to latest IRSA/FFD rows...' -ForegroundColor Cyan
$anchor = Invoke-RestMethod -Uri ($Base + '/water/ot/anchor') -Method Post -Headers $auth
Write-Host ("  anchor applied={0}  writes_observations={1}" -f $anchor.anchor.applied, $anchor.writes_observations)
if ($anchor.anchor.banner) { Write-Host ("  {0}" -f $anchor.anchor.banner) -ForegroundColor DarkGray }

$targets = @()
if ($AssetId.Count -gt 0) {
    $targets = @($AssetId)
} else {
    $targets = @($before.assets | ForEach-Object { [int]$_.asset_id })
}
if ($targets.Count -eq 0) { throw 'No Soft OT assets found to clear.' }

Write-Host ''
Write-Host 'Clearing scenario faults/setpoints...' -ForegroundColor Cyan
foreach ($id in $targets) {
    $body = @{ asset_id = $id; kind = 'clear'; actor = 'reset-demo' }
    $result = Invoke-RestMethod -Uri ($Base + '/water/ot/hmi/fault') -Method Post -Headers $auth -ContentType 'application/json' -Body ($body | ConvertTo-Json)
    Write-Host ("  asset {0}: {1}  writes_observations={2}" -f $id, $result.action, $result.writes_observations)
}

if (-not $SkipTick) {
    Write-Host ''
    Write-Host 'Running one Soft OT tick...' -ForegroundColor Cyan
    $tick = Invoke-RestMethod -Uri ($Base + '/water/ot/tick') -Method Post -Headers $auth
    Write-Host ("  tick ok  cursor={0}" -f $(if ($tick.cursor) { $tick.cursor } else { '-' }))
}

$after = Get-ProcessView
Write-Host ''
Write-Host 'After:' -ForegroundColor Cyan
Show-Modes $after

$remaining = @($after.assets | Where-Object { $_.mode -eq 'SCENARIO' })
if ($remaining.Count -gt 0) {
    Write-Host "RESET INCOMPLETE: $($remaining.Count) asset(s) still in SCENARIO." -ForegroundColor Red
    exit 1
}

Write-Host ''
Write-Host 'Soft OT reset complete: all assets TRACK; no official observations written.' -ForegroundColor Green
