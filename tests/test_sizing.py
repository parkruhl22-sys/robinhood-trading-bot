from src.sizing import size_position
from tests.conftest import TODAY, make_ledger, pos


def run(limits, universe, ledger, symbol="JPM", entry=100.0, atr=2.0, equity=None, entries=0, kill=False):
    equity = equity if equity is not None else 5000.0
    return size_position(equity, entry, atr, ledger, limits, symbol=symbol, universe=universe,
                         entries_this_run=entries, today=TODAY, kill=kill)


def test_basic_risk_sizing(limits, universe, ledger):
    # risk $50; stop = 100 - 5 = 95; 50/5 = 10 shares; $1,000 = 20% cap exactly
    r = run(limits, universe, ledger)
    assert r["ok"] and r["shares"] == 10 and r["stop"] == 95.0 and r["risk"] == 50.0
    assert r["caps"] == []


def test_whole_shares_floor(limits, universe, ledger):
    r = run(limits, universe, ledger, entry=100.0, atr=3.0)  # 50 / 7.5 = 6.67
    assert r["shares"] == 6 and isinstance(r["shares"], int)


def test_phase1_half_risk(limits, universe, ledger):
    limits["risk"]["live_phase"] = 1
    assert run(limits, universe, ledger)["shares"] == 5


def test_max_position_cap(limits, universe, ledger):
    # tight stop => 50/0.5 = 100 shares, cap 20% of 5000 / 100 = 10
    r = run(limits, universe, ledger, atr=0.2)
    assert r["shares"] == 10 and any("max position" in c for c in r["caps"])


def test_max_invested_cap(limits, universe):
    led = make_ledger(cash=1000.0, positions={"XOM": pos(40, 100.0)})  # 4000 invested of 5000
    r = run(limits, universe, led, atr=0.2)  # 90% = 4500 => room 500 => 5 shares
    assert r["shares"] == 5 and any("max invested" in c for c in r["caps"])


def test_ai_theme_cap(limits, universe):
    led = make_ledger(cash=2800.0, positions={"NVDA": pos(11, 100.0, ai=True), "MSFT": pos(11, 100.0, ai=True)})
    # AI exposure 2200, cap 2500 => room 300 => 3 shares of an AI name
    r = run(limits, universe, led, symbol="AMD", atr=0.2)
    assert r["shares"] == 3 and any("AI-theme" in c for c in r["caps"])
    # same exposure does not cap a non-AI name
    assert run(limits, universe, led, symbol="JPM", atr=0.2)["shares"] == 10


def test_ai_cap_full_refuses(limits, universe):
    led = make_ledger(cash=2500.0, positions={"NVDA": pos(12, 100.0, ai=True), "MSFT": pos(13, 100.0, ai=True)})
    r = run(limits, universe, led, symbol="AMD")
    assert not r["ok"] and "0 shares" in r["reason"]


def test_cash_cap(limits, universe):
    led = make_ledger(cash=300.0, positions={"XOM": pos(10, 100.0)}, equity_peak=1300.0)
    r = run(limits, universe, led, equity=5000.0, atr=0.2)
    assert r["shares"] == 3 and any("cash" in c for c in r["caps"])


def test_max_positions(limits, universe):
    led = make_ledger(cash=1000.0, positions={s: pos(10, 100.0) for s in ["XOM", "CAT", "GE", "V"]})
    r = run(limits, universe, led)
    assert not r["ok"] and "max 4 positions" in r["reason"]


def test_max_entries_per_run(limits, universe, ledger):
    r = run(limits, universe, ledger, entries=2)
    assert not r["ok"] and "entries per run" in r["reason"]


def test_no_averaging_down(limits, universe):
    led = make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0)})
    r = run(limits, universe, led)
    assert not r["ok"] and "already holding" in r["reason"]


def test_daily_loss_block(limits, universe, ledger):
    ledger["day_start"]["equity"] = 5200.0  # 5000/5200 = -3.8%
    ledger["equity_peak"] = 5200.0
    r = run(limits, universe, ledger)
    assert not r["ok"] and "daily loss" in r["reason"]


def test_weekly_loss_block(limits, universe, ledger):
    ledger["week_start"]["equity"] = 5400.0  # -7.4%
    ledger["equity_peak"] = 5400.0
    r = run(limits, universe, ledger)
    assert not r["ok"] and "weekly loss" in r["reason"]


def test_drawdown_block(limits, universe, ledger):
    ledger["equity_peak"] = 6000.0  # -16.7%
    r = run(limits, universe, ledger)
    assert not r["ok"] and "drawdown" in r["reason"]


def test_kill_file_block(limits, universe, ledger):
    r = run(limits, universe, ledger, kill=True)
    assert not r["ok"] and "kill" in r["reason"]


def test_wash_sale_block(limits, universe, ledger):
    ledger["closed_trades"].append({"symbol": "JPM", "pnl": -12.0, "exit_date": "2026-11-15"})
    r = run(limits, universe, ledger)
    assert not r["ok"] and "wash sale" in r["reason"]


def test_wash_sale_other_account(limits, universe, ledger):
    ledger["external_loss_sales"].append({"symbol": "JPM", "date": "2026-11-30"})
    assert not run(limits, universe, ledger)["ok"]


def test_wash_sale_expired_and_gains_ok(limits, universe, ledger):
    ledger["closed_trades"] += [
        {"symbol": "JPM", "pnl": -12.0, "exit_date": "2026-10-01"},
        {"symbol": "JPM", "pnl": 40.0, "exit_date": "2026-11-30"},
    ]
    assert run(limits, universe, ledger)["ok"]


def test_symbol_not_in_universe(limits, universe, ledger):
    r = run(limits, universe, ledger, symbol="GME")
    assert not r["ok"] and "not in universe" in r["reason"]


def test_crypto_disabled(limits, universe, ledger):
    universe["BTC"] = {"ai": False, "kind": "crypto"}
    r = run(limits, universe, ledger, symbol="BTC")
    assert not r["ok"] and "crypto" in r["reason"]


def test_invalid_inputs(limits, universe, ledger):
    for kw in ({"entry": 0}, {"atr": -1}, {"equity": float("nan")}, {"atr": None}):
        assert not run(limits, universe, ledger, **kw)["ok"]


def test_stop_not_positive(limits, universe, ledger):
    r = run(limits, universe, ledger, entry=10.0, atr=5.0)
    assert not r["ok"] and "stop" in r["reason"]
