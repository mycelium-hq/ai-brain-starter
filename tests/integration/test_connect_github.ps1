# Runs scripts/connect-github.ps1 against a fake gh, so the guided GitHub sign-in
# is checked on Windows without touching a real GitHub login or browser.
# The fake gh is a .cmd (what Start-Process and Get-Command find on PATH) that
# hands off to a small PowerShell file. Set-Clipboard and the browser open are
# real calls on the runner: the test reads the clipboard back.
# Refs mycelium-hq/tickets#8444. Exit 0 = pass, 1 = fail.

$ErrorActionPreference = "Continue"
$Script = Join-Path $PSScriptRoot "..\..\scripts\connect-github.ps1"
$Work = Join-Path ([System.IO.Path]::GetTempPath()) ("connect-github-" + [System.Guid]::NewGuid().ToString("N").Substring(0, 8))
$Bin = Join-Path $Work "bin"
New-Item -ItemType Directory -Force -Path $Bin | Out-Null

$script:Failures = 0
function Check($cond, $msg) {
    if ($cond) { Write-Host "  ok    $msg" } else { Write-Host "  FAIL  $msg"; $script:Failures++ }
}

$fake = @'
$F = $env:FAKE_GH_DIR
New-Item -ItemType Directory -Force -Path $F | Out-Null
$a = "$($args[0]) $($args[1])"
if ($a -eq "auth status") {
    $lf = Join-Path $F "login"
    if (Test-Path $lf) { [Console]::Error.WriteLine("  Logged in to github.com account $((Get-Content $lf).Trim()) (keyring)"); exit 0 }
    [Console]::Error.WriteLine("You are not logged into any GitHub hosts."); exit 1
}
if ($a -eq "auth login") {
    if ($env:GH_TOKEN) { Set-Content (Join-Path $F "saw_token") "yes" }
    Set-Content (Join-Path $F "login_args") ($args -join " ")
    [Console]::Error.WriteLine("! First copy your one-time code: AB12-CD34")
    [Console]::Error.WriteLine("Open this URL to continue in your web browser: https://github.com/login/device")
    for ($i = 0; $i -lt 150; $i++) {
        $ap = Join-Path $F "approve"
        if (Test-Path $ap) { Copy-Item $ap (Join-Path $F "login"); exit 0 }
        if (Test-Path (Join-Path $F "expire")) { [Console]::Error.WriteLine("error: the device code has expired"); exit 1 }
        Start-Sleep -Milliseconds 100
    }
    exit 1
}
if ($a -eq "auth setup-git") { Set-Content (Join-Path $F "setup_git") "yes"; exit 0 }
exit 0
'@
Set-Content -Path (Join-Path $Bin "gh-fake.ps1") -Value $fake
Set-Content -Path (Join-Path $Bin "gh.cmd") -Value "@powershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0gh-fake.ps1`" %*"
$env:Path = "$Bin;$env:Path"
$env:GH_TOKEN = "should-be-ignored"

function Run([string]$Name, [string[]]$Rest) {
    $env:FAKE_GH_DIR = Join-Path $Work "fake-$Name"
    $env:CONNECT_GITHUB_STATE_DIR = Join-Path $Work "state-$Name"
    New-Item -ItemType Directory -Force -Path $env:FAKE_GH_DIR | Out-Null
    $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $Script @Rest *>&1 | ForEach-Object { "$_" }
    $script:Rc = $LASTEXITCODE
    return ($out -join "`n")
}

try {
    $env:CONNECT_GITHUB_WAIT_SECONDS = "30"
    Write-Host "1. not connected: start, approve, wait"
    $out = Run "new" @("start", "-Lang", "en")
    Check ($script:Rc -eq 0) "start exits 0 (got $script:Rc)"
    Check ($out -match "AB12-CD34") "start shows the code"
    Check ($out -match "not yours") "explains a wrong account"
    $clip = ""
    try { $clip = (Get-Clipboard) -join "" } catch { }
    Check ($clip -eq "AB12-CD34") "code copied to the clipboard (got '$clip')"
    Check ((Get-Content (Join-Path $Work "fake-new\login_args")) -match "--web") "gh runs the web flow with no questions"
    Check (-not (Test-Path (Join-Path $Work "fake-new\saw_token"))) "a token in the environment is not used"
    Set-Content (Join-Path $Work "fake-new\approve") "student-one"
    $out = Run "new" @("wait", "-Lang", "en")
    Check ($script:Rc -eq 0) "wait exits 0 after approval (got $script:Rc)"
    Check ($out -match '"student-one"') "wait names the connected account"
    Check (Test-Path (Join-Path $Work "fake-new\setup_git")) "git push is set to use the sign-in"

    Write-Host "2. already connected"
    New-Item -ItemType Directory -Force -Path (Join-Path $Work "fake-done") | Out-Null
    Set-Content (Join-Path $Work "fake-done\login") "already-here"
    $out = Run "done" @("-Lang", "en")
    Check ($script:Rc -eq 0 -and $out -match '"already-here"') "names the account and exits 0"
    Check (-not (Test-Path (Join-Path $Work "fake-done\login_args"))) "starts no sign-in"

    Write-Host "3. expired code"
    $null = Run "exp" @("start", "-Lang", "en")
    Set-Content (Join-Path $Work "fake-exp\expire") "x"
    $out = Run "exp" @("wait", "-Lang", "en")
    Check ($script:Rc -eq 1 -and $out -match "expired") "says the code expired and fails"

    Write-Host "4. Spanish"
    $out = Run "es" @("start", "-Lang", "es")
    Check ($out -match "Tu c.digo de un solo uso es: AB12-CD34") "Spanish messages"
    Set-Content (Join-Path $Work "fake-es\expire") "x"
} finally {
    Start-Sleep -Seconds 1
    Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
}

if ($script:Failures -gt 0) { Write-Host "$script:Failures check(s) failed"; exit 1 }
Write-Host "all checks passed"
exit 0
