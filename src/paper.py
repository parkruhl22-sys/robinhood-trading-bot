"""Paper ledger. The Robinhood MCP has no paper account, so this simulates fills on live
quotes: buys at ask, sells at bid, each worsened by 0.05% slippage. Stops are checked
against each run's quotes (and the session low/open when known, to catch gaps).
All functions mutate and return the ledger dict; file I/O lives in load()/save()."""
from __future__ import annotations

from datetime import date

from src import ledger as L
from src.common import LEDGER_PATH, read_json, write_json


def _iso(d) -> str:
    return d.isoformat() if isinstance(d, date) else str(d)[:10]


def _week(d) -> str:
    d = d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def new_ledger(starting_equity: float, today) -> dict:
    t = _iso(today)
    return {
        "mode": "paper", "created": t, "starting_equity": starting_equity,
        "cash": round(starting_equity, 2), "positions": {}, "closed_trades": [], "fills": [],
        "external_loss_sales": [], "equity": starting_equity, "equity_peak": starting_equity,
        "max_drawdown_pct": 0.0,
        "day_start": {"date": t, "equity": starting_equity},
        "week_start": {"week": _week(today), "equity": starting_equity},
        "equity_history": [], "trade_count": 0,
    }


def load(path=LEDGER_PATH) -> dict | None:
    return read_json(path)


def save(ledger: dict, path=LEDGER_PATH) -> None:
    write_json(path, ledger)


def roll_periods(ledger: dict, today) -> dict:
    """At the first run of a new day/week, the last marked equity becomes the baseline."""
    t = _iso(today)
    if ledger["day_start"]["date"] != t:
        ledger["day_start"] = {"date": t, "equity": ledger["equity"]}
    if ledger["week_start"]["week"] != _week(today):
        ledger["week_start"] = {"week": _week(today), "equity": ledger["equity"]}
    return ledger


def mark(ledger: dict, prices: dict, today) -> dict:
    """Update last prices, equity, peak, drawdown and the daily equity history."""
    for sym, p in ledger["positions"].items():
        if prices.get(sym):
            p["last_price"] = float(prices[sym])
    eq = round(L.equity(ledger), 2)
    ledger["equity"] = eq
    ledger["equity_peak"] = max(ledger.get("equity_peak", eq), eq)
    dd = L.drawdown_pct(ledger, eq)
    ledger["max_drawdown_pct"] = min(ledger.get("max_drawdown_pct", 0.0), round(dd, 6))
    t = _iso(today)
    hist = [h for h in ledger["equity_history"] if h["date"] != t]
    hist.append({"date": t, "equity": eq})
    ledger["equity_history"] = hist
    return ledger


def buy(ledger: dict, symbol: str, shares: int, ask: float, stop: float, today, *, ai: bool,
        slippage: float, run_id: str = "") -> dict:
    if shares < 1 or int(shares) != shares:
        raise ValueError("whole shares only")
    if symbol in ledger["positions"]:
        raise ValueError(f"already holding {symbol}")
    price = round(ask * (1 + slippage), 4)
    cost = round(price * shares, 2)
    if cost > ledger["cash"] + 1e-9:
        raise ValueError(f"insufficient cash: need {cost}, have {ledger['cash']}")
    ledger["cash"] = round(ledger["cash"] - cost, 2)
    ledger["positions"][symbol] = {"shares": int(shares), "entry_price": price, "entry_date": _iso(today),
                                   "stop": stop, "initial_stop": stop, "last_price": ask, "ai": ai}
    fill = {"date": _iso(today), "run_id": run_id, "symbol": symbol, "side": "buy", "shares": int(shares),
            "quote": ask, "price": price, "value": cost}
    ledger["fills"].append(fill)
    return fill


def sell(ledger: dict, symbol: str, bid: float, today, reason: str, *, slippage: float, run_id: str = "",
         raw_price: bool = False) -> dict:
    """Sell the whole position at bid less slippage (raw_price=True: `bid` already final)."""
    p = ledger["positions"].pop(symbol)
    price = round(bid if raw_price else bid * (1 - slippage), 4)
    proceeds = round(price * p["shares"], 2)
    ledger["cash"] = round(ledger["cash"] + proceeds, 2)
    pnl = round(proceeds - p["entry_price"] * p["shares"], 2)
    trade = {"symbol": symbol, "shares": p["shares"], "entry_price": p["entry_price"], "exit_price": price,
             "entry_date": p["entry_date"], "exit_date": _iso(today), "pnl": pnl,
             "r_multiple": round(pnl / ((p["entry_price"] - p["initial_stop"]) * p["shares"]), 2)
             if p["entry_price"] > p.get("initial_stop", 0) else None,
             "reason": reason}
    ledger["closed_trades"].append(trade)
    ledger["trade_count"] = len(ledger["closed_trades"])
    ledger["fills"].append({"date": _iso(today), "run_id": run_id, "symbol": symbol, "side": "sell",
                            "shares": p["shares"], "quote": bid, "price": price, "value": proceeds,
                            "reason": reason})
    return trade


def check_stops(ledger: dict, quotes: dict, today, *, slippage: float, run_id: str = "",
                session_lows: dict | None = None, session_opens: dict | None = None) -> list[dict]:
    """Simulate the broker-side stop_market for every position.

    Triggered if bid <= stop, or (when known) the session low since the last run <= stop.
    Fill: the session open if it gapped below the stop, else min(stop, bid) -- then slippage."""
    session_lows = session_lows or {}
    session_opens = session_opens or {}
    out = []
    for sym in list(ledger["positions"]):
        p = ledger["positions"][sym]
        q = quotes.get(sym) or {}
        bid = q.get("bid") or q.get("last")
        low = session_lows.get(sym)
        hit_quote = bid is not None and bid <= p["stop"]
        hit_low = low is not None and low <= p["stop"]
        if not (hit_quote or hit_low):
            continue
        opn = session_opens.get(sym)
        if opn is not None and opn <= p["stop"]:
            px = opn
        elif hit_quote:
            px = min(p["stop"], bid)
        else:
            px = p["stop"]
        out.append(sell(ledger, sym, round(px * (1 - slippage), 4), today, f"stop {p['stop']} hit",
                        slippage=slippage, run_id=run_id, raw_price=True))
    return out


def raise_stop(ledger: dict, symbol: str, new_stop: float) -> float:
    p = ledger["positions"][symbol]
    if new_stop > p["stop"]:
        p["stop"] = round(new_stop, 2)
    return p["stop"]


def kill_triggered(ledger: dict, limits: dict) -> bool:
    return L.drawdown_pct(ledger) <= limits["loss_limits"]["kill_drawdown_pct"]


def stats(ledger: dict) -> dict:
    trades = ledger["closed_trades"]
    wins = [t for t in trades if t["pnl"] > 0]
    return {
        "equity": ledger["equity"], "cash": ledger["cash"], "peak": ledger["equity_peak"],
        "drawdown_pct": round(L.drawdown_pct(ledger), 4), "max_drawdown_pct": ledger.get("max_drawdown_pct", 0.0),
        "daily_pnl_pct": round(L.daily_pnl_pct(ledger), 4), "weekly_pnl_pct": round(L.weekly_pnl_pct(ledger), 4),
        "open_positions": len(ledger["positions"]), "closed_trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 3) if trades else None,
        "realized_pnl": round(sum(t["pnl"] for t in trades), 2),
    }
