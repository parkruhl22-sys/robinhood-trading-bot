# Windows Task Scheduler entry point.  Usage: run_trade.ps1 -Kind open|close
# Runs Claude Code headless (hooks ON - never --bare), saves its JSON output (with
# total_cost_usd) to logs\, and records the cost into the run's run.json.
param([Parameter(Mandatory=$true)][ValidateSet("open","close")][string]$Kind)
$ErrorActionPreference = "Continue"
$Repo = Split-Path -Parent $PSScriptRoot
Set-Location $Repo
. (Join-Path $PSScriptRoot "env.ps1")
$ts = Get-Date -Format "yyyyMMdd-HHmmss"
$out = Join-Path $Repo "logs\claude-$Kind-$ts.json"
# RH_ACCOUNT_NUMBER and TRADING_WEBHOOK_URL must be set as user environment variables.
& $Claude -p "/trade-run $Kind" --output-format json --max-turns 60 2>&1 | Out-File -Encoding utf8 $out
& python -m src.run record-cost $out
