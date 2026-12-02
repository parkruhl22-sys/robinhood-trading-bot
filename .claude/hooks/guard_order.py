#!/usr/bin/env python3
"""PreToolUse hook for mcp__(claude_ai_)?Robinhood__place_.*  -- the last line of defence.

Reads config/limits.yaml, config/universe.yaml, state/ledger.json, state/mode, state/KILL,
state/current_run.json and state/approved_orders.json. Denies any order that breaks a rule.
Fails closed: any error => deny. Allowing prints nothing (normal permission rules still apply).
"""
from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("TRADING_BOT_ROOT") or os.environ.get("CLAUDE_PROJECT_DIR")
            or Path(__file__).resolve().parents[2])
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src import ledger as L  # noqa: E402
from src.common import load_limits, load_universe, read_json, read_mode, rh_tool, write_json  # noqa: E402


def _num(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _whole_qty(v):
    x = _num(v)
    if x is None or x <= 0 or x != int(x):
        return None
    return int(x)


def decide(tool_name: str, ti: dict, root: Path, env: dict) -> tuple[bool, str]:
    limits = load_limits(root)
    universe = load_universe(root)
    o = limits["orders"]

    # limits.yaml lists canonical mcp__Robinhood__* names; accept the claude.ai connector prefix too.
    short = rh_tool(tool_name)
    if short is None or f"mcp__Robinhood__{short}" not in o["allowed_tools"]:
        return False, f"{tool_name} is not an allowed order tool"
    if read_mode(root) != "live":
        return False, "paper mode: real orders are disabled (state/mode is not 'live')"

    expected = env.get(o["account_env_var"], "").strip()
    if not expected:
        return False, f"{o['account_env_var']} not set; cannot verify account"
    if str(ti.get("account_number", "")).strip() != expected:
        return False, "wrong account: order does not target the bot's agentic account"

    symbol = str(ti.get("symbol", "")).upper()
    if symbol not in universe:
        return False, f"{symbol or '(none)'} is not in config/universe.yaml"

    ledger = read_json(root / "state" / "ledger.json")
    if not ledger:
        return False, "state/ledger.json missing"
    kill = (root / "state" / "KILL").exists()
    held = ledger.get("positions", {}).get(symbol)
    side = str(ti.get("side", "")).lower()
    qty = _whole_qty(ti.get("quantity"))
    if qty is None:
        return False, "quantity must be a positive whole number of shares"
    mh = ti.get("market_hours") or "regular_hours"
    if mh not in o["allowed_market_hours"]:
        return False, f"market_hours {mh} not allowed (regular hours only)"

    # ---- OCO (protective exit only) ----------------------------------------
    if tool_name.endswith("place_advanced_order"):
        if side != "sell":
            return False, "OCO allowed only as a sell protecting an existing long"
        if not held or qty > held["shares"]:
            return False, f"OCO quantity {qty} exceeds position in {symbol}"
        sl = _num(ti.get("stop_loss_stop_price"))
        if sl is None or sl < held["stop"] - 0.005:
            return False, f"OCO stop {sl} below ledger stop {held['stop']} (stops are never lowered)"
        return True, "ok"

    # ---- equity order ------------------------------------------------------
    otype = str(ti.get("type", "")).lower()
    if otype not in o["allowed_types"]:
        return False, f"order type {otype or '(none)'} not allowed (limit, stop_market, OCO only)"
    if ti.get("dollar_amount"):
        return False, "dollar_amount orders are not allowed"

    if side == "sell":
        if not held:
            return False, f"no position in {symbol} to sell (no shorting)"
        if qty > held["shares"]:
            return False, f"sell quantity {qty} exceeds {held['shares']} held"
        if otype == "stop_market":
            sp = _num(ti.get("stop_price"))
            if sp is None or sp < held["stop"] - 0.005:
                return False, f"stop {sp} below ledger stop {held['stop']} (stops are never lowered)"
        return True, "ok"

    if side != "buy":
        return False, f"unknown side {side!r}"
    if otype != "limit":
        return False, "entries must be limit orders"
    price = _num(ti.get("limit_price"))
    if price is None or price <= 0:
        return False, "limit_price missing"

    block = L.entry_block_reason(ledger, limits, kill)
    if block:
        return False, block
    pl = limits["position"]
    if held:
        return False, f"already holding {symbol} (no averaging down)"
    if len(ledger.get("positions", {})) >= pl["max_positions"]:
        return False, f"max {pl['max_positions']} positions"

    run = read_json(root / "state" / "current_run.json") or {}
    entries = run.get("entries", [])
    ref = ti.get("ref_id")
    is_retry = bool(ref) and any(e.get("ref_id") == ref for e in entries)
    if not is_retry and len(entries) >= pl["max_new_entries_per_run"]:
        return False, f"max {pl['max_new_entries_per_run']} new entries per run already placed"

    eq = L.equity(ledger)
    notional = qty * price
    if notional > eq * pl["max_position_pct"] + 0.01:
        return False, f"oversized: ${notional:,.2f} > {pl['max_position_pct']:.0%} of equity ${eq:,.2f}"
    if L.invested_value(ledger) + notional > eq * pl["max_invested_pct"] + 0.01:
        return False, f"would exceed {pl['max_invested_pct']:.0%} invested"
    if universe[symbol].get("ai") and L.ai_value(ledger, universe) + notional > eq * pl["ai_theme_cap_pct"] + 0.01:
        return False, f"AI-theme cap: would exceed {pl['ai_theme_cap_pct']:.0%} of equity in ai names"
    if notional > ledger.get("cash", 0) + 0.01:
        return False, "insufficient cash in ledger"
    wash = L.wash_sale_blocked(ledger, symbol, run.get("date") or ledger.get("day_start", {}).get("date", "1970-01-01"),
                               limits["wash_sale_days"])
    if wash:
        return False, f"wash sale: {symbol} sold at a loss on {wash}"

    approved = read_json(root / "state" / "approved_orders.json") or {}
    if approved.get("run_id") != run.get("run_id") or not run.get("run_id"):
        return False, "no sizing approval for this run (state/approved_orders.json)"
    match = next((a for a in approved.get("orders", []) if a["symbol"] == symbol), None)
    if not match:
        return False, f"{symbol} was not sized by sizing.py this run"
    if qty > match["shares"]:
        return False, f"oversized: {qty} shares > {match['shares']} approved by sizing.py"
    if price > match["limit_price"] + 0.005:
        return False, f"limit {price} above approved {match['limit_price']}"

    if not is_retry:
        entries.append({"symbol": symbol, "qty": qty, "ref_id": ref})
        run["entries"] = entries
        write_json(root / "state" / "current_run.json", run)
    return True, "ok"


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        ok, reason = decide(payload.get("tool_name", ""), payload.get("tool_input") or {}, ROOT, dict(os.environ))
    except Exception as e:  # fail closed
        ok, reason = False, f"guard_order error (fail closed): {e!r}"
    if not ok:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"guard_order: {reason}",
        }}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
