# Back up the Neon database to backups\ (gitignored: dumps hold password hashes).
#   .\scripts\backup-neon.ps1         small backup, about 25 MB of transfer
#   .\scripts\backup-neon.ps1 -Full   everything, about 700 MB of the 5 GB free monthly transfer
# The small backup keeps every table's structure but skips the rows of the
# simulated Soft OT history and the archived source PDFs/HTML.
param([switch]$Full, [int]$Keep = 8, [int]$Tries = 5)

$root = Split-Path -Parent $PSScriptRoot
$dir = Join-Path $root 'backups'
New-Item -ItemType Directory -Force $dir | Out-Null

$pgDump = (Get-Command pg_dump -ErrorAction SilentlyContinue).Source
if (-not $pgDump) { $pgDump = 'C:\Program Files\PostgreSQL\18\bin\pg_dump.exe' }
if (-not (Test-Path $pgDump)) { Write-Output 'pg_dump not found'; exit 2 }

$line = Get-Content (Join-Path $root '.env') | Where-Object { $_ -match '^DATABASE_URL=' } | Select-Object -First 1
if (-not $line) { Write-Output 'DATABASE_URL not found in .env'; exit 2 }
$url = ($line -replace '^DATABASE_URL=', '').Trim().Trim('"').Trim("'") -replace '^postgres(ql)?(\+\w+)?://', 'postgresql://'

$kind = if ($Full) { 'full' } else { 'small' }
$out = Join-Path $dir ("neon_{0}_{1}.sql" -f $kind, (Get-Date -Format 'yyyy-MM-dd_HHmmss'))
$dumpArgs = @('-d', $url, '--format=plain', '--no-owner', '--no-privileges', '--encoding=UTF8', '-f', "$out.part")
if (-not $Full) {
    $dumpArgs += '--exclude-table-data=aquavision.water_ot_tag_values'
    $dumpArgs += '--exclude-table-data=aquavision.raw_source_records'
}

$env:PGCONNECT_TIMEOUT = '30'
for ($i = 1; $i -le $Tries; $i++) {
    & $pgDump @dumpArgs
    if ($LASTEXITCODE -eq 0 -and (Get-Content "$out.part" -Tail 8) -contains '-- PostgreSQL database dump complete') {
        Move-Item "$out.part" $out
        Write-Output ("Backup complete: {0} ({1:N1} MB)" -f $out, ((Get-Item $out).Length / 1MB))
        # Only this script's own finished backups of the same kind are pruned.
        Get-ChildItem $dir -Filter "neon_${kind}_*.sql" | Sort-Object Name -Descending | Select-Object -Skip $Keep | Remove-Item
        exit 0
    }
    Write-Output "Attempt $i of $Tries failed"
    if ($i -lt $Tries) { Start-Sleep -Seconds 15 }
}
if (Test-Path "$out.part") { Remove-Item "$out.part" }
Write-Output 'BACKUP FAILED'
exit 1
