#Requires -Version 5.1
<#
  Backups of several vaults that run at the same minute never lose each other's settings (tickets#8787).

  Every daily task starts at 03:00 and every vault's settings share one file. Four processes load the real
  vault-backup.ps1 and write their own vault's settings ten times each, at the same time; then every vault must
  still have its own destination and its own newest "last". Runs under Windows PowerShell 5.1 and under pwsh.
#>
$ErrorActionPreference = "Stop"
$VB = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) "scripts/vault-backup.ps1"
$Dir = Join-Path ([System.IO.Path]::GetTempPath()) ("vbk-race-" + [Guid]::NewGuid().ToString("N").Substring(0, 10))
New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$env:VAULT_BACKUP_CONF = Join-Path $Dir "conf.json"
$env:VAULT_BACKUP_MARKER = Join-Path $Dir "marker"
$Vaults = "C:\v\One", "C:\v\Two", "C:\v\Three", "C:\v\Four"

$Child = Join-Path $Dir "child.ps1"
Set-Content -LiteralPath $Child -Encoding UTF8 -Value @'
param([string]$Script, [string]$Mine, [string]$Go)
$ErrorActionPreference = "Stop"
. $Script  # also sets $Vault and the script's other parameters here
while (-not (Test-Path -LiteralPath $Go)) { Start-Sleep -Milliseconds 20 }
foreach ($i in 1..10) { Set-ConfEntry $Mine @{ last = "run-$i" } }
'@

$failed = 0
try {
  . $VB
  foreach ($v in $Vaults) { Set-ConfEntry $v @{ dest = "D:\copies\" + (Split-Path -Leaf $v); keep = 7 } }
  $exe = (Get-Process -Id $PID).Path
  $go = Join-Path $Dir "go"
  $runs = foreach ($v in $Vaults) {
    Start-Process -FilePath $exe -PassThru -NoNewWindow -ArgumentList @(
      "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$Child`"", "`"$VB`"", "`"$v`"", "`"$go`"")
  }
  foreach ($r in $runs) { $null = $r.Handle }  # keeps the exit code readable on 5.1
  Start-Sleep -Seconds 3
  Set-Content -LiteralPath $go -Value "go"
  foreach ($r in $runs) {
    if (-not $r.WaitForExit(120000)) { Write-Host "FAIL  a run did not finish"; $failed++; $r.Kill() }
    elseif ($r.ExitCode -ne 0) { Write-Host "FAIL  a run ended with $($r.ExitCode)"; $failed++ }
  }
  foreach ($v in $Vaults) {
    $e = Get-ConfEntry $v
    $want = "D:\copies\" + (Split-Path -Leaf $v)
    if ($e -and $e.dest -eq $want -and $e.last -eq "run-10") { Write-Host "PASS  $v keeps its own settings" }
    else { Write-Host "FAIL  $v has $($e | ConvertTo-Json -Compress)"; $failed++ }
  }
  foreach ($damaged in '{ "vaults": { "C:', "") {
    Write-Host "RUN   damaged settings ($($damaged.Length) characters)"  # a hang here names the case in the log
    Remove-Item -LiteralPath "$env:VAULT_BACKUP_CONF.unreadable" -ErrorAction SilentlyContinue
    [System.IO.File]::WriteAllText($env:VAULT_BACKUP_CONF, $damaged)
    Set-ConfEntry $Vaults[0] @{ dest = "D:\copies\One" }
    $saved = Get-ConfEntry $Vaults[0]
    if ((Test-Path -LiteralPath "$env:VAULT_BACKUP_CONF.unreadable") -and $saved -and $saved.dest -eq "D:\copies\One") {
      Write-Host "PASS  damaged settings ($($damaged.Length) characters) are kept aside, and the new ones are saved"
    } else { Write-Host "FAIL  damaged settings ($($damaged.Length) characters): new ones saved: $($null -ne $saved)"; $failed++ }
  }
} finally { Remove-Item -Recurse -Force -LiteralPath $Dir -ErrorAction SilentlyContinue }
if ($failed -gt 0) { Write-Host "$failed check(s) failed"; exit 1 }
Write-Host "all settings checks passed"
exit 0
