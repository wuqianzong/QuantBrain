# Run the QuantBrain console natively on Windows 24/7, without WSL.
# Run in an elevated (Administrator) PowerShell from the repository:
#   powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance demo
#   powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance live
#   powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance demo -Remove
#
# 1. Never sleep or hibernate on mains power.
# 2. Register a scheduled task per instance that starts the console at boot,
#    without a logged-in user. The console restarts itself after a crash
#    (--supervise), and the task re-checks every 5 minutes in case the whole
#    process died. Only one copy can ever run: the task ignores new starts while
#    one is running, and the console's instance lock refuses a second process.
param(
    [Parameter(Mandatory = $true)][ValidateSet("demo", "live")][string]$Instance,
    [string]$Python = "",
    [switch]$Remove
)
$ErrorActionPreference = "Stop"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script in an elevated (Administrator) PowerShell."
}

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$TaskName = "QuantBrain " + (Get-Culture).TextInfo.ToTitleCase($Instance) + " Console"

if ($Remove) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Task '$TaskName' stopped and removed."
    } else {
        Write-Host "Task '$TaskName' is not installed."
    }
    exit 0
}

$EnvFiles = if ($Instance -eq "live") { @(".env.live") } else { @(".env.demo", ".env") }
if (-not ($EnvFiles | Where-Object { Test-Path (Join-Path $ProjectDir $_) })) {
    throw "Missing $($EnvFiles -join ' or ') in $ProjectDir. Create it before installing the task."
}

if (-not $Python) {
    $Python = (cmd.exe /v:on /c "call `"$PSScriptRoot\find-python.cmd`" >nul && echo !QB_PYTHON!").Trim()
}
if (-not $Python -or -not (Test-Path $Python)) {
    throw "Python not found. Pass -Python C:\path\to\python.exe (see docs\operations\windows-native-deployment.md)."
}
Write-Host "== Python: $Python"
& $Python -c "import certifi, numpy, pandas, quantbrain.services.control_console" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "That Python cannot import QuantBrain. Run: `"$Python`" -m pip install -e `"$ProjectDir`""
}

Write-Host "== power: never sleep or hibernate on AC power"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0

Write-Host "== scheduled task '$TaskName'"
$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" `
    -Message "Windows password for the account that runs QuantBrain (stored by Task Scheduler so the console starts without anyone logged in)"
$action = New-ScheduledTaskAction -Execute $Python `
    -Argument "-X utf8 -m quantbrain.services.console_launcher $Instance --supervise --no-browser" `
    -WorkingDirectory $ProjectDir
$atStartup = New-ScheduledTaskTrigger -AtStartup
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger @($atStartup, $watchdog) -Settings $settings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Limited -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName

$Port = if ($Instance -eq "live") { 8766 } else { 8765 }
Write-Host "Task '$TaskName' registered and started. Open http://127.0.0.1:$Port (default port) in a browser on this PC."
Write-Host "Pause:   Disable-ScheduledTask -TaskName '$TaskName'; Stop-ScheduledTask -TaskName '$TaskName'"
Write-Host "Resume:  Enable-ScheduledTask -TaskName '$TaskName'; Start-ScheduledTask -TaskName '$TaskName'"
Write-Host "Remove:  powershell -ExecutionPolicy Bypass -File ops\windows\install-console-autostart.ps1 -Instance $Instance -Remove"
