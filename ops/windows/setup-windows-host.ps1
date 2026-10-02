# Prepare a Windows PC to host QuantBrain in WSL2. Run in an elevated PowerShell:
#   powershell -ExecutionPolicy Bypass -File setup-windows-host.ps1 -Distro Ubuntu-24.04
#
# 1. Never sleep or hibernate on mains power.
# 2. Install and start the OpenSSH server (for the SSH tunnel to the consoles).
# 3. Register a scheduled task that starts the WSL distro at boot, without a
#    logged-in user, and keeps it running. systemd inside WSL then starts the
#    QuantBrain services.
param([string]$Distro = "Ubuntu-24.04")
$ErrorActionPreference = "Stop"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this script in an elevated (Administrator) PowerShell."
}

Write-Host "== power: never sleep or hibernate on AC power"
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 30

Write-Host "== OpenSSH server"
$cap = Get-WindowsCapability -Online | Where-Object Name -like "OpenSSH.Server*"
if ($cap.State -ne "Installed") { Add-WindowsCapability -Online -Name $cap.Name | Out-Null }
Set-Service -Name sshd -StartupType Automatic
Start-Service sshd
Write-Host "sshd running. Add your Mac's public key to the authorized_keys file (see the runbook), then disable password login."

Write-Host "== WSL autostart task for distro '$Distro'"
if (-not ((wsl.exe -l -q) -replace "`0", "" | Where-Object { $_.Trim() -eq $Distro })) {
    throw "WSL distro '$Distro' not found. Install it first: wsl --install -d $Distro"
}
$cred = Get-Credential -UserName "$env:USERDOMAIN\$env:USERNAME" -Message "Windows password for the account that owns the WSL distro (stored by Task Scheduler)"
$action = New-ScheduledTaskAction -Execute "wsl.exe" -Argument "-d $Distro --exec /bin/sleep infinity"
$trigger = New-ScheduledTaskTrigger -AtStartup
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName "QuantBrain WSL" -Action $action -Trigger $trigger -Settings $settings `
    -User $cred.UserName -Password $cred.GetNetworkCredential().Password -RunLevel Highest -Force | Out-Null
Write-Host "Task 'QuantBrain WSL' registered. Reboot the PC and confirm the services start without logging in (see the runbook)."
