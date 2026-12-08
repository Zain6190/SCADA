<#
.SYNOPSIS
    Guards runtime UI and the defense-deck template against hand-maintained live metrics.
.DESCRIPTION
    Fails when known stale metric values or duplicated WAI threshold chains appear in:
      - packages/dashboard/src (runtime UI)
      - docs/fyp-defense-deck.template.html (deck source)
    The generated docs/fyp-defense-deck.html is allowed to contain values because
    scripts/Update-DefenseDeck.ps1 writes them from live APIs/artifacts.
.EXAMPLE
    .\scripts\Check-NoStaticMetrics.ps1
#>
param(
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = 'Stop'
$findings = New-Object System.Collections.Generic.List[string]

$runtimeRoot = Join-Path $RepoRoot 'packages/dashboard/src'
$runtimeFiles = @(Get-ChildItem -LiteralPath $runtimeRoot -Recurse -File -Include '*.ts', '*.tsx')
$runtimeForbidden = @(
    '0.5248', '0.4675', '7.5752', '6.6138',
    '98.9', '83.3', '46.7', '88.0', '67.7', '61.05'
)

foreach ($file in $runtimeFiles) {
    $lineNumber = 0
    foreach ($line in Get-Content -LiteralPath $file.FullName) {
        $lineNumber++
        foreach ($needle in $runtimeForbidden) {
            if ($line.Contains($needle)) {
                $findings.Add("$($file.FullName):$lineNumber contains stale metric '$needle'")
            }
        }
        if ($line -match 'wai\s*<\s*(25|40|55|70)\b') {
            $findings.Add("$($file.FullName):$lineNumber duplicates a WAI severity threshold")
        }
    }
}

$templatePath = Join-Path $RepoRoot 'docs/fyp-defense-deck.template.html'
$templateForbidden = @(
    '397', '422', '434', '294', '401', '220', '223',
    '61.05', '21/21', '98.9', '83.3', '46.7', '88.0', '67.7',
    '0.5248', 'c5bc4b9', '2026-10-01', '105 rows written',
    '5 roles', '15</b>', '28</b>', '49</b>', '82</b>', '88</b>'
)
$templateLine = 0
foreach ($line in Get-Content -LiteralPath $templatePath) {
    $templateLine++
    foreach ($needle in $templateForbidden) {
        $pattern = '(?<![0-9A-Za-z])' + [regex]::Escape($needle) + '(?![0-9A-Za-z])'
        if ($line -match $pattern) {
            $findings.Add("$($templatePath):$templateLine contains static deck metric '$needle'")
        }
    }
}
$liveCount = (Select-String -LiteralPath $templatePath -Pattern 'data-live="' -AllMatches).Matches.Count
if ($liveCount -lt 30) {
    $findings.Add("$($templatePath) has only $liveCount data-live placeholders; expected at least 30")
}

if ($findings.Count -gt 0) {
    $findings | ForEach-Object { Write-Host "FAIL: $_" -ForegroundColor Red }
    exit 1
}

Write-Host "OK: no stale runtime metrics or static deck metrics found ($liveCount deck placeholders)." -ForegroundColor Green
