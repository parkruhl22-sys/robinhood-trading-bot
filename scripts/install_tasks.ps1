# Creates the three weekday Task Scheduler tasks from docs\task-scheduler.md and disables the
# old robinhood-agent tasks if present. Times are for a PC on Pacific time (9:45 / 15:30 / 10:15 ET).
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_tasks.ps1
$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot
if ((Get-TimeZone).Id -ne "Pacific Standard Time") { throw "PC is not on Pacific time; convert the times in this script first." }
$days = "Monday","Tuesday","Wednesday","Thursday","Friday"
$set = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RunOnlyIfNetworkAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
# Interactive = runs while you are signed in (a locked screen is fine). To run while signed out,
# open each task > General > "Run whether user is logged on or not" and enter your Windows password.
$who = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
$ps = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File"
$tasks = @(
  @{ Name = "TradingBot - Open run";  At = "6:45AM";  Args = "$ps `"$Repo\scripts\run_trade.ps1`" -Kind open" },
  @{ Name = "TradingBot - Close run"; At = "12:30PM"; Args = "$ps `"$Repo\scripts\run_trade.ps1`" -Kind close" },
  @{ Name = "TradingBot - Dead-man";  At = "7:15AM";  Args = "$ps `"$Repo\scripts\deadman.ps1`"" }
)
foreach ($t in $tasks) {
  $act = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $t.Args -WorkingDirectory $Repo
  $trg = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $t.At
  Register-ScheduledTask -TaskName $t.Name -Action $act -Trigger $trg -Settings $set -Principal $who `
    -Description "robinhood-trading-bot. See docs\task-scheduler.md" -Force | Out-Null
}
foreach ($old in "Robinhood Agent - open", "Robinhood Agent - close") {
  if (Get-ScheduledTask -TaskName $old -ErrorAction SilentlyContinue) { Disable-ScheduledTask -TaskName $old | Out-Null }
}
Get-ScheduledTask | Where-Object { $_.TaskName -match 'TradingBot|Robinhood Agent' } | ForEach-Object {
  "{0,-24} {1,-9} next run: {2}" -f $_.TaskName, $_.State, ($_ | Get-ScheduledTaskInfo).NextRunTime
}
