# Trading bot · read before every session

Lean momentum swing bot trading ONE Robinhood account via the Robinhood Agentic Trading MCP.
**Currently PAPER mode** ($5,000 simulated on live quotes, `src/paper.py`). Live only after the
go-live criteria in the project instructions are met and Parker flips it.

## The rule
Deterministic Python decides. You review and can only **veto** a candidate or **skip** a run,
and you write journal commentary. You never create a trade, resize one, or compute or retype a
price, share count or stop. Every number must come from a tool call in the same run (raw MCP
responses are captured to `logs/<run_id>/mcp/` by a hook and parsed by Python).

## Strategy v1
Regime: no new longs unless SPY > 200-day SMA. Entry: price > 50- and 200-day SMA, ranked by
mean 63/126-day return skipping the last 5 days, no earnings within 3 trading days; limit at the
ask in the 9:45 ET run. Exit: stop 2.5×ATR(14), raised never lowered; close < 50-day SMA; or 20
trading days with no progress.

## Guardrails: `config/limits.yaml` is the only source
1% risk/trade (0.5% first live phase) · whole shares · max 20%/position, 4 positions, 90%
invested, 50% AI-tagged names · max 2 entries/run · no averaging down, options, crypto or
extended hours · daily −3% / weekly −6% stop new entries · −15% from peak creates `state/KILL`
(only Parker deletes it) · no re-buy within 30 days of a loss sale.

## Enforcement (don't touch)
`.claude/hooks/guard_order.py` (PreToolUse on `mcp__(claude_ai_)?Robinhood__place_.*`, fails closed) ·
`.claude/settings.json` deny rules (all order tools while paper, options, banking, settings,
edits to `.claude/`, limits, mode, KILL) · `.claude/hooks/capture_mcp.py` (raw data capture).
Never run with `--bare`. Order types: limit, stop_market, OCO only. Regular hours only.

## Layout
`src/` sizing, signals, paper, calendar, notify, ledger, run (orchestrator) · `tests/` pytest ·
`state/` ledger.json (source of truth), mode, KILL · `journal/YYYY-MM-DD.md` · `logs/<run_id>/`
raw JSON + run.json with `total_cost_usd` · skills: `trade-run` (and `weekly-review`, next).

## Working rules
Two skills only; no new skills/agents/frameworks without asking. Secrets in env vars
(`RH_ACCOUNT_NUMBER`, `TRADING_WEBHOOK_URL`), never in the repo. Strategy changes only via the
weekly review → `CHANGELOG.md` → Parker's approval. Test model/API changes on paper first.
Run `python -m pytest -q` after any code change.
