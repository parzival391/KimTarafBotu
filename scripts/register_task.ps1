$ErrorActionPreference = "Stop"

# Change these paths if your project is in a different folder
$ProjectPath = "C:\Users\pc\Desktop\KimTarafBotu"
$VenvActivate = ".\.venv\Scripts\Activate.ps1"
$Command = "cd $ProjectPath; $VenvActivate; python .\src\main_bot.py auto"

$Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -Command `"$Command`""
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

Register-ScheduledTask -TaskName "KimTarafBotu-Auto" -Action $Action -Trigger $Trigger -Settings $Settings -Description "24/7 Kim Tarafında Botu"

Write-Host "Scheduled task 'KimTarafBotu-Auto' registered. It will start on user logon."

