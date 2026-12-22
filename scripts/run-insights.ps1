# run-insights.ps1 - the weekly and monthly journal reports, without anybody there.
# exit-contract: NOT-A-CHECKER -- runs the insights skill for Task Scheduler
#
#   run-insights.ps1 -Install -At 09:00   every Monday, and on the 2nd of each month,
#                                         at 9 in the morning on this computer's clock.
#                                         Running it again changes the time.
#   run-insights.ps1 -Period weekly       one report now (Task Scheduler runs this)
#   run-insights.ps1 -Period monthly
#
# It lives in <vault>\<Meta>\scripts\ and finds the vault from there.
# macOS and Linux: run-insights.sh.
param(
    [string]$Period = "weekly",
    [switch]$Install,
    [string]$At = "09:00"
)
$LogFile = Join-Path $PSScriptRoot ".insights-cron.log"

if ($Install) {
    $time = [datetime]::MinValue
    if (-not [datetime]::TryParse($At, [ref]$time)) {
        Write-Output "The time looks like 09:00 or 18:30."
        exit 2
    }
    $start = $time.ToString("'2026-01-01T'HH':'mm':00'")
    $months = -join (1..12 | ForEach-Object {
        "<{0} />" -f [Globalization.CultureInfo]::InvariantCulture.DateTimeFormat.GetMonthName($_) })
    $jobs = @(
        @("AI Brain Weekly Insights", "weekly",
          "<ScheduleByWeek><DaysOfWeek><Monday /></DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>"),
        @("AI Brain Monthly Insights", "monthly",
          "<ScheduleByMonth><DaysOfMonth><Day>2</Day></DaysOfMonth><Months>$months</Months></ScheduleByMonth>"))
    foreach ($job in $jobs) {
        $arguments = [Security.SecurityElement]::Escape(
            "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -Period $($job[1])")
        # XML, because PowerShell has no trigger for a day of the month. A report
        # missed while the computer was off runs when it is back on.
        $xml = "<Task version=`"1.2`" xmlns=`"http://schemas.microsoft.com/windows/2004/02/mit/task`">" +
            "<Triggers><CalendarTrigger><StartBoundary>$start</StartBoundary>$($job[2])</CalendarTrigger></Triggers>" +
            "<Settings><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>" +
            "<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><StartWhenAvailable>true</StartWhenAvailable></Settings>" +
            "<Actions><Exec><Command>powershell.exe</Command><Arguments>$arguments</Arguments></Exec></Actions></Task>"
        try {
            Register-ScheduledTask -TaskName $job[0] -Xml $xml -Force -ErrorAction Stop | Out-Null
            $saved = (Get-ScheduledTask -TaskName $job[0] -ErrorAction Stop).Actions[0]
            if (-not $saved.Arguments.Contains($PSCommandPath)) { throw "the task does not run $PSCommandPath" }
            Get-Command $saved.Execute -ErrorAction Stop | Out-Null
        }
        catch { Write-Output "Could not save the schedule: $_"; exit 1 }
    }
    Write-Output ("Weekly report: Mondays at {0:t}. Monthly report: the 2nd at {0:t}." -f $time)
    exit 0
}

function Say([string]$Text) { Add-Content -LiteralPath $LogFile -Encoding UTF8 -Value "$(Get-Date): $Text" }

# The app's own copy (its folder changes with each version), then the terminal one.
$Claude = Get-ChildItem "$env:APPDATA\Claude\claude-code", "$env:LOCALAPPDATA\AnthropicClaude\claude-code" `
    -Recurse -Filter "claude.exe" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime | Select-Object -Last 1 -ExpandProperty FullName
if (-not $Claude) {
    $Claude = Get-Command claude -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source
}
if (-not $Claude) {
    Say "FAILED: Claude was not found on this computer"
    exit 1
}

Say "Starting $Period report..."
Set-Location -LiteralPath (Split-Path (Split-Path $PSScriptRoot))

& $Claude --print `
    --model sonnet `
    --allowedTools "Read,Write,Edit,Glob,Grep,Bash" `
    --permission-mode acceptEdits `
    "Run the /insights skill for a $Period report. Read the skill at ~/.claude/skills/insights/SKILL.md first, then follow its instructions exactly. Read all journal entries for the $Period calendar period and generate the full report. Save it to the correct folder. Then follow the headless mode of ~/.claude/skills/patterns/SKILL.md: nobody is here to say yes, so write what you would add as suggestions in 'Suggested rules.md' in the Meta folder, and never edit CLAUDE.md, a rules file or any other note. If you left suggestions, end the report with one line that says so." `
    2>&1 | ForEach-Object { "$_" } | Add-Content -LiteralPath $LogFile -Encoding UTF8
$code = $LASTEXITCODE

if ($code -eq 0) { Say "Finished $Period report" } else { Say "FAILED: $Period report (exit code $code)" }
exit $code
