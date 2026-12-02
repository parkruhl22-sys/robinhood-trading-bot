# Dot-sourced by the scheduled scripts. Puts the repo's .venv first on PATH, so `python`
# (in these scripts and in the trade-run skill's Bash calls) has the bot's packages, and
# finds the Claude Code CLI even when Task Scheduler starts with a short PATH.
$Venv = Join-Path (Split-Path -Parent $PSScriptRoot) ".venv\Scripts"
if (-not (Test-Path (Join-Path $Venv "python.exe"))) {
    Write-Error "No .venv in the repo. Run: py -m venv .venv; .venv\Scripts\python -m pip install -r requirements.txt"
    exit 1
}
$env:Path = "$Venv;$env:Path"
$Claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
if (-not $Claude) { $Claude = Join-Path $env:USERPROFILE ".local\bin\claude.exe" }
