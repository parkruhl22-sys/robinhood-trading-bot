"""Signals: pure function from daily bars to regime, ranked entry candidates, exits and
raised stops. No I/O, no clock (today is passed in)."""
from __future__ import annotations

import math

from src import calendar as cal


def sma(closes: list[float], n: int) -> float | None:
    return sum(closes[-n:]) / n if len(closes) >= n else None


def atr(bars: list[dict], n: int = 14) -> float | None:
    """Wilder ATR over the bar list. Needs n+1 bars."""
    if len(bars) < n + 1:
        return None
    trs = []
    for prev, b in zip(bars, bars[1:]):
        trs.append(max(b["high"] - b["low"], abs(b["high"] - prev["close"]), abs(b["low"] - prev["close"])))
    a = sum(trs[:n]) / n
    for tr in trs[n:]:
        a = (a * (n - 1) + tr) / n
    return a


def momentum(closes: list[float], lookbacks: list[int], skip: int) -> float | None:
    """Mean of lookback returns, each ending `skip` bars ago (skips the last `skip` days)."""
    end = len(closes) - 1 - skip
    rets = []
    for lb in lookbacks:
        start = end - lb
        if start < 0 or closes[start] <= 0:
            return None
        rets.append(closes[end] / closes[start] - 1.0)
    return sum(rets) / len(rets)


def _valid(bars: list[dict]) -> bool:
    for b in bars:
        for k in ("open", "high", "low", "close"):
            v = b.get(k)
            if not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                return False
        if b["high"] < b["low"]:
            return False
    return True


def generate(bars: dict, universe: dict, limits: dict, *, today, prices: dict | None = None,
             positions: dict | None = None, earnings: dict | None = None) -> dict:
    """
    bars:      {SYM: [{"date","open","high","low","close"}...]} oldest first, completed sessions only
    prices:    {SYM: float} live price for this run (falls back to last close)
    positions: ledger positions {SYM: {"stop","entry_price","entry_date","shares"}}
    earnings:  {SYM: "YYYY-MM-DD"} next report date, if known
    Returns {"regime", "candidates", "rejected", "exits", "stops", "indicators"}.
    """
    s = limits["signals"]
    st = limits["stops"]
    prices = prices or {}
    positions = positions or {}
    earnings = earnings or {}

    ind, rejected = {}, {}
    for sym in universe:
        b = bars.get(sym) or []
        if not b:
            rejected[sym] = "no bars"
            continue
        if not _valid(b):
            rejected[sym] = "bad bar data (non-positive or high<low)"
            continue
        closes = [x["close"] for x in b]
        price = prices.get(sym) or closes[-1]
        ind[sym] = {
            "price": price,
            "last_close": closes[-1],
            "last_bar_date": b[-1]["date"],
            "sma50": sma(closes, s["sma_fast"]),
            "sma200": sma(closes, s["sma_slow"]),
            "atr14": atr(b, st["atr_period"]),
            "momentum": momentum(closes, s["momentum_lookbacks"], s["momentum_skip_days"]),
            "bars": len(b),
        }

    spy = ind.get("SPY", {})
    regime_ok = bool(spy.get("sma200")) and spy["price"] > spy["sma200"]
    regime = {"ok": regime_ok, "spy_price": spy.get("price"), "spy_sma200": spy.get("sma200")}

    # ---- entries -----------------------------------------------------------
    cands = []
    for sym, i in ind.items():
        why = None
        if sym in positions:
            why = "already held"
        elif None in (i["sma50"], i["sma200"], i["atr14"], i["momentum"]):
            why = f"not enough history ({i['bars']} bars)"
        elif not regime_ok:
            why = "regime filter: SPY below 200-day SMA"
        elif not (i["price"] > i["sma50"] and i["price"] > i["sma200"]):
            why = "price not above 50- and 200-day SMA"
        elif i["momentum"] <= 0:
            why = "non-positive momentum"
        elif sym in earnings and earnings[sym]:
            n = cal.trading_days_until(today, earnings[sym])
            if n is not None and 0 <= n <= s["earnings_blackout_trading_days"]:
                why = f"earnings on {earnings[sym]} ({n} trading days)"
        if why:
            rejected[sym] = why
        else:
            cands.append({"symbol": sym, "price": round(i["price"], 4), "momentum": round(i["momentum"], 6),
                          "sma50": round(i["sma50"], 4), "sma200": round(i["sma200"], 4),
                          "atr14": round(i["atr14"], 4), "ai": bool(universe[sym].get("ai"))})
    cands.sort(key=lambda c: (-c["momentum"], c["symbol"]))
    for r, c in enumerate(cands, 1):
        c["rank"] = r

    # ---- exits and stop raises for held positions ---------------------------
    exits, stops = [], {}
    for sym, p in positions.items():
        i = ind.get(sym)
        if not i:
            exits.append({"symbol": sym, "reason": "no market data: review manually", "hold": True})
            continue
        if i["sma50"] is not None and i["price"] < i["sma50"]:
            exits.append({"symbol": sym, "reason": f"price {i['price']:.2f} below 50-day SMA {i['sma50']:.2f}"})
            continue
        held = cal.trading_days_between(p["entry_date"], today)
        if held >= st["time_stop_trading_days"] and i["price"] <= p["entry_price"]:
            exits.append({"symbol": sym, "reason": f"time stop: {held} trading days, no progress"})
            continue
        if i["atr14"]:
            candidate = math.floor((i["price"] - st["atr_mult"] * i["atr14"]) * 100) / 100
            stops[sym] = max(p["stop"], candidate)  # raised, never lowered

    return {"regime": regime, "candidates": cands, "rejected": rejected, "exits": exits,
            "stops": stops, "indicators": ind}
