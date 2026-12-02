---
name: trade-run
description: Run the trading bot's open (9:45 ET) or close (15:30 ET) run. Use when asked to "run trade-run", "/trade-run open", "/trade-run close", or by the scheduled task.
---

# trade-run

Argument: `open` or `close` (default: `open` before 12:00 ET, else `close`).

You are the reviewer, not the trader. Python decides every signal, size, price and stop.
You may only **veto** a reviewed candidate or **skip** the run, and you write the commentary.
Never compute, retype or adjust a price, share count or stop. Never call any `place_*` or
`cancel_*` tool in paper mode (they are denied anyway). Never run with `--bare`.

## Steps

1. **Preflight.** `python -m src.run preflight --kind <open|close>`
   - Prints `run_id`, `trading_day`, `market_open`, `entries_allowed`, `kill`, `notes`,
     `account_number` and a `fetch` plan. If `trading_day` is false: stop and reply
     "market closed". Otherwise continue even if `entries_allowed` is false (stops still get managed).

2. **Fetch data via the Robinhood MCP**, exactly as the `fetch` plan says. The PostToolUse hook
   saves every raw response to `logs/<run_id>/mcp/`, so do **not** read, summarise or copy
   the results (large ones are saved to a file; leave it alone).
   - `get_equity_positions(account_number)`
   - `get_equity_quotes(symbols)` once per batch in `fetch.quote_batches` (max 20 per call)
   - `get_equity_historicals(symbols, start_time, interval="day")` with `fetch.historicals`
   - `get_earnings_calendar(symbols, start_date, days)` with `fetch.earnings`

3. **Ingest.** `python -m src.run ingest`. If it exits non-zero, re-fetch only what it lists as
   missing, then ingest again. If data is still missing, set `skip_run: true` in step 5.

4. **Signals.** `python -m src.run signals`. Read `to_review` (at most 3), `exits`, `stops`
   and `data_checks`.

5. **Review (veto only).** For each symbol in `to_review`:
   - Earnings: `get_earnings_results(symbol)` or the calendar; veto if a report falls within
     3 trading days or the date looks unverified and close.
   - Filings: `get_sec_filing_index(symbol, since=<10 days ago>)`; veto on a material 8-K
     (M&A, CEO/CFO exit, restatement, going-concern, bankruptcy, delisting, offering).
   - Data sanity: veto if `data_checks` flags that symbol, or the quote looks stale/halted.
   Then write `logs/<run_id>/review.json`:
   ```json
   {"vetoes": {"SYM": "short reason"}, "skip_run": false,
    "commentary": "2-5 sentences for the journal: regime, what you checked, why any veto. No new numbers."}
   ```
   `vetoes` may be empty. Use `skip_run: true` only for data you cannot trust or a market-wide
   problem (halt, outage). Mention in the commentary if the market was closed.

6. **Execute.** `python -m src.run execute`. In paper mode this simulates stop hits, rule exits,
   sizing (`sizing.py`), fills (`paper.py`) and stop raises, writes `state/approved_orders.json`
   and updates `state/ledger.json`. Do not edit any of those files.
   *Live mode is not enabled in this build.* When it is, this step will also list orders to send
   through `review_equity_order` → `place_equity_order` (limit at ask, unique `ref_id`, same
   `ref_id` on retry), then broker `stop_market` GTC stops replaced via `cancel_equity_order`.

7. **Journal + notify.** `python -m src.run journal`. It appends to `journal/YYYY-MM-DD.md`
   and sends the one-line webhook summary.

8. **Finish** with one line: the summary printed by step 7. The wrapper script records
   `total_cost_usd` into `logs/<run_id>/run.json`.

If any step errors, do not improvise trades: run `python -m src.run journal` if `run.json`
exists, otherwise reply with the error so the wrapper's log and the dead-man alert catch it.
