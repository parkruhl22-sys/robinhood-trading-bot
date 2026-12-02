from datetime import date, timedelta

from src import calendar as cal
from src.signals import atr, generate, momentum, sma

TODAY = "2026-12-02"


def series(start_price, daily, n=260, spread=1.0, end=TODAY):
    """n trading-day bars ending at the session before `end`, price * (1+daily) each day."""
    days, d = [], cal.previous_trading_day(end)
    while len(days) < n:
        days.append(d)
        d = cal.previous_trading_day(d)
    days.reverse()
    out, p = [], start_price
    for d in days:
        out.append({"date": d.isoformat(), "open": p, "high": p + spread, "low": p - spread, "close": p})
        p *= 1 + daily
    return out


def test_indicators():
    assert sma([1, 2, 3, 4], 2) == 3.5
    assert sma([1], 2) is None
    bars = [{"open": 10, "high": 11, "low": 9, "close": 10} for _ in range(20)]
    assert abs(atr(bars, 14) - 2.0) < 1e-9
    closes = list(range(1, 201))
    # end index 194 (skip 5); 63 back = 131 -> close 195/132 ; 126 back -> 195/69
    m = momentum(closes, [63, 126], 5)
    assert abs(m - ((195 / 132 - 1) + (195 / 69 - 1)) / 2) < 1e-12


def base_bars():
    return {
        "SPY": series(500, 0.001), "QQQ": series(400, 0.0015), "NVDA": series(100, 0.003),
        "XOM": series(100, -0.001), "JPM": series(200, 0.002),
    }


def test_regime_and_ranking(limits, universe):
    out = generate(base_bars(), universe, limits, today=TODAY)
    assert out["regime"]["ok"]
    syms = [c["symbol"] for c in out["candidates"]]
    assert syms[0] == "NVDA" and syms == ["NVDA", "JPM", "QQQ", "SPY"]
    assert out["candidates"][0]["rank"] == 1 and out["candidates"][0]["ai"] is True
    assert "XOM" in out["rejected"] and "SMA" in out["rejected"]["XOM"]
    assert out["rejected"]["AAPL"] == "no bars"


def test_regime_filter_blocks_all(limits, universe):
    bars = base_bars()
    bars["SPY"] = series(500, -0.001)
    out = generate(bars, universe, limits, today=TODAY)
    assert not out["regime"]["ok"] and out["candidates"] == []
    assert "regime" in out["rejected"]["NVDA"]


def test_live_price_used(limits, universe):
    bars = base_bars()
    out = generate(bars, universe, limits, today=TODAY, prices={"JPM": 1.0})
    assert "JPM" in out["rejected"]


def test_earnings_blackout(limits, universe):
    out = generate(base_bars(), universe, limits, today=TODAY, earnings={"NVDA": "2026-12-07", "JPM": "2026-12-08"})
    assert "earnings" in out["rejected"]["NVDA"]          # 3 trading days
    assert "JPM" in [c["symbol"] for c in out["candidates"]]  # 4 trading days


def test_insufficient_history_and_bad_data(limits, universe):
    bars = base_bars()
    bars["JPM"] = series(200, 0.002, n=150)
    bars["QQQ"][10]["low"] = -1
    out = generate(bars, universe, limits, today=TODAY)
    assert "history" in out["rejected"]["JPM"]
    assert "bad bar" in out["rejected"]["QQQ"]


def test_held_names_get_raised_stop_not_candidates(limits, universe):
    bars = base_bars()
    p = {"NVDA": {"stop": 50.0, "entry_price": 150.0, "entry_date": "2026-11-25", "shares": 3}}
    out = generate(bars, universe, limits, today=TODAY, positions=p)
    assert "NVDA" not in [c["symbol"] for c in out["candidates"]]
    assert out["stops"]["NVDA"] > 50.0


def test_stop_never_lowered(limits, universe):
    p = {"NVDA": {"stop": 10_000.0, "entry_price": 150.0, "entry_date": "2026-11-25", "shares": 3}}
    out = generate(base_bars(), universe, limits, today=TODAY, positions=p, prices={"NVDA": 10_001.0})
    assert out["stops"]["NVDA"] == 10_000.0


def test_exit_below_sma50(limits, universe):
    p = {"XOM": {"stop": 50.0, "entry_price": 80.0, "entry_date": "2026-11-25", "shares": 3}}
    out = generate(base_bars(), universe, limits, today=TODAY, positions=p)
    assert out["exits"][0]["symbol"] == "XOM" and "50-day" in out["exits"][0]["reason"]


def test_time_stop(limits, universe):
    p = {"JPM": {"stop": 50.0, "entry_price": 10_000.0, "entry_date": "2026-10-01", "shares": 1}}
    out = generate(base_bars(), universe, limits, today=TODAY, positions=p, prices={"JPM": 400.0})
    assert "time stop" in out["exits"][0]["reason"]
    p["JPM"]["entry_date"] = "2026-11-20"
    out = generate(base_bars(), universe, limits, today=TODAY, positions=p, prices={"JPM": 400.0})
    assert out["exits"] == []
