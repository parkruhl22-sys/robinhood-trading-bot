import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from src import paper, run as R
from src.calendar import ET
from tests.test_signals import base_bars

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- preflight
@pytest.mark.parametrize("when,kind,entries,manage,note", [
    (datetime(2026, 12, 2, 9, 45, tzinfo=ET), "open", True, True, None),
    (datetime(2026, 12, 2, 10, 45, tzinfo=ET), "open", False, True, "after 10:30"),
    (datetime(2026, 12, 2, 15, 30, tzinfo=ET), "close", False, True, None),
    (datetime(2026, 12, 2, 15, 55, tzinfo=ET), "close", False, True, "after 15:50"),
    (datetime(2026, 12, 2, 1, 5, tzinfo=ET), "open", False, False, "not in regular session"),
    (datetime(2026, 12, 25, 9, 45, tzinfo=ET), "open", False, False, "closed today"),
    (datetime(2026, 11, 27, 15, 30, tzinfo=ET), "close", False, False, "early close"),
])
def test_preflight_windows(limits, when, kind, entries, manage, note):
    r = R.preflight(kind, now=when, limits=limits, kill_exists=False, mode="paper")
    assert r["entries_allowed"] is entries and r["manage_positions"] is manage
    if note:
        assert any(note in n for n in r["notes"])
    assert r["run_id"].startswith(when.date().isoformat() + "-" + kind)


def test_preflight_kill_blocks_entries(limits):
    r = R.preflight("open", now=datetime(2026, 12, 2, 9, 45, tzinfo=ET), limits=limits, kill_exists=True, mode="paper")
    assert not r["entries_allowed"] and r["manage_positions"]


# ---------------------------------------------------------------- ingest
def _cap(d: Path, n, tool, data, as_blocks=False, prefix="mcp__Robinhood__"):
    resp = {"data": data, "guide": "..."}
    if as_blocks:
        resp = [{"type": "text", "text": json.dumps(resp)}]
    (d / f"{n:03d}_{tool}.json").write_text(json.dumps({"tool_name": prefix + tool, "tool_response": resp}))


def test_ingest_claude_ai_connector_prefix(tmp_path):
    _cap(tmp_path, 1, "get_equity_positions", {"positions": []}, prefix="mcp__claude_ai_Robinhood__")
    assert R.ingest_captures(tmp_path)["broker_positions"] == []


def test_ingest_real_shapes(tmp_path):
    _cap(tmp_path, 1, "get_equity_quotes", {"results": [{"symbol": "SPY", "quote": {
        "last_trade_price": "739.13", "bid_price": "736.32", "ask_price": "736.36", "state": "active",
        "previous_close": "739.05", "previous_close_date": "2026-12-01"},
        "close": {"symbol": "SPY", "date": "2026-12-01", "price": "739.05"}}]}, as_blocks=True)
    _cap(tmp_path, 2, "get_equity_historicals", {"results": [{"symbol": "SPY", "bars": [
        {"begins_at": "2026-11-30T00:00:00Z", "open_price": "731.83", "close_price": "732.92", "high_price": "735.74",
         "low_price": "728.83", "volume": 1},
        {"begins_at": "2026-12-01T00:00:00Z", "open_price": "732.92", "close_price": "732.92", "high_price": "732.92",
         "low_price": "732.92", "volume": 0, "interpolated": True}]}]})
    _cap(tmp_path, 3, "get_earnings_calendar", {"results": [
        {"symbol": "AVGO", "eps": {"actual": None}, "report": {"date": "2026-12-09"}}]})
    _cap(tmp_path, 4, "get_equity_positions", {"positions": []})
    m = R.ingest_captures(tmp_path)
    assert m["quotes"]["SPY"]["ask"] == 736.36 and m["quotes"]["SPY"]["close"] == 739.05
    bars = m["bars"]["SPY"]
    assert [b["date"] for b in bars] == ["2026-11-30", "2026-12-01"]   # interpolated dropped, official close added
    assert bars[-1]["close"] == 739.05 and bars[-1]["from_quote_close"]
    assert m["earnings"] == {"AVGO": "2026-12-09"} and m["broker_positions"] == []


def test_capture_hook_writes_raw(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "current_run.json").write_text(json.dumps({"run_id": "r1"}))
    env = {"TRADING_BOT_ROOT": str(tmp_path), "PATH": ""}
    payload = {"tool_name": "mcp__Robinhood__get_equity_quotes", "tool_input": {"symbols": ["SPY"]},
               "tool_response": {"data": {"results": []}}}
    p = subprocess.run([sys.executable, str(REPO / ".claude/hooks/capture_mcp.py")], input=json.dumps(payload),
                       text=True, capture_output=True, env=env)
    assert p.returncode == 0
    files = list((tmp_path / "logs" / "r1" / "mcp").glob("*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["tool_input"] == {"symbols": ["SPY"]}
    payload["tool_name"] = "mcp__claude_ai_Robinhood__get_equity_quotes"
    subprocess.run([sys.executable, str(REPO / ".claude/hooks/capture_mcp.py")], input=json.dumps(payload),
                   text=True, capture_output=True, env=env)
    names = sorted(f.name for f in (tmp_path / "logs" / "r1" / "mcp").glob("*.json"))
    assert names == ["001_get_equity_quotes.json", "002_get_equity_quotes.json"]


# ---------------------------------------------------------------- execute (paper, end to end)
@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "KILL_PATH", tmp_path / "KILL")
    monkeypatch.setattr(R, "APPROVED_PATH", tmp_path / "approved.json")
    return tmp_path


def _market():
    bars = base_bars()
    quotes = {s: {"bid": b[-1]["close"] * 0.9999, "ask": b[-1]["close"] * 1.0001, "last": b[-1]["close"],
                  "close": b[-1]["close"], "state": "active"} for s, b in bars.items()}
    return {"bars": bars, "quotes": quotes, "earnings": {}, "broker_positions": [], "notes": []}


def _run(entries=True):
    return {"run_id": "2026-12-02-open-0945", "kind": "open", "date": "2026-12-02",
            "started_et": "2026-12-02T09:45:00-05:00", "mode": "paper", "market_open": True,
            "manage_positions": True, "entries_allowed": entries, "kill": False, "notes": []}


def test_execute_paper_entries_and_journal(isolated, limits, universe):
    led = paper.new_ledger(5000.0, "2026-12-02")
    run, market = _run(), _market()
    sig = R.run_signals(market, led, limits, universe, run)
    assert [c["symbol"] for c in sig["to_review"]] == ["NVDA", "JPM", "QQQ"]
    ev = R.execute(run, market, sig, {"vetoes": {"JPM": "8-K: CEO departure"}, "commentary": "ok"}, led, limits, universe)
    assert [e["symbol"] for e in ev["entries"]] == ["NVDA", "QQQ"]          # JPM vetoed, max 2 per run
    assert ev["vetoes"] == [{"symbol": "JPM", "reason": "8-K: CEO departure"}]
    assert set(led["positions"]) == {"NVDA", "QQQ"}
    approved = json.loads((isolated / "approved.json").read_text())
    assert [o["symbol"] for o in approved["orders"]] == ["NVDA", "QQQ"]
    for e in ev["entries"]:
        assert e["notional"] <= 0.2 * 5000 + 1e-6
    text = R.render_journal(run, ev, sig, {"commentary": "ok"}, led, market)
    assert "BUY" in text and "JPM: 8-K" in text and "ok" in text
    assert "bought" in R.summary_line(run, ev, led)


def test_execute_outside_window_sizes_but_does_not_fill(isolated, limits, universe):
    led = paper.new_ledger(5000.0, "2026-12-02")
    run = _run(entries=False)
    market = _market()
    sig = R.run_signals(market, led, limits, universe, run)
    ev = R.execute(run, market, sig, {"vetoes": {}}, led, limits, universe)
    assert ev["entries"] == [] and len(ev["sized_not_filled"]) == 3 and led["positions"] == {}
    assert led["cash"] == 5000.0


def test_execute_skip_run(isolated, limits, universe):
    led = paper.new_ledger(5000.0, "2026-12-02")
    run, market = _run(), _market()
    sig = R.run_signals(market, led, limits, universe, run)
    ev = R.execute(run, market, sig, {"vetoes": {}, "skip_run": True}, led, limits, universe)
    assert ev["entries"] == [] and led["positions"] == {}


def test_execute_creates_kill_file(isolated, limits, universe):
    led = paper.new_ledger(5000.0, "2026-12-02")
    led["equity_peak"] = 7000.0
    run, market = _run(), _market()
    sig = R.run_signals(market, led, limits, universe, run)
    ev = R.execute(run, market, sig, {"vetoes": {}}, led, limits, universe)
    assert (isolated / "KILL").exists() and ev.get("kill_created")
    assert ev["entries"] == []   # sizing refuses on drawdown


def test_reconcile_live_mismatch():
    led = {"positions": {"JPM": {"shares": 10}}}
    assert not R.reconcile(led, [{"symbol": "JPM", "quantity": 9.0}], "live")["ok"]
    assert R.reconcile(led, [{"symbol": "JPM", "quantity": 10.0}], "live")["ok"]
    assert not R.reconcile(led, None, "paper")["ok"]


def test_record_cost(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "LOGS", tmp_path)
    monkeypatch.setattr(R, "CURRENT_RUN_PATH", tmp_path / "cur.json")
    (tmp_path / "cur.json").write_text(json.dumps({"run_id": "r1"}))
    out = tmp_path / "claude.json"
    out.write_text(json.dumps({"type": "result", "total_cost_usd": 0.4321, "num_turns": 30}))
    assert R.main(["record-cost", str(out)]) == 0
    assert json.loads((tmp_path / "r1" / "run.json").read_text())["total_cost_usd"] == 0.4321
