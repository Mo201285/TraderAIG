# Registers TAIG-Host-Relaunch: every 5 minutes, run the Host relaunch check.
#
# REVIEW ONLY -- do NOT run until the user approves activation. Creating the
# task is an activation step, separate from merging the code.
#
# Design (see scripts/host_relaunch_check.py): the checker asks whether a
# live Host holds the lock and starts TAIG-Host-Start only when none does.
# The task itself is deliberately dumb: it runs the checker, the checker
# decides. The lock is the ultimate guard -- a second Host refuses when
# the holder is a live Host -- so even a spurious start is harmless.
#
# Principal mirrors TAIG-Host-Start (Interactive, no password prompt) and
# the action uses the system Python, like the Host itself.
#
# RepetitionDuration is 3650 days (~10 years): the scheduler needs a finite
# duration, so the task must be re-created (or its duration extended) after
# that. The first run happens immediately at registration.
#
# Alternative considered: an unconditional `schtasks /Run /TN TAIG-Host-Start`
# every 5 minutes, relying on the lock to refuse duplicates. Rejected: it
# would spawn a short-lived Python process every 5 minutes forever and log
# a lock refusal each time; the checker-first design starts nothing when a
# Host is alive and only acts when supervision is actually down.

$ErrorActionPreference = "Stop"

$TaskName = "TAIG-Host-Relaunch"
$Python = "C:\Program Files\Python311\python.exe"
$Script = "C:\projac\TraderAIG\scripts\host_relaunch_check.py"

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Write-Host "TAIG-Host-Relaunch already exists; refusing to overwrite."
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $Python -Argument "`"$Script`""
$Trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
    -RepetitionInterval (New-TimeSpan -Minutes 5) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$Principal = New-ScheduledTaskPrincipal -UserId "Administrator" `
    -LogonType Interactive -RunLevel Highest
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger `
    -Principal $Principal -Settings $Settings `
    -Description "TraderAIG: relaunch the Host when it is not running (bounds the supervision gap to minutes)."
Write-Host "TAIG-Host-Relaunch registered: checker every 5 minutes."
