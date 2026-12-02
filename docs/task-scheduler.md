# Windows Task Scheduler setup (do not create until Parker says go)

Times assume the PC is on **Pacific time**. ET and PT shift for daylight saving on the same
dates, so these local times stay correct all year. If the PC's zone is different, convert
9:45 / 15:30 / 10:15 ET to that zone.

| Task name | Trigger (weekly, Mon–Fri) | Action |
|---|---|---|
| `TradingBot - Open run` | 6:45 AM | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<REPO>\scripts\run_trade.ps1" -Kind open` |
| `TradingBot - Close run` | 12:30 PM | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<REPO>\scripts\run_trade.ps1" -Kind close` |
| `TradingBot - Dead-man` | 7:15 AM | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File "<REPO>\scripts\deadman.ps1"` |

"Start in" for every action: `<REPO>`.

## Settings for each task
**General tab**
- Run whether user is logged on or not (stores your Windows password)
- Do not tick "Do not store password" (Claude Code needs your user profile for its login)
- Configure for: Windows 10/11

**Triggers tab** (New… → Weekly → Mon, Tue, Wed, Thu, Fri, at the time above)
- Leave "Synchronize across time zones" unticked
- Enabled

**Conditions tab**
- Tick "Wake the computer to run this task"
- Untick "Start the task only if the computer is on AC power"
- Tick "Start only if the following network connection is available: Any connection"

**Settings tab**
- Allow task to be run on demand
- Tick "Run task as soon as possible after a scheduled start is missed"
- Tick "Stop the task if it runs longer than: 20 minutes"
- If the running task does not end when requested, force it to stop
- If the task is already running: **Do not start a new instance**

## Before the first scheduled run
1. Set user environment variables (System Properties → Environment Variables → User):
   `RH_ACCOUNT_NUMBER` = the bot's agentic Robinhood account number;
   `TRADING_WEBHOOK_URL` = your Slack or Discord webhook URL.
2. Create the venv in the repo: `py -m venv .venv`, then
   `.venv\Scripts\python -m pip install -r requirements.txt`. The scripts (`scripts\env.ps1`)
   put `.venv\Scripts` first on PATH, and the hooks call `.venv\Scripts\python.exe` directly.
   If the venv is missing, the order guard exits 2, so every order is blocked (fails closed).
   `claude` is found on PATH or at `%USERPROFILE%\.local\bin\claude.exe`.
3. Make sure the Robinhood MCP is available to Claude Code on this PC
   (`claude mcp list` from the repo folder should show Robinhood). The claude.ai connector shows
   up as `mcp__claude_ai_Robinhood__*`; settings, hooks and the guard accept that prefix and
   the plain `mcp__Robinhood__*` one.
4. Open `claude` once in the repo folder and accept "trust this folder". Until then headless
   runs ignore the project's allow rules and every Robinhood read is denied.
5. Test once by hand: right-click the Open task → Run, then check `logs\` and `journal\`.

## Notes
- The bot itself checks the NYSE calendar, so holidays are harmless no-ops.
- Early-close days (day after Thanksgiving, Christmas Eve, July 3): the 12:30 PM PT close run
  starts after the 1:00 PM ET close, so it only marks and journals; stops are managed at the
  next open run.
- The dead-man check runs on the same PC. If the PC is off, it cannot alert either; a
  free external heartbeat service would cover that later.
