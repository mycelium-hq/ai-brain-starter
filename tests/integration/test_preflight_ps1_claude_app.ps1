# preflight.ps1 accepts a computer that has only the Claude desktop app, in either download, and
# refuses one with no Claude at all (tickets#8940). It once looked only where neither one installs.
# The two places are faked: a file for the .exe download, the package query for the MSIX.
$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { Write-Host "SKIPPED: needs Windows"; exit 0 }

$preflight = Join-Path $PSScriptRoot "..\..\scripts\preflight.ps1"
$tmp = Join-Path $env:TEMP ("claude-app-" + [guid]::NewGuid().ToString("N"))
$env:LOCALAPPDATA = Join-Path $tmp "local"
$env:ProgramFiles = Join-Path $tmp "programs"
New-Item -ItemType Directory -Force -Path $env:LOCALAPPDATA | Out-Null
# No claude command anywhere.
$env:PATH = (($env:PATH -split ';') | Where-Object { $_ -and -not (Get-ChildItem -LiteralPath $_ -Filter "claude*" -ErrorAction SilentlyContinue) }) -join ';'
$env:PREFLIGHT_LANG = "en"
# Defined here, so the script under test (a child scope) calls this one, not Windows'.
$env:FAKE_CLAUDE_MSIX = ""
function Get-AppxPackage { param([string]$Name) if ($env:FAKE_CLAUDE_MSIX -and $Name -eq "Claude") { [pscustomobject]@{ Name = "Claude"; InstallLocation = "C:\Program Files\WindowsApps\Claude_test" } } }

function Get-Refusal {
    $report = (& $preflight -Json | Out-String) | ConvertFrom-Json
    @($report.lines.red | Where-Object { $_ -like "*Claude Code is not installed*" }) | Select-Object -First 1
}
$script:failed = 0
function Check($ok, $what) { if ($ok) { Write-Host "  ok   $what" } else { Write-Host "  FAIL $what"; $script:failed++ } }
function Install-Fake($path) { New-Item -ItemType File -Force -Path (Join-Path $env:LOCALAPPDATA $path) | Out-Null }
function Reset-Fake { Remove-Item -Recurse -Force (Join-Path $env:LOCALAPPDATA "*") -ErrorAction SilentlyContinue; $env:FAKE_CLAUDE_MSIX = "" }

$none = Get-Refusal
Check ([bool]$none -and $none -like "*claude.ai/download*") "with no Claude at all it refuses and says where to get it"
Reset-Fake; Install-Fake "AnthropicClaude\claude.exe"
Check (-not (Get-Refusal)) "the .exe download of the app is enough"
Reset-Fake; $env:FAKE_CLAUDE_MSIX = "1"
Check (-not (Get-Refusal)) "the MSIX download of the app is enough"
Reset-Fake; Install-Fake "Programs\Claude\Claude.exe"
Check (-not (Get-Refusal)) "the older folder still counts"

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
if ($script:failed) { Write-Host "$($script:failed) check(s) failed"; exit 1 }
Write-Host "PASS: test_preflight_ps1_claude_app"
exit 0
