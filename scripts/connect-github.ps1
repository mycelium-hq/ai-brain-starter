# connect-github.ps1: connect the student's GitHub account with no typing in a terminal (Windows).
#
#   powershell -ExecutionPolicy Bypass -File connect-github.ps1            start, then wait
#   powershell -ExecutionPolicy Bypass -File connect-github.ps1 start      install gh if missing, get a
#                                                                          one-time code, copy it, open
#                                                                          the sign-in page, return
#   powershell -ExecutionPolicy Bypass -File connect-github.ps1 wait       wait for the sign-in, say
#                                                                          which account is connected
#   powershell -ExecutionPolicy Bypass -File connect-github.ps1 status     say which account, change nothing
#   powershell -ExecutionPolicy Bypass -File connect-github.ps1 switch     connect a different account
#
#   -Lang en|es   language of the messages (default: from the Windows display language)
#
# Same flow as connect-github.sh: gh runs hidden in the background with the --web
# device flow (no questions, no Enter), and this script copies the code and opens
# the page itself. Refs mycelium-hq/tickets#8444.

# exit-contract: NOT-A-CHECKER -- connects GitHub; exit codes: 0 connected or code shown, 1 failed, 4 still waiting

param(
    [Parameter(Position = 0)]
    [ValidateSet("all", "start", "wait", "status", "switch")]
    [string]$Action = "all",
    [string]$Lang = ""
)

$ErrorActionPreference = "Continue"

if (-not $Lang) {
    if ((Get-UICulture).TwoLetterISOLanguageName -eq "es") { $Lang = "es" } else { $Lang = "en" }
}

$StateDir = $env:CONNECT_GITHUB_STATE_DIR
if (-not $StateDir) { $StateDir = Join-Path $env:LOCALAPPDATA "ai-brain-starter\connect-github" }
$WaitSeconds = 540
if ($env:CONNECT_GITHUB_WAIT_SECONDS) { $WaitSeconds = [int]$env:CONNECT_GITHUB_WAIT_SECONDS }
$DeviceUrl = "https://github.com/login/device"
$PidFile = Join-Path $StateDir "pid"
$ErrLog = Join-Path $StateDir "err.log"
$OutLog = Join-Path $StateDir "out.log"

# Write-Host, not Write-Output: the functions below return an exit code, and
# anything written to the output stream would be returned along with it.
function Say([string]$En, [string]$Es) {
    if ($Lang -eq "es") { Write-Host $Es } else { Write-Host $En }
}

function Have([string]$Name) { return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

# A token in the environment overrides any sign-in and makes `gh auth login`
# refuse, so the student's own browser sign-in is what counts here.
foreach ($v in @("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")) {
    Remove-Item -Path "Env:$v" -ErrorAction SilentlyContinue
}

function Get-ConnectedLogin {
    # The active github.com account, or "" when none is signed in. Native stderr
    # becomes error records in Windows PowerShell 5.1, so turn every line into text.
    $lines = & gh auth status --hostname github.com --active 2>&1 | ForEach-Object { "$_" }
    if (($lines -join "`n") -match "unknown flag") {
        $lines = & gh auth status --hostname github.com 2>&1 | ForEach-Object { "$_" }
    }
    foreach ($l in $lines) {
        if ($l -match "Logged in to github\.com account ([A-Za-z0-9-]+)") { return $Matches[1] }
    }
    return ""
}

function Install-Gh {
    if (Have gh) { return $true }
    Say "Installing the GitHub app for the Terminal (gh). This takes a minute." `
        "Instalando la app de GitHub para la Terminal (gh). Toma un minuto."
    if (Have winget) {
        winget install -e --id GitHub.cli --accept-source-agreements --accept-package-agreements *> $null
        $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
    }
    if (-not (Have gh)) {
        Say "Could not install gh by itself. Install it from https://cli.github.com, then run this step again." `
            "No se pudo instalar gh sola. Instálala desde https://cli.github.com y vuelve a correr este paso."
        return $false
    }
    return $true
}

function Test-Running($Id) {
    if (-not $Id) { return $false }
    return [bool](Get-Process -Id $Id -ErrorAction SilentlyContinue)
}

function Report-Connected([string]$Login) {
    # Let plain `git push` use this sign-in too, so publishing needs no password.
    & gh auth setup-git --hostname github.com *> $null
    Say "Connected: your Claude now uses the GitHub account `"$Login`"." `
        "Conectado: tu Claude ahora usa la cuenta de GitHub `"$Login`"."
    Say "If that is not your account, ask Claude to connect GitHub again with `"switch`"." `
        "Si esa no es tu cuenta, pídele a Claude que conecte GitHub otra vez con `"switch`"."
}

function Do-Status {
    if (-not (Have gh)) {
        Say "GitHub is not connected yet (gh is not installed)." "GitHub todavía no está conectado (gh no está instalada)."
        return 1
    }
    $login = Get-ConnectedLogin
    if ($login) { Say "Connected to GitHub as `"$login`"." "Conectado a GitHub como `"$login`"."; return 0 }
    Say "GitHub is not connected yet." "GitHub todavía no está conectado."
    return 1
}

function Do-Start([bool]$Force) {
    if (-not (Install-Gh)) { return 1 }
    if (-not $Force) {
        $login = Get-ConnectedLogin
        if ($login) { Report-Connected $login; return 3 }
    }

    New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
    if (Test-Path $PidFile) {
        $old = Get-Content $PidFile -ErrorAction SilentlyContinue
        $proc = $null
        if ($old) { $proc = Get-Process -Id $old -ErrorAction SilentlyContinue }
        # Only our own earlier sign-in (cmd running gh), never a process that reused the id.
        if ($proc -and $proc.ProcessName -eq "cmd") { & taskkill /T /F /PID $old *> $null }
    }
    Remove-Item $PidFile, $ErrLog, $OutLog -ErrorAction SilentlyContinue

    # No questions, no Enter: --web asks GitHub for a device code, then waits
    # hidden in the background until the student approves it in the browser.
    # Start-Process WITHOUT -RedirectStandard*: with them, Windows PowerShell 5.1
    # lets gh inherit this script's output pipe, and whoever called `start` (Claude)
    # would wait on that pipe until the sign-in ends. Here cmd.exe does the
    # redirecting, and the process starts through the shell with no inherited
    # handles, so `start` returns at once. cmd lives exactly as long as gh does.
    $ghPath = (Get-Command gh).Source
    $cmdLine = "/d /s /c `"`"$ghPath`" auth login --web --hostname github.com --git-protocol https < nul > `"$OutLog`" 2> `"$ErrLog`"`""
    $p = Start-Process -FilePath "cmd.exe" -ArgumentList $cmdLine -PassThru -WindowStyle Hidden
    Set-Content -Path $PidFile -Value $p.Id

    $code = ""
    for ($i = 0; $i -lt 60; $i++) {
        $text = ((Get-Content $ErrLog -Raw -ErrorAction SilentlyContinue) + (Get-Content $OutLog -Raw -ErrorAction SilentlyContinue))
        if ($text -match "([A-Z0-9]{4}-[A-Z0-9]{4})") { $code = $Matches[1]; break }
        if (-not (Test-Running $p.Id)) { break }
        Start-Sleep -Milliseconds 500
    }
    if (-not $code) {
        Say "GitHub did not answer. Check the internet connection and try again." `
            "GitHub no respondió. Revisa la conexión a internet e inténtalo otra vez."
        return 1
    }

    $copied = $false
    try { Set-Clipboard -Value $code -ErrorAction Stop; $copied = $true } catch { $copied = $false }
    $opened = $false
    try { Start-Process $DeviceUrl -ErrorAction Stop; $opened = $true } catch { $opened = $false }

    Say "Your one-time code is: $code" "Tu código de un solo uso es: $code"
    if ($opened) {
        Say "1. A GitHub page just opened in your browser." "1. Se acaba de abrir una página de GitHub en tu navegador."
    } else {
        Say "1. Open this page in your browser: $DeviceUrl" "1. Abre esta página en tu navegador: $DeviceUrl"
    }
    if ($copied) {
        Say "2. The code is already copied: click the first box and paste it (Ctrl+V), then click Continue." `
            "2. El código ya está copiado: haz clic en la primera casilla y pégalo (Ctrl+V), luego haz clic en Continue."
    } else {
        Say "2. Type the code $code in the boxes, then click Continue." `
            "2. Escribe el código $code en las casillas y haz clic en Continue."
    }
    Say "3. Click the green Authorize button. When the page says you are all set, come back here." `
        "3. Haz clic en el botón verde Authorize. Cuando la página diga que todo está listo, vuelve aquí."
    Say "If the page shows a GitHub account that is not yours: click your picture at the top right, sign out, sign in with yours, and paste the code again." `
        "Si la página muestra una cuenta de GitHub que no es la tuya: haz clic en tu foto arriba a la derecha, cierra sesión, entra con la tuya y pega el código otra vez."
    return 0
}

function Do-Wait {
    $id = $null
    if (Test-Path $PidFile) { $id = Get-Content $PidFile -ErrorAction SilentlyContinue }
    $waited = 0
    while ((Test-Running $id) -and $waited -lt $WaitSeconds) { Start-Sleep -Seconds 2; $waited += 2 }
    if (Test-Running $id) {
        Say "Still waiting for you to approve the code on the GitHub page." `
            "Todavía esperando a que apruebes el código en la página de GitHub."
        return 4
    }
    $login = Get-ConnectedLogin
    if ($login) {
        Remove-Item $PidFile -ErrorAction SilentlyContinue
        Report-Connected $login
        return 0
    }
    $text = (Get-Content $ErrLog -Raw -ErrorAction SilentlyContinue)
    if ($text -match "expir") {
        Say "The code expired before it was approved. Run this step again for a new code." `
            "El código venció antes de aprobarlo. Corre este paso otra vez para un código nuevo."
    } else {
        Say "GitHub did not finish connecting. Run this step again for a new code." `
            "GitHub no terminó de conectarse. Corre este paso otra vez para un código nuevo."
    }
    return 1
}

switch ($Action) {
    "status" { exit (Do-Status) }
    "start"  { $rc = Do-Start $false; if ($rc -eq 3) { exit 0 }; exit $rc }
    "switch" { exit (Do-Start $true) }
    "wait"   { exit (Do-Wait) }
    "all" {
        $rc = Do-Start $false
        if ($rc -eq 3) { exit 0 }
        if ($rc -ne 0) { exit $rc }
        exit (Do-Wait)
    }
}
