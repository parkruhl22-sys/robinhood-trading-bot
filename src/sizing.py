"""Position sizing. Pure: no I/O, no clock. Claude never calls this with its own numbers;
trade-run feeds it values that came from tool calls in the same run."""
from __future__ import annotations

import math

from src import ledger as L
from src.common import risk_pct


def _refuse(reason: str, **extra) -> dict:
    return {"ok": False, "shares": 0, "stop": None, "reason": reason, **extra}


def size_position(
    equity: float,
    entry: float,
    atr: float,
    ledger: dict,
    limits: dict,
    *,
    symbol: str,
    universe: dict,
    entries_this_run: int,
    today,
    kill: bool = False,
) -> dict:
    """Return {"ok": True, "shares": int, "stop": float, "risk": float, "caps": [...]}
    or {"ok": False, "shares": 0, "stop": None, "reason": str}.

    Shares = floor(equity * risk% / (entry - stop)), then reduced (never increased) by the
    position, invested, AI-theme and cash caps. Zero shares after caps = refusal."""
    pos_l = limits["position"]

    # --- input sanity -------------------------------------------------------
    for name, v in (("equity", equity), ("entry", entry), ("atr", atr)):
        if v is None or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
            return _refuse(f"invalid {name}: {v!r}")
    if symbol not in universe:
        return _refuse(f"{symbol} not in universe")
    if not limits.get("crypto", {}).get("enabled", False) and universe[symbol].get("kind") == "crypto":
        return _refuse("crypto disabled")

    # --- account-level blocks ----------------------------------------------
    block = L.entry_block_reason(ledger, limits, kill)
    if block:
        return _refuse(block)
    if entries_this_run >= pos_l["max_new_entries_per_run"]:
        return _refuse(f"max {pos_l['max_new_entries_per_run']} new entries per run reached")
    positions = ledger.get("positions", {})
    if symbol in positions and not pos_l.get("allow_averaging_down", False):
        return _refuse(f"already holding {symbol} (no adding / averaging down)")
    if len(positions) >= pos_l["max_positions"]:
        return _refuse(f"max {pos_l['max_positions']} positions reached")
    wash = L.wash_sale_blocked(ledger, symbol, today, limits["wash_sale_days"])
    if wash:
        return _refuse(f"wash sale: {symbol} sold at a loss on {wash}")

    # --- stop and risk-based size -------------------------------------------
    stop = math.floor((entry - limits["stops"]["atr_mult"] * atr) * 100) / 100
    if stop <= 0:
        return _refuse(f"stop {stop} not positive")
    per_share_risk = entry - stop
    risk_dollars = equity * risk_pct(limits)
    shares = math.floor(risk_dollars / per_share_risk)
    caps = []

    def cap(name: str, max_shares: int):
        nonlocal shares
        max_shares = max(0, max_shares)
        if max_shares < shares:
            caps.append(f"{name}: {shares} -> {max_shares}")
            shares = max_shares

    cap("max position", math.floor(equity * pos_l["max_position_pct"] / entry))
    cap("max invested", math.floor((equity * pos_l["max_invested_pct"] - L.invested_value(ledger)) / entry))
    if universe[symbol].get("ai", False):
        cap("AI-theme cap", math.floor((equity * pos_l["ai_theme_cap_pct"] - L.ai_value(ledger, universe)) / entry))
    cap("cash", math.floor(ledger.get("cash", 0.0) / entry))

    if shares < 1:
        return _refuse("size rounds to 0 shares after limits", caps=caps)
    return {
        "ok": True,
        "shares": int(shares),
        "stop": stop,
        "risk": round(shares * per_share_risk, 2),
        "notional": round(shares * entry, 2),
        "caps": caps,
        "reason": None,
    }
