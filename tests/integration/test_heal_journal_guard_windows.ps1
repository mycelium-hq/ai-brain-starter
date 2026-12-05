# test_heal_journal_guard_windows.ps1 - runs heal-journal-guard.py's WINDOWS repair
# path for real (mycelium-hq/tickets#77).
#
# repair_preflight() launches sync-vault-scripts.ps1 through pwsh or powershell on
# Windows. tests/integration/test_heal_journal_guard.sh covers the POSIX leg only, so
# the Windows leg had never run anywhere. This suite runs it on a real Windows box
# (windows-install.yml) against a temp home and a temp vault:
#
#   1. pwsh, "<gear> Meta" vault, Restricted policy -> journal-preflight.py lands
#   2. Windows PowerShell 5.1 only (pwsh off PATH), plain "Meta" vault -> lands
#   3. MUTATION: drop -Vault (and the VAULT_ROOT export) -> does NOT land
#      (with its control 3a: -Vault alone does land)
#   4. MUTATION: no -ExecutionPolicy Bypass under Restricted -> does NOT land
#   5. NEGATIVE: no PowerShell at all -> exit 0, nothing lands, and the hook says
#      "auto-repair could not complete" instead of claiming a repair
#
# 3b and 4 run a copy of the healer with the fix undone, so this suite proves on
# every run that it would go red if the launch shape regressed.
#
# Restricted is the default policy of Windows PowerShell 5.1 on a client PC (a
# student laptop); the runner's own policy is looser, so we set it per process
# with PSExecutionPolicyPreference.
#
# Windows PowerShell 5.1 compatible. ASCII only (the gear emoji is built from code
# points). Exit 0 = all pass.

$ErrorActionPreference = "Stop"

$Repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$Heal = Join-Path $Repo "scripts\heal-journal-guard.py"
$Guard = Join-Path $Repo "hooks\warn-journal-saved-without-context.py"
$Preflight = "journal-preflight.py"
$Gear = [string][char]0x2699 + [string][char]0xFE0F

$script:Pass = 0
$script:Fail = 0
function Ok($m)  { $script:Pass++; Write-Host "  ok   $m" }
function Bad($m) { $script:Fail++; Write-Host "  FAIL $m"; Write-Host "::error::heal-journal-guard Windows: $m" }

$PyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PyCmd) { Write-Host "::error::no python on PATH"; exit 1 }
$PyExe = $PyCmd.Source
$PyDir = Split-Path -Parent $PyExe
$PwshCmd = Get-Command pwsh -ErrorAction SilentlyContinue
$PsCmd = Get-Command powershell -ErrorAction SilentlyContinue
if (-not $PwshCmd -or -not $PsCmd) {
    # Premise check: case 1 needs pwsh and case 2 needs Windows PowerShell 5.1.
    Write-Host "::error::runner must have both pwsh and powershell (pwsh=$($PwshCmd -ne $null) powershell=$($PsCmd -ne $null))"
    exit 1
}
$PsDir = Split-Path -Parent $PsCmd.Source
# Sealed-PATH premises: python's folder holds no PowerShell at all (cases 2, 4, 5),
# and Windows PowerShell's folder holds no pwsh (so case 2 really runs 5.1).
if ((Test-Path (Join-Path $PyDir "pwsh.exe")) -or (Test-Path (Join-Path $PyDir "powershell.exe"))) {
    Write-Host "::error::python's folder also holds a PowerShell; the sealed-PATH cases would be vacuous"
    exit 1
}
if (Test-Path (Join-Path $PsDir "pwsh.exe")) {
    Write-Host "::error::Windows PowerShell's folder also holds pwsh; case 2 would not test 5.1"
    exit 1
}

$Root = Join-Path ([IO.Path]::GetTempPath()) ("heal-win-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force -Path $Root | Out-Null

function New-Case([string]$Name, [string]$MetaName) {
    $home_ = Join-Path $Root "$Name\home"
    $vault = Join-Path $Root "$Name\my vault"
    New-Item -ItemType Directory -Force -Path (Join-Path $home_ ".claude") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $vault "$MetaName\scripts") | Out-Null
    return @{ Home = $home_; Vault = $vault; Dest = (Join-Path $vault "$MetaName\scripts\$Preflight") }
}

# Runs python with a temporary PATH / env, restores everything after.
function Invoke-Py([string]$PathValue, [hashtable]$Vars, [string[]]$PyArgs, [string]$StdIn = "") {
    $saved = @{}
    $keys = @("PATH") + @($Vars.Keys)
    foreach ($k in $keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process") }
    $prevLoc = Get-Location
    # Continue, not Stop: under Stop, Windows PowerShell 5.1 turns any native stderr
    # line into a terminating error (the windows-install.yml Bug 1 class).
    $ErrorActionPreference = "Continue"
    try {
        $env:PATH = $PathValue
        foreach ($k in $Vars.Keys) { [Environment]::SetEnvironmentVariable($k, $Vars[$k], "Process") }
        # A neutral cwd: Python's shutil.which also looks in the current folder.
        Set-Location $Root
        if ($StdIn) { $out = ($StdIn | & $PyExe @PyArgs 2>&1) } else { $out = (& $PyExe @PyArgs 2>&1) }
        return @{ Code = $LASTEXITCODE; Out = ($out | Out-String) }
    } finally {
        Set-Location $prevLoc
        foreach ($k in $keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], "Process") }
    }
}

function Case-Env($c, [bool]$Restricted) {
    $e = @{ USERPROFILE = $c.Home; HOME = $c.Home; VAULT_ROOT = $null; HEAL_JOURNAL_GUARD_NO_COOLDOWN = "1" }
    if ($Restricted) { $e["PSExecutionPolicyPreference"] = "Restricted" } else { $e["PSExecutionPolicyPreference"] = $null }
    return $e
}

function HealNow($c, [string]$HealScript, [string]$PathValue, [bool]$Restricted) {
    $settings = Join-Path $c.Home ".claude\settings.json"
    Set-Content -LiteralPath $settings -Value '{"hooks": {}}' -Encoding ASCII
    return Invoke-Py $PathValue (Case-Env $c $Restricted) @($HealScript, "--heal-now",
        "--settings", $settings, "--clone", $Repo, "--vault", $c.Vault)
}

$FullPath = $env:PATH
$PsOnlyPath = "$PyDir;$PsDir"   # Windows PowerShell 5.1, no pwsh
$NoPsPath = "$PyDir"            # no PowerShell at all

Write-Host "=== 1. pwsh, '<gear> Meta' vault, Restricted policy ==="
$c1 = New-Case "c1" "$Gear Meta"
$r = HealNow $c1 $Heal $FullPath $true
if ($r.Code -eq 0) { Ok "exit 0" } else { Bad "case 1 exit $($r.Code): $($r.Out)" }
if (Test-Path -LiteralPath $c1.Dest) { Ok "journal-preflight.py landed in '<gear> Meta\scripts'" }
else { Bad "case 1: preflight did not land in the gear-Meta vault. Output: $($r.Out)" }

Write-Host "=== 2. Windows PowerShell 5.1 only, plain 'Meta' vault, Restricted policy ==="
$c2 = New-Case "c2" "Meta"
$r = HealNow $c2 $Heal $PsOnlyPath $true
if ($r.Code -eq 0) { Ok "exit 0" } else { Bad "case 2 exit $($r.Code): $($r.Out)" }
if (Test-Path -LiteralPath $c2.Dest) { Ok "journal-preflight.py landed in 'Meta\scripts' via powershell.exe" }
else { Bad "case 2: preflight did not land through Windows PowerShell 5.1. Output: $($r.Out)" }

# A copy of the healer with some text swapped. Fails the suite if an edit did not
# apply, so a renamed line can never turn a mutation control into a silent pass.
function Mutant([string]$Name, [object[]]$Pairs) {
    $src = Get-Content -LiteralPath $Heal -Raw -Encoding UTF8
    foreach ($pair in $Pairs) {
        if (-not $src.Contains($pair[0])) { Bad "mutation '$Name': text not found in healer: $($pair[0])"; return $null }
        $src = $src.Replace($pair[0], $pair[1])
    }
    $dir = Join-Path $Root "mut-$Name\scripts"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $dest = Join-Path $dir "heal-journal-guard.py"
    [IO.File]::WriteAllText($dest, $src, (New-Object Text.UTF8Encoding $false))
    return $dest
}

# The healer ALSO exports VAULT_ROOT to the .ps1, so it reaches the vault two ways.
# Both copies below drop that export, so -Vault is the only way the vault reaches
# the script (the temp settings.json holds no vault hook either).
$NoEnv = @(, @('env["VAULT_ROOT"] = vault', 'pass'))

Write-Host "=== 3a. CONTROL: right flags, no VAULT_ROOT export -> -Vault alone repairs ==="
$m3a = Mutant "noenv" $NoEnv
if ($m3a) {
    $c3a = New-Case "c3a" "Meta"
    $r = HealNow $c3a $m3a $FullPath $false
    if (Test-Path -LiteralPath $c3a.Dest) { Ok "-Vault alone lands the preflight" }
    else { Bad "case 3a: -Vault alone did not repair; case 3b would be vacuous. Output: $($r.Out)" }
}

# Case 3b used to flip the flags to bash-style --quiet / --vault. On the real
# runner pwsh still ran the repair with those (it binds --vault to -Vault), so that
# shape is not a regression. The break that matters is the vault not reaching the
# script at all, so 3b drops -Vault: with 3a, it proves -Vault is what delivers it.
Write-Host "=== 3b. MUTATION: no -Vault and no VAULT_ROOT export must NOT repair ==="
$m3b = Mutant "novault" ($NoEnv + @(, @('cmd += ["-Vault", vault]', 'pass')))
if ($m3b) {
    $c3b = New-Case "c3b" "Meta"
    $r = HealNow $c3b $m3b $FullPath $false
    if ($r.Code -eq 0) { Ok "mutant still exits 0 (fail-open)" } else { Bad "case 3b exit $($r.Code)" }
    if (-not (Test-Path -LiteralPath $c3b.Dest)) { Ok "without -Vault nothing lands (this suite sees the vault go missing)" }
    else { Bad "case 3b: repaired with no -Vault and no VAULT_ROOT; 3a does not prove -Vault is used" }
}

Write-Host "=== 4. MUTATION: no -ExecutionPolicy Bypass under Restricted must NOT repair ==="
$m4 = Mutant "nobypass" @(, @('"-ExecutionPolicy", "Bypass",', ''))
if ($m4) {
    $c4 = New-Case "c4" "Meta"
    $r = HealNow $c4 $m4 $PsOnlyPath $true
    if ($r.Code -eq 0) { Ok "mutant still exits 0 (fail-open)" } else { Bad "case 4 exit $($r.Code)" }
    if (-not (Test-Path -LiteralPath $c4.Dest)) { Ok "without Bypass a Restricted PC is not repaired (the Bypass fix is load-bearing)" }
    else { Bad "case 4: repaired without Bypass under Restricted; the policy premise is not being tested" }
}

Write-Host "=== 5. NEGATIVE: no PowerShell resolvable ==="
$c5 = New-Case "c5" "Meta"
# Guard registered under both matchers, so the ONLY gap is the missing preflight.
$cmd = "python `"$Guard`""
$healthy = @{ hooks = @{ PreToolUse = @(
    @{ matcher = "Bash"; hooks = @(@{ type = "command"; command = $cmd }) },
    @{ matcher = "Write|Edit|MultiEdit"; hooks = @(@{ type = "command"; command = $cmd }) }
) } } | ConvertTo-Json -Depth 8
[IO.File]::WriteAllText((Join-Path $c5.Home ".claude\settings.json"), $healthy, (New-Object Text.UTF8Encoding $false))
$e5 = Case-Env $c5 $false
$e5["VAULT_ROOT"] = $c5.Vault
$r = Invoke-Py $NoPsPath $e5 @($Heal) "{}"
if ($r.Code -eq 0) { Ok "exit 0 with no PowerShell" } else { Bad "case 5 exit $($r.Code): $($r.Out)" }
if (-not (Test-Path -LiteralPath $c5.Dest)) { Ok "nothing landed (no false repair)" } else { Bad "case 5: preflight appeared with no PowerShell?" }
if ($r.Out -match "auto-repair could not complete") { Ok "says 'auto-repair could not complete'" }
else { Bad "case 5: expected the 'could not complete' line, got: $($r.Out)" }

try { Remove-Item -LiteralPath $Root -Recurse -Force -ErrorAction SilentlyContinue } catch { }

Write-Host ""
Write-Host "=== summary: $($script:Pass) passed, $($script:Fail) failed ==="
if ($script:Fail -gt 0) { exit 1 }
exit 0
