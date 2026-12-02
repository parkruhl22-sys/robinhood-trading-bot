import pytest

from src import paper

SLIP = 0.0005


@pytest.fixture
def led():
    return paper.new_ledger(5000.0, "2026-12-02")


def test_buy_fills_at_ask_plus_slippage(led):
    f = paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    assert f["price"] == 100.05 and led["cash"] == 5000 - 1000.5
    assert led["positions"]["JPM"]["shares"] == 10


def test_buy_guards(led):
    with pytest.raises(ValueError):
        paper.buy(led, "JPM", 1.5, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    with pytest.raises(ValueError):
        paper.buy(led, "JPM", 100, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    paper.buy(led, "JPM", 1, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    with pytest.raises(ValueError):
        paper.buy(led, "JPM", 1, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)


def test_sell_at_bid_minus_slippage_and_pnl(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    t = paper.sell(led, "JPM", 110.0, "2026-12-10", "signal", slippage=SLIP)
    assert t["exit_price"] == 109.945
    assert t["pnl"] == round(1099.45 - 1000.5, 2)
    assert led["positions"] == {} and led["trade_count"] == 1
    assert t["r_multiple"] == round(t["pnl"] / ((100.05 - 95.0) * 10), 2)


def test_stop_hit_by_quote(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    assert paper.check_stops(led, {"JPM": {"bid": 96.0}}, "2026-12-03", slippage=SLIP) == []
    out = paper.check_stops(led, {"JPM": {"bid": 94.0}}, "2026-12-03", slippage=SLIP)
    assert out[0]["exit_price"] == round(94.0 * (1 - SLIP), 4) and out[0]["pnl"] < 0


def test_stop_hit_intraday_low_fills_at_stop(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    out = paper.check_stops(led, {"JPM": {"bid": 97.0}}, "2026-12-03", slippage=SLIP, session_lows={"JPM": 94.5})
    assert out[0]["exit_price"] == round(95.0 * (1 - SLIP), 4)


def test_gap_down_fills_at_open(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    out = paper.check_stops(led, {"JPM": {"bid": 93.0}}, "2026-12-03", slippage=SLIP,
                            session_lows={"JPM": 90.0}, session_opens={"JPM": 91.0})
    assert out[0]["exit_price"] == round(91.0 * (1 - SLIP), 4)


def test_raise_stop_never_lowers(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    assert paper.raise_stop(led, "JPM", 97.0) == 97.0
    assert paper.raise_stop(led, "JPM", 96.0) == 97.0


def test_mark_equity_peak_and_drawdown(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    paper.mark(led, {"JPM": 120.0}, "2026-12-02")
    assert led["equity"] == round(3999.5 + 1200, 2) and led["equity_peak"] == led["equity"]
    paper.mark(led, {"JPM": 90.0}, "2026-12-02")
    assert led["equity_peak"] == 5199.5 and led["max_drawdown_pct"] < -0.05
    assert len(led["equity_history"]) == 1   # one row per day


def test_daily_and_weekly_rollover(led):
    paper.buy(led, "JPM", 10, 100.0, 95.0, "2026-12-02", ai=False, slippage=SLIP)
    paper.mark(led, {"JPM": 110.0}, "2026-12-02")                # Wed close: 5099.5
    paper.roll_periods(led, "2026-12-03")
    assert led["day_start"] == {"date": "2026-12-03", "equity": 5099.5}
    assert led["week_start"]["equity"] == 5000.0                  # same ISO week
    paper.mark(led, {"JPM": 100.0}, "2026-12-03")
    s = paper.stats(led)
    assert s["daily_pnl_pct"] == round(4999.5 / 5099.5 - 1, 4)
    paper.roll_periods(led, "2026-12-07")                         # Monday: new week
    assert led["week_start"] == {"week": "2026-W50", "equity": 4999.5}


def test_kill_trigger(led, limits):
    paper.buy(led, "JPM", 10, 100.0, 50.0, "2026-12-02", ai=False, slippage=SLIP)
    paper.mark(led, {"JPM": 100.0}, "2026-12-02")
    assert not paper.kill_triggered(led, limits)
    led["equity_peak"] = 6000.0
    assert paper.kill_triggered(led, limits)


def test_save_load_roundtrip(led, tmp_path):
    p = tmp_path / "ledger.json"
    paper.save(led, p)
    assert paper.load(p) == led
