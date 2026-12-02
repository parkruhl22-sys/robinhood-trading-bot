# Scheduled weekdays 10:15 ET: alerts the webhook if no open run was logged today.
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
. (Join-Path $PSScriptRoot "env.ps1")
& python -m src.notify deadman
