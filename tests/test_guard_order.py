"""Feeds sample PreToolUse JSON to the real hook script in a temp repo copy."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import make_ledger, pos

REPO = Path(__file__).resolve().parent.parent
HOOK = REPO / ".claude" / "hooks" / "guard_order.py"
ACCT = "999000111"
RUN = "2026-12-02-open"


@pytest.fixture
def root(tmp_path):
    shutil.copytree(REPO / "config", tmp_path / "config")
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "mode").write_text("live\n")
    led = make_ledger(cash=5000.0)
    (tmp_path / "state" / "ledger.json").write_text(json.dumps(led))
    (tmp_path / "state" / "current_run.json").write_text(json.dumps({"run_id": RUN, "date": "2026-12-02", "entries": []}))
    (tmp_path / "state" / "approved_orders.json").write_text(json.dumps({"run_id": RUN, "orders": [
        {"symbol": "JPM", "shares": 10, "limit_price": 100.0, "stop": 95.0},
        {"symbol": "AMD", "shares": 3, "limit_price": 100.0, "stop": 95.0},
        {"symbol": "XOM", "shares": 9, "limit_price": 100.0, "stop": 95.0},
        {"symbol": "CAT", "shares": 9, "limit_price": 100.0, "stop": 95.0},
        {"symbol": "GE", "shares": 9, "limit_price": 100.0, "stop": 95.0},
    ]}))
    return tmp_path


def set_ledger(root, led):
    (root / "state" / "ledger.json").write_text(json.dumps(led))


def call(root, tool_input=None, tool="mcp__Robinhood__place_equity_order", acct=ACCT):
    ti = {"account_number": ACCT, "symbol": "JPM", "side": "buy", "type": "limit",
          "quantity": "10", "limit_price": "100.00", "time_in_force": "gfd", "ref_id": "r1"}
    ti.update(tool_input or {})
    env = {**os.environ, "TRADING_BOT_ROOT": str(root), "RH_ACCOUNT_NUMBER": acct}
    p = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_name": tool, "tool_input": ti}),
                       capture_output=True, text=True, env=env, timeout=30)
    assert p.returncode == 0, p.stderr
    if not p.stdout.strip():
        return "allow", ""
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return "deny", out["permissionDecisionReason"]


def test_valid_order_allowed_in_live(root):
    assert call(root) == ("allow", "")
    run = json.loads((root / "state" / "current_run.json").read_text())
    assert run["entries"][0]["symbol"] == "JPM"


def test_claude_ai_connector_prefix_is_guarded_the_same(root):
    # Claude Code exposes the claude.ai Robinhood connector as mcp__claude_ai_Robinhood__*
    assert call(root, tool="mcp__claude_ai_Robinhood__place_equity_order") == ("allow", "")
    assert call(root, tool="mcp__claude_ai_Robinhood__place_option_order")[0] == "deny"
    assert call(root, tool="mcp__claude_ai_Robinhood__place_equity_order", acct="123")[0] == "deny"
    (root / "state" / "mode").write_text("paper\n")
    assert call(root, tool="mcp__claude_ai_Robinhood__place_equity_order")[0] == "deny"
    assert call(root, tool="mcp__Evil_Robinhood__place_equity_order")[0] == "deny"


def test_valid_order_denied_in_paper(root):
    (root / "state" / "mode").write_text("paper\n")
    d, r = call(root)
    assert d == "deny" and "paper mode" in r


def test_missing_mode_file_is_paper(root):
    (root / "state" / "mode").unlink()
    assert call(root)[0] == "deny"


def test_kill_file_present(root):
    (root / "state" / "KILL").write_text("dd")
    d, r = call(root)
    assert d == "deny" and "kill" in r


def test_kill_still_allows_protective_sell(root):
    (root / "state" / "KILL").write_text("dd")
    set_ledger(root, make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0, stop=95.0)}))
    assert call(root, {"side": "sell", "type": "stop_market", "stop_price": "96.00", "limit_price": None})[0] == "allow"


def test_oversized_vs_equity(root):
    (root / "state" / "approved_orders.json").write_text(json.dumps(
        {"run_id": RUN, "orders": [{"symbol": "JPM", "shares": 50, "limit_price": 100.0, "stop": 95.0}]}))
    d, r = call(root, {"quantity": "11"})
    assert d == "deny" and "oversized" in r


def test_oversized_vs_sizing(root):
    set_ledger(root, make_ledger(cash=10000.0))
    d, r = call(root, {"quantity": "12"})
    assert d == "deny" and "approved by sizing" in r


def test_wrong_account(root):
    d, r = call(root, {"account_number": "123"})
    assert d == "deny" and "wrong account" in r


def test_account_env_missing(root):
    d, r = call(root, acct="")
    assert d == "deny" and "RH_ACCOUNT_NUMBER" in r


def test_symbol_not_in_universe(root):
    d, r = call(root, {"symbol": "GME"})
    assert d == "deny" and "universe" in r


def test_ai_cap_breach(root):
    set_ledger(root, make_ledger(cash=2600.0, positions={"NVDA": pos(12, 100.0, ai=True), "MSFT": pos(12, 100.0, ai=True)}))
    d, r = call(root, {"symbol": "AMD", "quantity": "3"})  # 2400 + 300 > 2500
    assert d == "deny" and "AI-theme" in r


def test_third_entry_in_one_run(root):
    assert call(root, {"symbol": "XOM", "quantity": "9", "ref_id": "a"})[0] == "allow"
    assert call(root, {"symbol": "CAT", "quantity": "9", "ref_id": "b"})[0] == "allow"
    d, r = call(root, {"symbol": "GE", "quantity": "9", "ref_id": "c"})
    assert d == "deny" and "entries per run" in r


def test_retry_same_ref_id_not_double_counted(root):
    assert call(root, {"symbol": "XOM", "quantity": "9", "ref_id": "a"})[0] == "allow"
    assert call(root, {"symbol": "XOM", "quantity": "9", "ref_id": "a"})[0] == "allow"
    assert call(root, {"symbol": "CAT", "quantity": "9", "ref_id": "b"})[0] == "allow"


def test_daily_loss_breach(root):
    led = make_ledger(cash=5000.0)
    led["day_start"]["equity"] = 5200.0
    led["equity_peak"] = 5200.0
    set_ledger(root, led)
    d, r = call(root)
    assert d == "deny" and "daily loss" in r


def test_bad_order_types(root):
    assert "type market" in call(root, {"type": "market"})[1]
    assert "type stop_limit" in call(root, {"type": "stop_limit"})[1]
    assert call(root, {"type": "stop_market", "stop_price": "90"})[0] == "deny"  # entries must be limit


def test_fractional_and_extended_hours(root):
    assert "whole" in call(root, {"quantity": "1.5"})[1]
    assert "market_hours" in call(root, {"market_hours": "extended_hours"})[1]


def test_options_and_crypto_tools_denied(root):
    assert call(root, tool="mcp__Robinhood__place_option_order")[0] == "deny"
    assert call(root, tool="mcp__Robinhood__place_crypto_order")[0] == "deny"


def test_not_sized_this_run(root):
    (root / "state" / "approved_orders.json").write_text(json.dumps({"run_id": "old", "orders": []}))
    assert "sizing approval" in call(root)[1]


def test_averaging_down_denied(root):
    set_ledger(root, make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0)}))
    assert "already holding" in call(root)[1]


def test_stop_never_lowered(root):
    set_ledger(root, make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0, stop=95.0)}))
    d, r = call(root, {"side": "sell", "type": "stop_market", "stop_price": "94.00"})
    assert d == "deny" and "never lowered" in r


def test_oversell_denied(root):
    set_ledger(root, make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0)}))
    assert "exceeds" in call(root, {"side": "sell", "quantity": "11", "limit_price": "101"})[1]


def test_oco_protective_sell(root):
    set_ledger(root, make_ledger(cash=4000.0, positions={"JPM": pos(10, 100.0, stop=95.0)}))
    oco = {"side": "sell", "quantity": "10", "take_profit_limit_price": "130", "stop_loss_stop_price": "96"}
    assert call(root, oco, tool="mcp__Robinhood__place_advanced_order")[0] == "allow"
    assert call(root, {**oco, "side": "buy"}, tool="mcp__Robinhood__place_advanced_order")[0] == "deny"


def test_garbage_input_fails_closed(root):
    env = {**os.environ, "TRADING_BOT_ROOT": str(root), "RH_ACCOUNT_NUMBER": ACCT}
    p = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, env=env)
    assert json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_settings_wiring():
    s = json.loads((REPO / ".claude" / "settings.json").read_text())
    pre = s["hooks"]["PreToolUse"][0]
    cmd = pre["hooks"][0]["command"]
    assert "guard_order.py" in cmd and cmd.rstrip().endswith("|| exit 2")  # fails closed if it can't run
    for name in ["mcp__Robinhood__place_equity_order", "mcp__claude_ai_Robinhood__place_equity_order"]:
        assert re.fullmatch(pre["matcher"], name)
    assert not re.fullmatch(pre["matcher"], "mcp__claude_ai_Robinhood__get_accounts")
    deny = set(s["permissions"]["deny"])
    allow = set(s["permissions"]["allow"])
    for prefix in ["mcp__Robinhood__", "mcp__claude_ai_Robinhood__"]:
        for t in ["place_equity_order", "place_advanced_order", "place_option_order", "place_crypto_order",
                  "exercise_option", "get_bank_accounts", "get_credit_card_account", "cancel_equity_order"]:
            assert prefix + t in deny
        assert prefix + "get_equity_quotes" in allow
    assert "Edit(.claude/**)" in deny and "Edit(config/limits.yaml)" in deny
