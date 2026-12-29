#Requires -Version 5.1
<#
  IBCP-SCADA: every everyday command in one file.

    .\scripts\ibcp.ps1                 show this list
    .\scripts\ibcp.ps1 start           start the project and wait until it is ready
    .\scripts\ibcp.ps1 stop            stop the project (data is safe in Neon)
    .\scripts\ibcp.ps1 restart         restart the API (Soft OT then loads the newest day)
    .\scripts\ibcp.ps1 status          containers and how fresh each data source is
    .\scripts\ibcp.ps1 live            fetch today's IRSA report now, on screen
    .\scripts\ibcp.ps1 logs            scheduler log
    .\scripts\ibcp.ps1 test            check every API endpoint (read only)
    .\scripts\ibcp.ps1 ui              open every demo page in a hidden browser and check it
    .\scripts\ibcp.ps1 reset           put Soft OT back to official data
    .\scripts\ibcp.ps1 metrics         accuracy of every model
    .\scripts\ibcp.ps1 backup          small database backup (about 25 MB)
    .\scripts\ibcp.ps1 db              list the ready-made database queries
    .\scripts\ibcp.ps1 db today        run one of them
    .\scripts\ibcp.ps1 db all          run all of them
    .\scripts\ibcp.ps1 sql "SELECT now()"     your own query (read only)
#>
param([string]$Command = 'help', [string]$Arg = '')
$ErrorActionPreference = 'Stop'
trap { Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
$root = Split-Path -Parent $PSScriptRoot
$Base = 'http://localhost:8100'
$User = 'admin'; $Password = 'admin123'

# ---- Database queries: add a new one here --------------------------------
$Queries = [ordered]@{
    today     = @('Latest official reading of each station', "SELECT DISTINCT ON (a.id) a.canonical_name AS station, o.observed_at::date AS day, o.source_authority AS source, o.water_level_ft AS level_ft, o.inflow_cusecs AS inflow, o.outflow_cusecs AS outflow FROM water_assets a JOIN water_observations o ON o.asset_id = a.id WHERE o.data_origin = 'REAL' AND o.source_authority IN ('IRSA','FFD/PMD') ORDER BY a.id, o.observed_at DESC;")
    tarbela   = @('Tarbela, last 10 official days', "SELECT observed_at::date AS day, water_level_ft AS level_ft, inflow_cusecs AS inflow, outflow_cusecs AS outflow FROM water_observations WHERE asset_id = 1 AND data_origin = 'REAL' AND source_authority = 'IRSA' ORDER BY observed_at DESC LIMIT 10;")
    sources   = @('Readings by source', "SELECT source_authority AS source, data_origin AS origin, count(*) AS readings, min(observed_at)::date AS first, max(observed_at)::date AS last FROM water_observations GROUP BY 1, 2 ORDER BY 3 DESC;")
    forecasts = @('Newest stored forecasts', "SELECT a.canonical_name AS station, f.horizon_days AS days, f.target_date, f.method, round(f.predicted_cusecs) AS predicted, round(f.baseline_cusecs) AS flow_now FROM forecast_ledger f JOIN water_assets a ON a.id = f.asset_id WHERE f.issued_on = (SELECT max(issued_on) FROM forecast_ledger) ORDER BY 1, 2;")
    wai       = @('Water availability index by region, newest period', "SELECT r.name AS region, w.week_start_date AS period, w.wai_score AS wai, w.severity FROM water_indicators_weekly w JOIN regions r ON r.id = w.region_id WHERE w.week_start_date = (SELECT max(week_start_date) FROM water_indicators_weekly) ORDER BY w.wai_score;")
    limits    = @('Warning limits of each station', "SELECT a.canonical_name AS station, t.warning_level_ft, t.critical_level_ft, t.warning_discharge, t.danger_discharge FROM water_asset_thresholds t JOIN water_assets a ON a.id = t.asset_id ORDER BY a.id;")
    alerts    = @('Alerts by type and status', "SELECT alert_type, severity, status, count(*) FROM water_operational_alerts GROUP BY 1, 2, 3 ORDER BY 4 DESC LIMIT 20;")
    runs      = @('Last 10 scheduler jobs', "SELECT pipeline_type AS job, status, to_char(started_at AT TIME ZONE 'Asia/Karachi', 'DD Mon HH24:MI') AS started_pkt FROM pipeline_runs ORDER BY started_at DESC LIMIT 10;")
    users     = @('Users', "SELECT count(*) AS users, count(*) FILTER (WHERE is_active) AS active FROM shared.users;")
    tables    = @('Tables and approximate rows', "SELECT schemaname || '.' || relname AS table, n_live_tup AS rows FROM pg_stat_user_tables WHERE schemaname IN ('aquavision', 'shared') ORDER BY 2 DESC;")
}

function Invoke-Db([string]$Title, [string]$Sql) {
    $psql = (Get-Command psql -ErrorAction SilentlyContinue).Source
    if (-not $psql) { $psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe' }
    if (-not (Test-Path $psql)) { throw 'psql not found: install the PostgreSQL client' }
    $line = Get-Content (Join-Path $root '.env') | Where-Object { $_ -match '^DATABASE_URL=' } | Select-Object -First 1
    if (-not $line) { throw 'DATABASE_URL not found in .env' }
    $url = ($line -replace '^DATABASE_URL=', '').Trim().Trim('"').Trim("'") -replace '^postgres(ql)?(\+\w+)?://', 'postgresql://'
    $env:PGCONNECT_TIMEOUT = '20'
    Write-Host "`n-- $Title" -ForegroundColor Cyan
    # The transaction is read only, so a mistyped query cannot change data.
    $text = "BEGIN READ ONLY;`nSET LOCAL search_path = aquavision, shared, public;`n$($Sql.TrimEnd().TrimEnd(';'));`nROLLBACK;"
    foreach ($try in 1..3) {
        $text | & $psql -d $url -X -q -P pager=off -v ON_ERROR_STOP=1
        if ($LASTEXITCODE -ne 2) { break }   # 2 = connection lost
        if ($try -lt 3) { Write-Host 'Neon did not answer, trying again...' -ForegroundColor Yellow; Start-Sleep 3 }
    }
    if ($LASTEXITCODE -ne 0) { throw 'query failed (see the message above)' }
}

function Get-Auth {
    $body = @{ username = $User; password = $Password } | ConvertTo-Json
    try { $login = Invoke-RestMethod "$Base/auth/login" -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 60 }
    catch { throw "Login failed. Is the project running?  .\scripts\ibcp.ps1 start  ($($_.Exception.Message))" }
    return @{ Authorization = "Bearer $($login.access_token)" }
}

function Wait-Api {
    Write-Host -NoNewline 'Waiting for the API '
    foreach ($i in 1..60) {
        try { if ((Invoke-WebRequest "$Base/health/live" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200) { Write-Host ' ready' -ForegroundColor Green; return } } catch { }
        Write-Host -NoNewline '.'; Start-Sleep 3
    }
    throw 'the API did not start in time: docker logs --tail 50 ibcp-api'
}

function Invoke-Compose {
    Push-Location $root
    # docker writes progress to stderr, which is not an error
    $ErrorActionPreference = 'Continue'
    try { docker compose @args; if ($LASTEXITCODE -ne 0) { throw 'docker compose failed. Is Docker Desktop running?' } } finally { Pop-Location }
}

function Show-Freshness {
    (Invoke-RestMethod "$Base/water/freshness" -TimeoutSec 60).sources | ForEach-Object {
        [pscustomobject]@{ Source = $_.label; Status = $_.status; Data = $_.period
            'Last fetch (PKT)' = $(if ($_.last_fetch_at) { ([DateTimeOffset]::Parse($_.last_fetch_at)).ToOffset([TimeSpan]::FromHours(5)).ToString('dd MMM HH:mm') }) }
    } | Format-Table -AutoSize | Out-String | Write-Host
}

function Start-Project {
    Invoke-Compose up -d --no-build aquavision scheduler frontend
    Wait-Api
    Write-Host "  Dashboard  http://localhost:3000   ($User / $Password)`n  Swagger    $Base/docs"
    Write-Host '  Open Predictions once before a demo: its first load is slow.' -ForegroundColor DarkGray
}

function Show-Status {
    docker ps --filter 'name=ibcp' --format "table {{.Names}}`t{{.Status}}"
    Show-Freshness
}

function Invoke-LiveFetch {
    Write-Host "Fetching today's report from the IRSA website (about 40 seconds)..." -ForegroundColor Cyan
    $py = 'from scheduler.main import *; from infrastructure.ingestion.irsa_downloader import auto_ingest_irsa; auto_ingest_irsa(date.today()); job_ingest_irsa()'
    $ErrorActionPreference = 'Continue'
    docker exec ibcp-scheduler python -W ignore -c $py 2>&1 | ForEach-Object { "$_" } |
        Where-Object { $_ -match 'HTTP Request|Archived|Ingesting|Duplicate|Ingestion|ERROR|Error|not available' } |
        ForEach-Object { Write-Host ($_.Substring(0, [Math]::Min(170, $_.Length))) }
    if ($LASTEXITCODE -ne 0) { throw 'the fetch failed' }
    Write-Host '"Duplicate" means that report is already saved. It is not an error.' -ForegroundColor DarkGray
    Show-Freshness
}

function Reset-SoftOt {
    $auth = Get-Auth
    $post = { param($path, $body) Invoke-RestMethod "$Base$path" -Method Post -Headers $auth -ContentType 'application/json' -Body $body -TimeoutSec 60 }
    [void](& $post '/water/ot/reset' '{"asset_id":null}')
    $last = (Invoke-RestMethod "$Base/water/ot/process-view" -Headers $auth -TimeoutSec 60).coverage.last
    [void](& $post '/water/ot/replay/goto' "{`"day`":`"$last`"}")
    $c = (Invoke-RestMethod "$Base/water/ot/process-view" -Headers $auth -TimeoutSec 60).coverage
    if (@($c.scenario_assets).Count) { throw "still in a what-if: $($c.scenario_assets -join ', ')" }
    Write-Host "Soft OT shows official data for $($c.cursor). No what-if is active." -ForegroundColor Green
}

function Test-Api {
    $auth = Get-Auth
    $paths = '/auth/me', '/health/live', '/water/overview', '/water/freshness', '/water/operational/assets',
        '/water/operational/assets/1/observations?days=7', '/water/ml/predictions/1', '/water/v2/predict/1',
        '/water/ml/model-performance', '/water/indicators?limit=5', '/water/surface-water', '/water/wai/today',
        '/water/wai/validation', '/water/regions', '/water/stress-alerts?limit=5', '/water/alerts/queue',
        '/water/flood-map/territory', '/water/ot/status', '/water/ot/process-view', '/water/sensors/status'
    $bad = 0
    foreach ($p in $paths) {
        $t = [Diagnostics.Stopwatch]::StartNew()
        try { $code = [int](Invoke-WebRequest "$Base$p" -Headers $auth -UseBasicParsing -TimeoutSec 90).StatusCode }
        catch { $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 'no answer' } }
        if ($code -ne 200) { $bad++ }
        Write-Host ('  {0,-9} {1,6} ms  {2}' -f $code, $t.ElapsedMilliseconds, $p) -ForegroundColor $(if ($code -eq 200) { 'Gray' } else { 'Red' })
    }
    if ($bad) { throw "$bad of $($paths.Count) checks failed" }
    Write-Host "All $($paths.Count) checks passed" -ForegroundColor Green
}

function Test-Pages {
    $env:UI_URL = 'http://localhost:3000'; $env:E2E_USER = $User; $env:E2E_PASS = $Password
    $env:E2E_OUT = Join-Path $root 'e2e-results'
    node (Join-Path $PSScriptRoot 'e2e\demo-smoke.mjs')
    if ($LASTEXITCODE -ne 0) { throw 'a page failed: see e2e-results' }
}

function Show-Metrics {
    $svc = Join-Path $root 'services\aquavision-service'
    $pipe = Join-Path $root 'services\ml-pipeline'

    function Show-Title([string]$t) {
        Write-Host ''
        Write-Host ('== ' + $t + ' ' + ('=' * [Math]::Max(0, 62 - $t.Length))) -ForegroundColor Cyan
    }
    function Skill([double]$modelMae, [double]$baseMae) {
        if ($baseMae -eq 0) { return $null }
        return [Math]::Round(1 - ($modelMae / $baseMae), 4)
    }
    function Verdict([double]$s) {
        if ($null -eq $s) { return '' }
        if ($s -ge 0) { return 'BEATS persistence' } else { return 'trails persistence' }
    }
    function SeverityWithinOne($cm, $report) {
        $rank = @{ Normal = 0; Moderate = 1; Stressed = 2; Severe = 3; Critical = 4 }
        $labels = @($report.PSObject.Properties |
            Where-Object { $_.Value.support -ne $null -and $_.Name -notin @('accuracy', 'macro avg', 'weighted avg') } |
            ForEach-Object { $_.Name })
        $total = 0
        $within = 0
        for ($i = 0; $i -lt $cm.Count; $i++) {
            $row = @($cm[$i])
            for ($j = 0; $j -lt $row.Count; $j++) {
                $n = [int]$row[$j]
                $total += $n
                if ($i -lt $labels.Count -and $j -lt $labels.Count -and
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

    $waiPath = Join-Path $pipe 'models\artifacts\metrics.json'
    if (-not (Test-Path $waiPath)) { throw "missing $waiPath" }
    $wai = Get-Content $waiPath -Raw | ConvertFrom-Json

    Show-Title 'WAI regional model (XGBoost, weekly)'
    Write-Host ("Model version   : {0}   train/test: {1}/{2} months" -f $wai.model_version, $wai.n_train, $wai.n_test)
    Write-Host ("Regressor  R2   : {0}   MAE {1}   RMSE {2}" -f $wai.regressor.r2, $wai.regressor.mae, $wai.regressor.rmse)
    Write-Host ("Persistence R2  : {0}   MAE {1}   RMSE {2}   (baseline = repeat current WAI)" -f $wai.persistence_baseline.r2, $wai.persistence_baseline.mae, $wai.persistence_baseline.rmse)
    $skillReg = Skill $wai.regressor.mae $wai.persistence_baseline.mae
    Write-Host ("Regressor skill : {0}  {1}" -f $skillReg, (Verdict $skillReg))
    Write-Host ("Blend alpha     : {0}  ->  R2 {1}   MAE {2}   RMSE {3}" -f $wai.blend.alpha, $wai.blend.r2, $wai.blend.mae, $wai.blend.rmse)
    Write-Host ("Blend fit       : alpha fitted on {0}" -f $wai.blend.fitted_on)
    $skillBlend = Skill $wai.blend.mae $wai.persistence_baseline.mae
    Write-Host ("Blend skill     : {0}  {1}" -f $skillBlend, (Verdict $skillBlend))
    $sev = SeverityWithinOne $wai.confusion_matrix $wai.classifier.classification_report
    Write-Host ("Classifier exact: {0}   within-one: {1}  ({2}/{3} test rows, 5 severity classes)" -f $wai.classifier.accuracy, $sev.Rate, $sev.Within, $sev.N)
    Write-Host ("CI coverage 80% : calibrated {0}   raw {1}   test {2}   (target 0.80)" -f $wai.interval.ci_coverage_80, $wai.interval.ci_coverage_80_raw, $wai.interval.ci_coverage_80_test)
    if ($null -ne $wai.interval.ci_coverage_80_test -and $wai.interval.ci_coverage_80_test -lt 0.80) {
        Write-Host '  WARNING: test coverage is below target; do not present calibrated coverage as live coverage.' -ForegroundColor Yellow
    }
    Write-Host ("Test window     : {0} .. {1}" -f $wai.test_month_range[0], $wai.test_month_range[1])

    $metaPath = Join-Path $svc 'data\models\model_metadata.json'
    if (Test-Path $metaPath) {
        $meta = Get-Content $metaPath -Raw | ConvertFrom-Json
        Show-Title 'Flood predictors (XGBoost per asset x horizon)'
        Write-Host ("Metadata generated: {0}   version {1}" -f $meta.generated_at, $meta.model_version)
        $rows = @()
        foreach ($p in $meta.assets.PSObject.Properties) {
            foreach ($m in $p.Value.models.PSObject.Properties) {
                $v = $m.Value
                if ($v.r2 -ne $null) {
                    $rows += [pscustomobject]@{
                        Asset = $v.asset_name
                        Model = $m.Name
                        Status = $v.model_status
                        R2 = [Math]::Round([double]$v.r2, 4)
                        MAE = [Math]::Round([double]$v.mae, 2)
                        RMSE = [Math]::Round([double]$v.rmse, 2)
                        MAPE = $v.mape
                    }
                } elseif ($v.accuracy -ne $null) {
                    $rows += [pscustomobject]@{
                        Asset = $v.asset_name
                        Model = $m.Name
                        Status = $v.model_status
                        Acc = $v.accuracy
                        AUC = $v.auc
                        F1 = $v.f1
                        Prec = $v.precision
                        Rec = $v.recall
                    }
                }
            }
        }
        $flood = $rows | Where-Object { $_.Model -like 'flood_predictor_*' } |
            Sort-Object @{ Expression = { if ($_.Model -match '_(\d+)$') { [int]$Matches[1] } else { 999 } } }, Asset
        if ($flood) {
            $flood | Format-Table -AutoSize | Out-String -Width 120 | Write-Host
            $avgR2 = ($flood | Measure-Object -Property R2 -Average).Average
            Write-Host ("Average flood-predictor R2: {0}   ({1} models = 11 assets x 4 horizons)" -f [Math]::Round($avgR2, 4), $flood.Count)
        }
        $cls = $rows | Where-Object { $_.Model -like 'flood_classifier*' } | Sort-Object Asset
        if ($cls) {
            Write-Host 'Flood classifier (GradientBoosting, 7-day binary: peak above threshold):'
            $cls | Format-Table Asset, Status, Acc, AUC, F1, Prec, Rec -AutoSize | Out-String -Width 120 | Write-Host
        }
    } else {
        Write-Warning "model_metadata.json not found at $metaPath (run: POST /water/ml/train)"
    }

    $rtuPath = Join-Path $svc 'ml\artifacts\rtu_metrics.json'
    if (Test-Path $rtuPath) {
        $rtu = Get-Content $rtuPath -Raw | ConvertFrom-Json
        Show-Title 'RTU telemetry models (6-hour horizon)'
        Write-Host ("Source: {0}   cadence {1}   origin {2}" -f $rtu.source, $rtu.cadence, $rtu.data_origin)
        $rtuRows = @()
        foreach ($s in $rtu.sites.PSObject.Properties) {
            $f = $s.Value.forecast
            $rtuRows += [pscustomobject]@{
                Site = $s.Name
                Readings = $s.Value.readings
                'MAE ft' = $f.mae_ft
                'RMSE ft' = $f.rmse_ft
                R2 = $f.r2
                'Persistence MAE' = $f.persistence_mae_ft
                'Skill vs persistence' = $f.skill_vs_persistence
            }
        }
        $rtuRows | Format-Table -AutoSize | Out-String -Width 120 | Write-Host
    }

    $plcPath = Join-Path $svc 'ml\artifacts\plc_metrics.json'
    if (Test-Path $plcPath) {
        $plc = Get-Content $plcPath -Raw | ConvertFrom-Json
        Show-Title 'PLC / OT attack detector (HAI 23.05 dataset)'
        Write-Host ("Signals: {0} discrete + {1} continuous   command-feedback pairs: {2}" -f `
            $plc.signal_classes.discrete_DI_DO, $plc.signal_classes.continuous_AI_AO, $plc.command_feedback_pairs.Count)
        $ad = $plc.attack_detector
        if ($ad) {
            Write-Host ("Attack detector (HistGradientBoosting): precision {0}  recall {1}  F1 {2}  ROC-AUC {3}" -f `
                $ad.precision, $ad.recall, $ad.f1, $ad.roc_auc)
        }
        if ($plc.unsupervised_vs_labels) {
            foreach ($d in $plc.unsupervised_vs_labels.PSObject.Properties) {
                Write-Host ("Unsupervised {0}: flagged {1}  precision {2}  recall {3}  F1 {4}" -f `
                    $d.Name, $d.Value.flagged, $d.Value.precision, $d.Value.recall, $d.Value.f1)
            }
        }
    }

    Write-Host ''
    Write-Host 'Formulas:  skill = 1 - modelMAE/persistenceMAE   |   R2 = 1 - SS_res/SS_tot' -ForegroundColor DarkGray
}

switch ($Command.ToLower()) {
    'start'   { Start-Project }
    'stop'    { Invoke-Compose stop frontend scheduler aquavision }
    'restart' { Invoke-Compose restart --no-deps aquavision; Wait-Api }
    'status'  { Show-Status }
    'live'    { Invoke-LiveFetch }
    'logs'    { docker logs --tail 40 ibcp-scheduler }
    'test'    { Test-Api }
    'ui'      { Test-Pages }
    'reset'   { Reset-SoftOt }
    'metrics' { Show-Metrics }
    # Separate file: the weekly Windows task runs it by that name.
    'backup'  { & (Join-Path $PSScriptRoot 'backup-neon.ps1'); exit $LASTEXITCODE }
    'sql'     { if (-not $Arg) { throw 'write the query in quotes: .\scripts\ibcp.ps1 sql "SELECT now()"' }; Invoke-Db 'your query' $Arg }
    'db'      {
        if ($Arg -eq 'all') { foreach ($k in $Queries.Keys) { Invoke-Db $Queries[$k][0] $Queries[$k][1] } }
        elseif ($Arg -and $Queries.Contains($Arg)) { Invoke-Db $Queries[$Arg][0] $Queries[$Arg][1] }
        else { foreach ($k in $Queries.Keys) { '  .\scripts\ibcp.ps1 db {0,-10} {1}' -f $k, $Queries[$k][0] } }
    }
    default   { (Get-Content $PSCommandPath | Select-Object -Skip 3 -First 17) }
}
