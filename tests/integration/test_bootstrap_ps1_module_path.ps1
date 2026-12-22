# tickets#8897: bootstrap.ps1 still has its own cmdlets when Windows PowerShell 5.1
# inherits PowerShell 7's module path (5.1 started by a program that was started
# from 7). The first leg runs without the line and expects the failure.
$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { Write-Host "SKIPPED: Windows only"; exit 0 }

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$lines = Get-Content -LiteralPath (Join-Path $repo "bootstrap.ps1") -Encoding UTF8
$start = [array]::IndexOf($lines, "# ai-brain:modulepath:start")
$end = [array]::IndexOf($lines, "# ai-brain:modulepath:end")
if ($start -lt 0 -or $end -le $start) { Write-Host "FAIL: the marked block is gone from bootstrap.ps1"; exit 1 }
$block = ($lines[$start..$end]) -join "`n"

$seven = Join-Path $env:ProgramFiles "PowerShell\7\Modules"
if (-not (Test-Path -LiteralPath (Join-Path $seven "Microsoft.PowerShell.Utility"))) {
    Write-Host "FAIL: no PowerShell 7 modules at $seven, so the failure cannot be reproduced"
    exit 1
}

$work = Join-Path $env:TEMP ("modpath-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $work | Out-Null
$saved = $env:PSModulePath
$failed = 0
try {
    $file = Join-Path $work "hashed.txt"
    Set-Content -LiteralPath $file -Value "x"
    foreach ($leg in @(
        @{ name = "without the line"; head = ""; works = $false },
        @{ name = "as shipped"; head = $block; works = $true })) {
        $child = Join-Path $work "child.ps1"
        Set-Content -LiteralPath $child -Encoding UTF8 -Value @(
            '$ErrorActionPreference = "Stop"',
            $leg.head,
            "(Get-FileHash -LiteralPath '$file').Hash")
        $env:PSModulePath = "$seven;$saved"
        $ErrorActionPreference = "Continue"
        $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $child 2>&1 | Out-String
        $code = $LASTEXITCODE
        $ErrorActionPreference = "Stop"
        $env:PSModulePath = $saved
        $worked = ($code -eq 0 -and $out -match "[0-9A-F]{64}")
        if ($worked -eq $leg.works) {
            Write-Host "  ok: $($leg.name): hashing $(if ($worked) { 'works' } else { 'fails' })"
        } else {
            Write-Host "  FAIL: $($leg.name): exit $code, output: $out"
            $failed++
        }
    }
} finally {
    $env:PSModulePath = $saved
    Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failed) { exit 1 }
Write-Host "PASS: test_bootstrap_ps1_module_path"
exit 0
