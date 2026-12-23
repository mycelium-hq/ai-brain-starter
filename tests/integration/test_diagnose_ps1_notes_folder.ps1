# diagnose.ps1 checks the person's notes folder, never just the folder the terminal is in
# (tickets#8975). Its Mac and Linux twin is test_bootstrap_final_check_notes_folder.sh.
$ErrorActionPreference = "Stop"
if ($env:OS -ne "Windows_NT") { Write-Host "SKIPPED: needs Windows"; exit 0 }

$diagnose = (Resolve-Path (Join-Path $PSScriptRoot "..\..\scripts\diagnose.ps1")).Path
$tmp = Join-Path $env:TEMP ("notes-folder-" + [guid]::NewGuid().ToString("N"))
$env:VAULT_PATH = ""; $env:VAULT_ROOT = ""
$script:failed = 0
function Check($ok, $what) { if ($ok) { Write-Host "  ok   $what" } else { Write-Host "  FAIL $what"; Write-Host $script:out; $script:failed++ } }
function New-StudentHome($name) {
    $h = Join-Path $tmp $name
    New-Item -ItemType Directory -Force -Path (Join-Path $h ".claude\skills") | Out-Null
    $env:USERPROFILE = $h; $env:HOME = $h; $h
}
function Run-Diagnose($from) {
    # A window of its own, so exit codes and encodings are a person's.
    $log = Join-Path $tmp "out.txt"; Push-Location $from
    $ErrorActionPreference = "Continue"
    & powershell -NoProfile -ExecutionPolicy Bypass -Command "& '$diagnose' *> '$log'; exit `$LASTEXITCODE"
    $script:rc = $LASTEXITCODE; $ErrorActionPreference = "Stop"; Pop-Location
    $script:out = Get-Content -LiteralPath $log -Raw
}

$h = New-StudentHome "new"
Run-Diagnose $h
Check (($script:rc -eq 3) -and ($script:out -like "*Nothing to check yet*") -and ($script:out -notlike "*FAIL*")) "a new computer has nothing to check, and nothing is called broken"

$own = Join-Path $h "Documents\My Notes"
New-Item -ItemType Directory -Force -Path (Join-Path $own ".obsidian") | Out-Null
Run-Diagnose $own
Check (($script:rc -eq 3) -and ($script:out -notlike "*FAIL*")) "their own Obsidian notes are not taken for a broken setup"

$h = New-StudentHome "Jos$([char]0xE9) Mu$([char]0xF1)oz"
$notes = Join-Path $h "Documents\My Brain"
$meta = Join-Path $notes "$([char]0x2699)$([char]0xFE0F) Meta"
New-Item -ItemType Directory -Force -Path (Join-Path $meta "scripts") | Out-Null
[IO.File]::WriteAllText((Join-Path $h ".claude\.ai-brain-starter-vault"), "$notes`n", (New-Object Text.UTF8Encoding $false))
Run-Diagnose $h
Check ($script:out -like "*Vault: *Mu$([char]0xF1)oz*My Brain*Meta/ folder present*") "from the home folder it checks the notes folder, accents in the path included"

Rename-Item -LiteralPath $meta "Meta"
Run-Diagnose $h
Check ($script:out -like "*My Brain*Meta/ folder present*") "a Meta folder without the emoji counts too"

$other = Join-Path $h "Documents\Other"
New-Item -ItemType Directory -Force -Path (Join-Path $other "Meta\scripts") | Out-Null
Remove-Item -Recurse -Force $notes
Run-Diagnose $h
Check (($script:out -like "*The notes folder you set up is not there: *My Brain*") -and ($script:out -like "*Vault: *Other*")) "a notes folder that is gone is named before another one is checked"

Remove-Item -Recurse -Force $other
Run-Diagnose $h
Check (($script:rc -eq 1) -and ($script:out -like "*Your notes folder is not there: *My Brain*")) "a notes folder that is gone is reported by its name"

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
if ($script:failed) { Write-Host "$($script:failed) check(s) failed"; exit 1 }
Write-Host "PASS: test_diagnose_ps1_notes_folder"
exit 0
