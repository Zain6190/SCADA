param(
  [string]$Base = 'http://127.0.0.1:8100',
  [string]$User = 'admin',
  [string]$Password = 'admin123'
)
$ErrorActionPreference = 'Stop'

$loginFile = Join-Path $env:TEMP 'ibcp-reset-login.json'
Set-Content -Path $loginFile -Value ('{"username":"' + $User + '","password":"' + $Password + '"}') -Encoding ASCII

$login = Invoke-RestMethod -Uri "$Base/auth/login" -Method Post -ContentType 'application/json' -Body (Get-Content -Raw $loginFile)
if (-not $login.access_token) { throw "login failed" }
$auth = @{ Authorization = "Bearer $($login.access_token)" }

$anchor = Invoke-RestMethod -Uri "$Base/water/ot/anchor" -Method Post -Headers $auth -ContentType 'application/json' -Body '{}'
"anchor: $($anchor.banner)"

$devices = Invoke-RestMethod -Uri "$Base/water/ot/devices" -Method Get -Headers $auth
foreach ($d in $devices) {
  $body = @{ asset_id = $d.asset_id; kind = 'clear'; actor = 'reset-script' } | ConvertTo-Json
  $r = Invoke-RestMethod -Uri "$Base/water/ot/hmi/fault" -Method Post -Headers $auth -ContentType 'application/json' -Body $body
  "asset $($d.asset_id) $($d.device_code): $($r.banner)"
}

$view = Invoke-RestMethod -Uri "$Base/water/ot/process-view" -Method Get -Headers $auth
"--- modes after reset ---"
foreach ($a in $view.assets) {
  "asset $($a.asset_id) $($a.device_code): $($a.mode)  interlocks=[$($a.interlock_reasons -join ',')]"
}
