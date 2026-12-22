# A person who runs bootstrap.ps1 in their own PowerShell window is never left waiting for typing.
# The installer once stopped at an optional GitHub login and told them to press Ctrl+C to skip,
# which ends the whole install before the hooks are in (tickets#8939).
# Needs a real Windows console; windows-install.yml runs it after the end-to-end install.
$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { Write-Host "SKIPPED: needs a Windows console"; exit 0 }

$root  = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$log   = Join-Path $env:TEMP "bootstrap-own-window.log"
$stdin = Join-Path $env:TEMP "bootstrap-own-window.stdin"
Remove-Item $log, $stdin -ErrorAction SilentlyContinue
$run = "[Console]::IsInputRedirected | Set-Content '$stdin'; Start-Transcript -Path '$log' | Out-Null; & '$root\bootstrap.ps1'; `$code = `$LASTEXITCODE; Stop-Transcript | Out-Null; exit `$code"

# Start-Process opens a new console, so its input is a keyboard, as in a person's window.
$p = Start-Process powershell -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', "`"$run`"" -PassThru -WindowStyle Hidden
$null = $p.Handle   # Windows PowerShell 5.1 loses ExitCode without this
$finished = $p.WaitForExit(12 * 60 * 1000)
if (-not $finished) { taskkill /F /T /PID $p.Id | Out-Null }

$text = if (Test-Path $log) { Get-Content -Raw -LiteralPath $log } else { "" }
$tail = ($text -split "`r?`n" | Select-Object -Last 25) -join "`n"
function Fail($why) { Write-Host "::error::$why"; Write-Host "--- last lines of the window ---`n$tail"; exit 1 }

if (-not (Test-Path $stdin) -or (Get-Content -Raw $stdin).Trim() -ne "False") { Fail "the window's input was not a keyboard, so this tested nothing" }
if (-not $finished) { Fail "the installer was still waiting for typing after 12 minutes" }
if ($p.ExitCode -ne 0) { Fail "the installer exited $($p.ExitCode)" }
if ($text -notmatch "Install complete") { Fail "the installer ended before its last step" }
if ($text -notmatch "/connect-github") { Fail "the install did not say how to connect GitHub later" }
Write-Host "PASS: installed in a person's own window with nothing typed."
