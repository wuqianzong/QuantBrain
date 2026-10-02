# Register the QuantBrain health check on Windows (native install, no WSL).
# Run in an elevated PowerShell from the repository:
#   powershell -ExecutionPolicy Bypass -File ops\windows\install-health-task.ps1
#   (Telegram settings are read from .env.live; -WebhookUrl adds an extra channel)
#   powershell -ExecutionPolicy Bypass -File ops\windows\install-health-task.ps1 -Remove
#
# Every 2 minutes it checks both consoles and alerts when one is unreachable,
# restarts, or has new entries switched on or off. Alerts contain no account
# IDs, balances or credentials. Alerts go to the Telegram bot configured in
# .env.live (QB_NOTIFY_TELEGRAM_BOT_TOKEN and QB_NOTIFY_TELEGRAM_CHAT_ID), and to
# -WebhookUrl if given. Without either, they only go to the task's output.
param(
    [string]$WebhookUrl = "",
    [string]$Python = "",
    [switch]$Remove
)
$ErrorActionPreference = "Stop"
$TaskName = "QuantBrain Health Check"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script in an elevated (Administrator) PowerShell."
}
if ($Remove) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host "Task '$TaskName' removed."
    exit 0
}

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
if (-not $Python) {
    $Python = (cmd.exe /v:on /c "call `"$PSScriptRoot\find-python.cmd`" >nul && echo !QB_PYTHON!").Trim()
}
if (-not $Python -or -not (Test-Path $Python)) { throw "Python not found. Pass -Python C:\path\to\python.exe" }

# The health check reads its settings from environment variables. A small
# wrapper keeps them out of the task definition's command line.
$Wrapper = Join-Path $ProjectDir "logs\run-health-check.cmd"
New-Item -ItemType Directory -Force -Path (Join-Path $ProjectDir "logs") | Out-Null
@"
@echo off
set "QB_HEALTH_INSTANCES=demo:8765,live:8766"
set "QB_HEALTH_STATE=$ProjectDir\logs\health_state.json"
set "QB_HEALTH_LOCK_FILES=demo=$ProjectDir\logs\control_console.lock,live=$ProjectDir\runtime\live\control_console.lock"
set "QB_ALERT_WEBHOOK_URL=$WebhookUrl"
set "QB_HEALTH_ENV_FILE=$ProjectDir\.env.live"
"$Python" -X utf8 "$ProjectDir\ops\linux\quantbrain_health.py" >> "$ProjectDir\logs\health_check.log" 2>&1
"@ | Set-Content -Path $Wrapper -Encoding ASCII

$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Windows password for the account that runs QuantBrain"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$Wrapper`"" -WorkingDirectory $ProjectDir
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 2)
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force | Out-Null
Write-Host "Task '$TaskName' registered. Output: logs\health_check.log"
Write-Host "In Task Scheduler, confirm the trigger repeats every 2 minutes 'Indefinitely'."
