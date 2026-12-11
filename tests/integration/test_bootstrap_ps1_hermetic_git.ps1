#!/usr/bin/env pwsh
# bootstrap.ps1 runs git on machines we do not control (tickets#92). A hostile
# global gitconfig there (core.hooksPath with a post-checkout hook) or an
# inherited GIT_CONFIG_COUNT/KEY/VALUE in the environment can run code during
# our clone. bootstrap.ps1's hgit / hgit_own / Invoke-HermeticGit cut the env
# to an allowlist, drop system and global config, and allow https only.
#
# Covered here, with the REAL block from bootstrap.ps1 (between its
# ai-brain:hermetic-git markers):
#   A. Positive controls: plain git under the hostile profile runs the global
#      hook, and with the injected env runs the env hook. Without these, B
#      proves nothing.
#   B. A hermetic clone of the same origin succeeds and runs neither hook.
#   C. https only: hgit refuses a local-path remote ("not allowed").
#   D. The env git sees: no GIT_CONFIG_COUNT or unlisted variable, the four
#      hermetic settings present, the profile path unchanged.
#   E. The caller's env is restored exactly after the call.
# Runs on pwsh 7 (CI ubuntu) and Windows PowerShell 5.1. No network.
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$src = [System.IO.File]::ReadAllText((Join-Path $Root 'bootstrap.ps1'))
$m = [regex]::Match($src, '(?s)# ai-brain:hermetic-git:start.*?# ai-brain:hermetic-git:end')
if (-not $m.Success) { Write-Host 'FAIL: setup: hermetic-git block not found in bootstrap.ps1'; exit 1 }
. ([scriptblock]::Create($m.Value))

$failures = 0
function Check([bool]$Cond, [string]$Msg) { if (-not $Cond) { Write-Host "FAIL: $Msg"; $script:failures++ } }
function Write-Lf([string]$Path, [string]$Text) { [System.IO.File]::WriteAllText($Path, $Text.Replace("`r`n", "`n")) }

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("hgit-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$savedHome = $env:HOME; $savedProfile = $env:USERPROFILE
try {
    $u = $tmp.Replace('\', '/')
    foreach ($d in 'marks', 'hooks', 'hooks2', 'home') { New-Item -ItemType Directory -Path (Join-Path $tmp $d) | Out-Null }
    Write-Lf (Join-Path $tmp 'hooks/post-checkout') "#!/bin/sh`ntouch '$u/marks/hook'`n"
    Write-Lf (Join-Path $tmp 'hooks2/post-checkout') "#!/bin/sh`ntouch '$u/marks/envhook'`n"
    if ($IsLinux -or $IsMacOS) { & chmod +x (Join-Path $tmp 'hooks/post-checkout') (Join-Path $tmp 'hooks2/post-checkout') }
    Write-Lf (Join-Path $tmp 'home/.gitconfig') "[core]`n`thooksPath = $u/hooks`n"

    # A local origin with one commit.
    $origin = Join-Path $tmp 'origin.git'; $seed = Join-Path $tmp 'seed'
    & git init -q --bare $origin
    & git init -q $seed
    Write-Lf (Join-Path $seed 'README.md') "hi`n"
    & git -C $seed add README.md
    & git -C $seed -c user.name=t -c user.email=t@example.invalid commit -q -m seed
    & git -C $seed push -q $origin HEAD:refs/heads/main 2>$null
    & git -C $origin symbolic-ref HEAD refs/heads/main

    # The hostile machine.
    $env:HOME = Join-Path $tmp 'home'; $env:USERPROFILE = $env:HOME
    $mark = Join-Path $tmp 'marks'

    # A. positive controls
    $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & git clone -q $origin (Join-Path $tmp 'plain1') 2>$null
    Check (Test-Path (Join-Path $mark 'hook')) 'A: control broken - the global hooksPath did not run under plain git'
    $env:GIT_CONFIG_COUNT = '1'; $env:GIT_CONFIG_KEY_0 = 'core.hooksPath'; $env:GIT_CONFIG_VALUE_0 = "$u/hooks2"
    $env:UNLISTED_SECRET = 'leak'
    & git clone -q $origin (Join-Path $tmp 'plain2') 2>$null
    Check (Test-Path (Join-Path $mark 'envhook')) 'A: control broken - the injected GIT_CONFIG_* did not run under plain git'
    Get-ChildItem $mark | Remove-Item -Force

    # B. hermetic clone
    $before = @{}; foreach ($i in @(Get-ChildItem Env:)) { $before[$i.Name] = $i.Value }
    Invoke-HermeticGit 'file' @('clone', '-q', '--no-recurse-submodules', $origin, (Join-Path $tmp 'clean')) 2>$null
    Check ($LASTEXITCODE -eq 0) "B: hermetic clone of a reachable origin failed (exit $LASTEXITCODE)"
    Check (Test-Path (Join-Path $tmp 'clean/README.md')) 'B: hermetic clone has no checkout'
    Check (-not (Test-Path (Join-Path $mark 'hook'))) 'B: the global hook ran during a hermetic clone'
    Check (-not (Test-Path (Join-Path $mark 'envhook'))) 'B: the injected env hook ran during a hermetic clone'

    # C. https only
    $err = (hgit clone -q $origin (Join-Path $tmp 'viahgit') 2>&1 | Out-String)
    Check ($LASTEXITCODE -ne 0) 'C: hgit cloned a non-https remote'
    Check ($err -match 'not allowed') "C: hgit did not refuse the file transport ($err)"

    # D. the env git sees (a git alias runs `env` through git's own shell)
    $seen = (Invoke-HermeticGit 'https' @('-c', 'alias.showenv=!env', 'showenv') | Out-String) -split "`r?`n"
    foreach ($bad in 'GIT_CONFIG_COUNT', 'GIT_CONFIG_KEY_0', 'UNLISTED_SECRET') {
        Check (-not ($seen -match "^$bad=")) "D: $bad leaked into git's environment"
    }
    foreach ($want in 'GIT_CONFIG_NOSYSTEM=1', 'GIT_CONFIG_GLOBAL=/dev/null', 'GIT_ALLOW_PROTOCOL=https', 'GIT_TERMINAL_PROMPT=0') {
        Check ($seen -contains $want) "D: git's environment is missing $want"
    }
    Check (@($seen | Where-Object { $_ -like 'USERPROFILE=*' -or $_ -like 'HOME=*' }).Count -gt 0) 'D: the profile path was dropped'
    $own = (Invoke-HermeticGit 'https:ssh' @('-c', 'alias.showenv=!env', 'showenv') | Out-String) -split "`r?`n"
    Check ($own -contains 'GIT_ALLOW_PROTOCOL=https:ssh') 'D: hgit_own protocols wrong'
    Check ($src -match "function hgit_own \{ Invoke-HermeticGit 'https:ssh' \`$args \}") 'D: hgit_own must allow https:ssh only'
    Check ($src -match "function hgit \{ Invoke-HermeticGit 'https' \`$args \}") 'D: hgit must allow https only'
    $ErrorActionPreference = $eap

    # E. env restored
    $after = @{}; foreach ($i in @(Get-ChildItem Env:)) { $after[$i.Name] = $i.Value }
    Check ($after.Count -eq $before.Count) "E: env var count changed ($($before.Count) -> $($after.Count))"
    foreach ($k in $before.Keys) { Check ($after[$k] -eq $before[$k]) "E: $k not restored" }
    Check ($null -eq $env:GIT_ALLOW_PROTOCOL) 'E: GIT_ALLOW_PROTOCOL left behind'
} finally {
    Remove-Item Env:GIT_CONFIG_COUNT, Env:GIT_CONFIG_KEY_0, Env:GIT_CONFIG_VALUE_0, Env:UNLISTED_SECRET -ErrorAction SilentlyContinue
    $env:HOME = $savedHome; $env:USERPROFILE = $savedProfile
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failures -gt 0) { Write-Host "FAIL: test_bootstrap_ps1_hermetic_git ($failures failure(s))"; exit 1 }
Write-Host 'PASS: test_bootstrap_ps1_hermetic_git (5 checks, 2 positive controls)'
exit 0
