# bootstrap.ps1 must find pipx in the same run that installs it. `pip install --user`
# puts pipx.exe in Python's own Scripts folder, which only the registry PATH knows
# about after `pipx ensurepath`.
#
# Takes the REAL pipx block out of bootstrap.ps1 (between its ai-brain:pipx
# markers) and runs it with a real Python on a Windows runner that has pipx hidden.
# It edits the machine and user PATH (the runner ships its own pipx there) and puts
# them back, so it runs only on a CI runner. pipx goes into a temporary
# PYTHONUSERBASE.
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:GITHUB_ACTIONS -ne 'true') {
    Write-Host 'SKIPPED: test_bootstrap_ps1_pipx_path needs a Windows CI runner'; exit 0
}

$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$src = [System.IO.File]::ReadAllText((Join-Path $Root 'bootstrap.ps1'))
$block = [regex]::Match($src, '(?s)# ai-brain:pipx:start.*?# ai-brain:pipx:end')
$runNative = [regex]::Match($src, '(?s)function Run-Native\(\[scriptblock\]\$Block\) \{.*?\n\}')
$haveFn = [regex]::Match($src, '(?m)^function Have\(\$cmd\).*$')
if (-not ($block.Success -and $runNative.Success -and $haveFn.Success)) {
    Write-Host 'FAIL: setup: pipx block, Run-Native or Have not found in bootstrap.ps1'; exit 1
}
. ([scriptblock]::Create($runNative.Value))
. ([scriptblock]::Create($haveFn.Value))
function Hdr($m) { Write-Host "== $m" }
function Ok($m) { Write-Host "ok $m" }
function Err($m) { Write-Host "ERR $m"; $script:errors += @($m) }
function T($en, $es) { return $en }

$python = (Get-Command python -ErrorAction Stop).Source
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('pipxpath-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$savedPath = $env:Path
$savedUserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
$savedMachinePath = [Environment]::GetEnvironmentVariable('Path', 'Machine')
$savedUserBase = $env:PYTHONUSERBASE
$savedIgnore = $env:PIP_IGNORE_INSTALLED

# PATH without any folder that holds a pipx, in this process and in the registry
# values the block reads back.
function Remove-PipxDirs([string]$path) {
    return (($path -split ';') | Where-Object {
        $_ -and -not (Test-Path (Join-Path $_ 'pipx.exe')) -and -not (Test-Path (Join-Path $_ 'pipx.cmd'))
    }) -join ';'
}

$failures = 0
function Check([bool]$Cond, [string]$Msg) { if ($Cond) { Write-Host "  ok: $Msg" } else { Write-Host "FAIL: $Msg"; $script:failures++ } }

try {
    $env:PYTHONUSERBASE = Join-Path $tmp 'userbase'
    # The runner's Python already has pipx; install it into the user base anyway.
    $env:PIP_IGNORE_INSTALLED = '1'
    $hiddenMachine = Remove-PipxDirs $savedMachinePath
    $hiddenUser = Remove-PipxDirs $savedUserPath
    $hidden = Remove-PipxDirs $savedPath
    [Environment]::SetEnvironmentVariable('Path', $hiddenMachine, 'Machine')

    foreach ($leg in @('without the PATH refresh', 'as shipped')) {
        [Environment]::SetEnvironmentVariable('Path', $hiddenUser, 'User')
        $env:Path = $hidden
        Check (-not (Have pipx)) "$leg : premise: pipx is hidden before the block runs"
        $code = $block.Value
        if ($leg -eq 'without the PATH refresh') {
            $code = ($code -split "`n" | Where-Object { $_ -notmatch 'GetEnvironmentVariable\("Path"' }) -join "`n"
        }
        $DryRun = $false; $PythonExe = $python; $PythonArgs = @(); $script:errors = @()
        . ([scriptblock]::Create($code))
        $ErrorActionPreference = 'Stop'
        if ($leg -eq 'without the PATH refresh') {
            Check ($script:errors -contains 'pipx install failed') "$leg : control: the old block reports a failure"
        } else {
            Check (Have pipx) "$leg : pipx is found"
            Check ($script:errors.Count -eq 0) "$leg : no error reported"
        }
    }
} finally {
    [Environment]::SetEnvironmentVariable('Path', $savedMachinePath, 'Machine')
    [Environment]::SetEnvironmentVariable('Path', $savedUserPath, 'User')
    $env:Path = $savedPath
    $env:PYTHONUSERBASE = $savedUserBase
    $env:PIP_IGNORE_INSTALLED = $savedIgnore
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
if ($failures -gt 0) { Write-Host "FAIL: test_bootstrap_ps1_pipx_path ($failures failure(s))"; exit 1 }
Write-Host 'PASS: test_bootstrap_ps1_pipx_path'
exit 0
