#!/usr/bin/env pwsh
# tickets#8786: bootstrap.ps1's Test-GranolaConnector asks Claude Code whether
# Granola is connected, by exit code. Under $ErrorActionPreference = "Stop" on
# Windows PowerShell 5.1 a native command that writes to its error stream (what
# `claude mcp get` does when there is no such connector) must not end the install.
# Takes the REAL function out of bootstrap.ps1 (between its ai-brain:granola-connector
# markers) and puts a stand-in `claude` first on PATH. Never the real claude.
# Runs on pwsh 7 (CI ubuntu) and Windows PowerShell 5.1.
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$src = [System.IO.File]::ReadAllText((Join-Path $Root 'bootstrap.ps1'))
$m = [regex]::Match($src, '(?s)# ai-brain:granola-connector:start.*?# ai-brain:granola-connector:end')
if (-not $m.Success) { Write-Host 'FAIL: setup: granola-connector block not found in bootstrap.ps1'; exit 1 }
. ([scriptblock]::Create($m.Value))

$failures = 0
function Check([bool]$Cond, [string]$Msg) { if (-not $Cond) { Write-Host "FAIL: $Msg"; $script:failures++ } }
$onUnix = ($IsLinux -or $IsMacOS)
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("granola-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$savedPath = $env:PATH
function Set-Claude([int]$Code, [bool]$WriteStderr) {
    if ($onUnix) {
        $f = Join-Path $tmp 'claude'
        $body = "#!/bin/sh`n"
        if ($WriteStderr) { $body += "echo 'granola: not connected yet' 1>&2`n" }
        $body += "exit $Code`n"
        [System.IO.File]::WriteAllText($f, $body)
        & chmod +x $f
    } else {
        $f = Join-Path $tmp 'claude.cmd'
        $body = "@echo off`r`n"
        if ($WriteStderr) { $body += "echo granola: not connected yet 1>&2`r`n" }
        $body += "exit /b $Code`r`n"
        [System.IO.File]::WriteAllText($f, $body)
    }
}
try {
    $sep = [System.IO.Path]::PathSeparator
    $env:PATH = "$tmp$sep$savedPath"

    # A. a stand-in that writes to its error stream and exits 1: "no", script not stopped.
    Set-Claude 1 $true
    $ErrorActionPreference = 'Stop'
    $reached = $false; $answer = $null
    try { $answer = Test-GranolaConnector; $reached = $true } catch { Write-Host "  stopped: $_" }
    Check $reached 'A: a claude that writes to stderr stopped the script'
    Check ($answer -eq $false) "A: exit 1 must answer no (got $answer)"

    # B. exits 0: "yes".
    Set-Claude 0 $false
    Check ((Test-GranolaConnector) -eq $true) 'B: exit 0 must answer yes'

    # C. exits 0 but also writes to stderr: still yes.
    Set-Claude 0 $true
    Check ((Test-GranolaConnector) -eq $true) 'C: exit 0 with stderr output must still answer yes'

    # D. no claude at all: no.
    Remove-Item (Join-Path $tmp 'claude*') -Force
    $env:PATH = $tmp
    Check ((Test-GranolaConnector) -eq $false) 'D: no claude command must answer no'
} finally {
    $env:PATH = $savedPath
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failures -gt 0) { Write-Host "FAIL: test_bootstrap_ps1_granola_connector ($failures failure(s))"; exit 1 }
Write-Host 'PASS: test_bootstrap_ps1_granola_connector (4 checks)'
exit 0
