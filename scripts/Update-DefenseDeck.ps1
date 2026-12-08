<#
.SYNOPSIS
    Refreshes docs/fyp-defense-deck.html from live APIs, artifacts, and verification commands.
.DESCRIPTION
    Reads docs/fyp-defense-deck.template.html (data-live placeholders) and writes the
    generated deck. Values come from:
      - GET /water/demo/summary
      - GET /water/wai/today
      - GET /water/wai/validation
      - services/ml-pipeline/models/artifacts/metrics.json
      - pytest --collect-only, tsc --noEmit, git
    Use -SkipTests / -SkipTypeScript for a faster refresh. Use -Check to validate
    placeholders without writing the deck.
.EXAMPLE
    .\scripts\Update-DefenseDeck.ps1
.EXAMPLE
    .\scripts\Update-DefenseDeck.ps1 -Check
#>
param(
    [string]$ApiBase = 'http://localhost:8100',
    [string]$TemplatePath = 'docs/fyp-defense-deck.template.html',
    [string]$DeckPath = 'docs/fyp-defense-deck.html',
    [switch]$SkipTests,
    [switch]$SkipTypeScript,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
function Resolve-RepoPath([string]$Path) {
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return (Join-Path $RepoRoot $Path)
}

$TemplatePath = Resolve-RepoPath $TemplatePath
$DeckPath = Resolve-RepoPath $DeckPath

function Get-Json([string]$Url) {
    return Invoke-RestMethod -Uri $Url -TimeoutSec 60
}

function Format-Date($Value) {
    if ($null -eq $Value -or "$Value" -eq '') { return '-' }
    return ([datetime]$Value).ToString('yyyy-MM-dd')
}

function Format-Pct($Value, [int]$Decimals = 1) {
    if ($null -eq $Value) { return '-' }
    $fmt = '{0:N' + $Decimals + '}%'
    return ($fmt -f ([double]$Value * 100))
}

function Format-SignedPct($Value, [int]$Decimals = 1) {
    if ($null -eq $Value) { return '-' }
    $fmt = '{0:+0.' + ('0' * $Decimals) + ';-0.' + ('0' * $Decimals) + ';0.' + ('0' * $Decimals) + '}%'
    return ($fmt -f [double]$Value)
}

function Format-SignedRatio($Value) {
    if ($null -eq $Value) { return '-' }
    return ('{0:+0.000;-0.000;0.000}' -f [double]$Value)
}

function Get-PytestResult {
    $serviceDir = Join-Path $RepoRoot 'services/aquavision-service'
    Push-Location $serviceDir
    try {
        $output = @(& python -m pytest -q 2>&1)
        $exitCode = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    $summary = @($output | Where-Object { $_ -match '\d+ passed' } | Select-Object -Last 1)
    if ($exitCode -ne 0) {
        throw "pytest failed: $($summary -join ' ')"
    }
    $match = [regex]::Match(($summary -join ' '), '(\d+) passed(?:, (\d+) skipped)?')
    if (-not $match.Success) {
        throw "Could not parse pytest summary: $($summary -join ' ')"
    }
    return [pscustomobject]@{
        Passed = [int]$match.Groups[1].Value
        Skipped = $(if ($match.Groups[2].Success) { [int]$match.Groups[2].Value } else { 0 })
    }
}

function Get-TypeScriptErrors {
    $dashboardDir = Join-Path $RepoRoot 'packages/dashboard'
    Push-Location $dashboardDir
    try {
        $output = @(& npx tsc --noEmit 2>&1)
    } finally {
        Pop-Location
    }
    return @($output | Where-Object { $_ -match 'error TS\d+' }).Count
}

function Get-GitSummary {
    Push-Location $RepoRoot
    try {
        $branch = (& git rev-parse --abbrev-ref HEAD 2>$null) -join ''
        $commit = (& git rev-parse --short HEAD 2>$null) -join ''
        $subject = (& git log -1 --pretty=%s 2>$null) -join ''
        $shortstat = (& git show --shortstat --format= HEAD 2>$null) -join ' '
    } finally {
        Pop-Location
    }
    if (-not $branch -or -not $commit) { return 'git unavailable' }
    $match = [regex]::Match($shortstat, '(\d+) files? changed(?:, (\d+) insertions?\(\+\))?(?:, (\d+) deletions?\(-\))?')
    if ($match.Success) {
        $files = $match.Groups[1].Value
        $insertions = if ($match.Groups[2].Success) { $match.Groups[2].Value } else { '0' }
        $deletions = if ($match.Groups[3].Success) { $match.Groups[3].Value } else { '0' }
        return "git: $branch at $commit - `"$subject`", $files files, +$insertions/-$deletions."
    }
    return "git: $branch at $commit - `"$subject`"."
}

function Get-SeverityWithinOne($ConfusionMatrix, $Report) {
    $rank = @{ Normal = 0; Moderate = 1; Stressed = 2; Severe = 3; Critical = 4 }
    $labels = @($Report.PSObject.Properties |
        Where-Object {
            $_.Value.support -ne $null -and
            $_.Name -notin @('accuracy', 'macro avg', 'weighted avg')
        } |
        ForEach-Object { $_.Name })
    $total = 0
    $within = 0
    for ($i = 0; $i -lt $ConfusionMatrix.Count; $i++) {
        $row = @($ConfusionMatrix[$i])
        for ($j = 0; $j -lt $row.Count; $j++) {
            $n = [int]$row[$j]
            $total += $n
            if ($n -gt 0 -and $i -lt $labels.Count -and $j -lt $labels.Count -and
                $rank.ContainsKey($labels[$i]) -and $rank.ContainsKey($labels[$j]) -and
                [Math]::Abs($rank[$labels[$i]] - $rank[$labels[$j]]) -le 1) {
                $within += $n
            }
        }
    }
    return [pscustomobject]@{
        N = $total
        Within = $within
        Rate = $(if ($total -gt 0) { [Math]::Round($within / $total, 4) } else { $null })
    }
}

$summary = Get-Json "$ApiBase/water/demo/summary"
$today = Get-Json "$ApiBase/water/wai/today"
$validation = Get-Json "$ApiBase/water/wai/validation"

$metricsPath = Join-Path $RepoRoot 'services/ml-pipeline/models/artifacts/metrics.json'
$metrics = Get-Content -Raw -LiteralPath $metricsPath | ConvertFrom-Json
$severity = Get-SeverityWithinOne $metrics.confusion_matrix $metrics.classifier.classification_report
$blendSkill = if ($metrics.persistence_baseline.mae -ne 0) {
    1 - ($metrics.blend.mae / $metrics.persistence_baseline.mae)
} else { $null }

if ($SkipTests) {
    $testPassed = 'skipped'
    $testSkipped = 'skipped'
} else {
    $testResult = Get-PytestResult
    $testPassed = [string]$testResult.Passed
    $testSkipped = [string]$testResult.Skipped
}
$tsErrors = if ($SkipTypeScript) { 'skipped' } else { [string](Get-TypeScriptErrors) }

$values = @{
    'regions.monitored'          = [string]$summary.regions_monitored
    'assets.active'              = [string]$summary.active_assets
    'models.versions'            = [string]$summary.model_versions
    'tests.passed'               = $testPassed
    'tests.skipped'              = $testSkipped
    'indicators.weekly_rows'     = [string]$summary.weekly_rows
    'indicators.weeks_covered'   = [string]$summary.weeks_covered
    'indicators.latest_week'     = Format-Date $summary.latest_week
    'indicators.regions_current' = "$($summary.regions_current)/$($summary.regions_current)"
    'surface.punjab_change'      = Format-SignedPct $summary.punjab_change_pct
    'surface.sindh_change'       = Format-SignedPct $summary.sindh_change_pct
    'surface.rows_written'       = [string]$summary.surface_water_rows
    'wai.avg'                    = ('{0:N2}' -f [double]$today.national_avg_wai)
    'wai.matched'                = "$($today.cross_check.matched)/$($today.cross_check.compared)"
    'wai.week'                   = Format-Date $today.week_start_date
    'wai.verdict'                = [string]$today.verdict
    'forecast.scored_predictions' = [string]$summary.scored_predictions
    'forecast.live_rows'         = [string]$summary.live_forecast_rows
    'forecast.period'            = "$(Format-Date $summary.forecast_period_start) -> $(Format-Date $summary.forecast_period_end)"
    'wai.blend_r2'               = ('{0:N4}' -f [double]$metrics.blend.r2)
    'wai.blend_skill'            = Format-SignedRatio $blendSkill
    'wai.confidence'             = Format-Pct $validation.mean_confidence
    'wai.hit10'                  = Format-Pct $validation.hit_rate_10
    'wai.gap'                    = Format-SignedPct ($validation.calibration_gap * 100)
    'wai.interval_test'          = Format-Pct $metrics.interval.ci_coverage_80_test
    'wai.severity_exact'         = Format-Pct $metrics.classifier.accuracy
    'wai.severity_within'        = Format-Pct $severity.Rate
    'validation.reports'         = [string]$summary.validation_reports
    'models.production'          = [string]$summary.models_in_production
    'models.shadow'              = [string]$summary.models_in_shadow
    'models.production_since'    = Format-Date $summary.latest_production_signed
    'alerts.open'                = [string]$summary.alerts_open
    'alerts.escalated'           = [string]$summary.alerts_escalated
    'alerts.new'                 = [string]$summary.alerts_new
    'alerts.resolved'            = [string]$summary.alerts_resolved
    'alerts.total'               = [string]$summary.alerts_total
    'roles.count'                = [string]$summary.roles
    'ts.errors'                  = $tsErrors
    'pipeline.irsa_success'      = [string]$summary.irsa_runs_success
    'pipeline.ml_success'        = [string]$summary.ml_runs_success
    'git.summary'                = Get-GitSummary
    'meta.generated_at'          = (Get-Date).ToString('yyyy-MM-dd HH:mm zzz')
}

$html = Get-Content -Raw -LiteralPath $TemplatePath
$missing = New-Object System.Collections.Generic.List[string]
$pattern = '(?is)(?<open><(?<tag>[a-z0-9]+)(?<attrs>[^>]*?)\sdata-live="(?<key>[^"]+)"[^>]*>)(?<content>.*?)(?<close></\k<tag>>)'
$generated = [regex]::Replace($html, $pattern, {
    param($match)
    $key = $match.Groups['key'].Value
    $open = $match.Groups['open'].Value
    $close = $match.Groups['close'].Value
    if ($script:values.ContainsKey($key)) {
        return $open + [string]$script:values[$key] + $close
    }
    if (-not $script:missing.Contains($key)) { $script:missing.Add($key) }
    return $open + '-' + $close
})

if ($missing.Count -gt 0) {
    throw "Unresolved deck placeholders: $($missing -join ', ')"
}

if ($Check) {
    Write-Host "Deck check passed: $($values.Count) live values resolved from the template."
    return
}

$generated = $generated.TrimEnd("`r", "`n") + [Environment]::NewLine
[System.IO.File]::WriteAllText($DeckPath, $generated, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Deck refreshed: $DeckPath"
Write-Host "  tests=$($values['tests.passed'])  ts_errors=$($values['ts.errors'])  WAI=$($values['wai.avg'])  regions=$($values['regions.monitored'])"
