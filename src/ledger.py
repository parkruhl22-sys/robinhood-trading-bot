"""Pure read-only helpers over the ledger dict. Shared by sizing, paper and the order hook.

Ledger shape (state/ledger.json):
{
  "mode": "paper",
  "cash": 5000.0,
  "positions": {SYM: {"shares": int, "entry_price": float, "entry_date": "YYYY-MM-DD",
                      "stop": float, "last_price": float, "ai": bool}},
  "closed_trades": [{"symbol", "shares", "entry_price", "exit_price", "entry_date",
                     "exit_date", "pnl", "reason"}],
  "external_loss_sales": [{"symbol", "date"}],   # loss sales in other accounts (wash rule)
  "equity": float, "equity_peak": float,
  "day_start": {"date": "YYYY-MM-DD", "equity": float},
  "week_start": {"week": "YYYY-Www", "equity": float},
  "equity_history": [{"date", "equity"}],
  "trade_count": int
}
"""
from __future__ import annotations

from datetime import date, timedelta


def _d(x) -> date:
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def position_value(pos: dict) -> float:
    return pos["shares"] * pos.get("last_price", pos["entry_price"])


def invested_value(ledger: dict) -> float:
    return sum(position_value(p) for p in ledger.get("positions", {}).values())


def ai_value(ledger: dict, universe: dict) -> float:
    total = 0.0
    for sym, p in ledger.get("positions", {}).items():
        if universe.get(sym, {}).get("ai", p.get("ai", False)):
            total += position_value(p)
    return total


def equity(ledger: dict) -> float:
    return ledger.get("cash", 0.0) + invested_value(ledger)


def daily_pnl_pct(ledger: dict, eq: float | None = None) -> float:
    eq = equity(ledger) if eq is None else eq
    start = ledger.get("day_start", {}).get("equity") or eq
    return eq / start - 1.0 if start else 0.0


def weekly_pnl_pct(ledger: dict, eq: float | None = None) -> float:
    eq = equity(ledger) if eq is None else eq
    start = ledger.get("week_start", {}).get("equity") or eq
    return eq / start - 1.0 if start else 0.0


def drawdown_pct(ledger: dict, eq: float | None = None) -> float:
    eq = equity(ledger) if eq is None else eq
    peak = max(ledger.get("equity_peak", eq), eq)
    return eq / peak - 1.0 if peak else 0.0


def wash_sale_blocked(ledger: dict, symbol: str, today, days: int) -> str | None:
    """Return the loss-sale date that blocks a re-buy, or None."""
    today = _d(today)
    cutoff = today - timedelta(days=days)
    for t in ledger.get("closed_trades", []):
        if t["symbol"] == symbol and t.get("pnl", 0) < 0 and _d(t["exit_date"]) > cutoff:
            return str(t["exit_date"])[:10]
    for s in ledger.get("external_loss_sales", []):
        if s["symbol"] == symbol and _d(s["date"]) > cutoff:
            return str(s["date"])[:10]
    return None


def entry_block_reason(ledger: dict, limits: dict, kill: bool) -> str | None:
    """Account-level reasons no new entry is allowed right now."""
    if kill:
        return "kill switch: state/KILL exists"
    ll = limits["loss_limits"]
    eq = equity(ledger)
    if drawdown_pct(ledger, eq) <= ll["kill_drawdown_pct"]:
        return f"drawdown {drawdown_pct(ledger, eq):.2%} at or past kill level {ll['kill_drawdown_pct']:.0%}"
    if daily_pnl_pct(ledger, eq) <= ll["daily_loss_pct"]:
        return f"daily loss {daily_pnl_pct(ledger, eq):.2%} at or past {ll['daily_loss_pct']:.0%}"
    if weekly_pnl_pct(ledger, eq) <= ll["weekly_loss_pct"]:
        return f"weekly loss {weekly_pnl_pct(ledger, eq):.2%} at or past {ll['weekly_loss_pct']:.0%}"
    return None
