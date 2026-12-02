"""Paths and config loading shared by every module and the hooks."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import yaml

ROOT = Path(os.environ.get("TRADING_BOT_ROOT", Path(__file__).resolve().parent.parent))
CONFIG = ROOT / "config"
STATE = ROOT / "state"
LOGS = ROOT / "logs"
JOURNAL = ROOT / "journal"

LEDGER_PATH = STATE / "ledger.json"
MODE_PATH = STATE / "mode"
KILL_PATH = STATE / "KILL"
CURRENT_RUN_PATH = STATE / "current_run.json"
APPROVED_PATH = STATE / "approved_orders.json"


# Claude Code names the Robinhood tools mcp__claude_ai_Robinhood__* when the MCP comes from a
# claude.ai connector, and mcp__Robinhood__* when it is a local server named "Robinhood".
RH_TOOL_PREFIX = re.compile(r"^mcp__(?:claude_ai_)?Robinhood__")


def rh_tool(name: str) -> str | None:
    """Short Robinhood tool name ('place_equity_order'), or None if not a Robinhood tool."""
    m = RH_TOOL_PREFIX.match(name or "")
    return name[m.end():] if m else None


def load_yaml(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def load_limits(root: Path = ROOT) -> dict:
    return load_yaml(Path(root) / "config" / "limits.yaml")


def load_universe(root: Path = ROOT) -> dict:
    """Return {symbol: {ai: bool, ...}}."""
    return load_yaml(Path(root) / "config" / "universe.yaml").get("symbols", {})


def read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json(path: Path, data) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True, default=str)
    os.replace(tmp, path)


def read_mode(root: Path = ROOT) -> str:
    """'paper' unless state/mode says exactly 'live'. Missing or garbled = paper."""
    try:
        text = (Path(root) / "state" / "mode").read_text(encoding="utf-8").strip().lower()
    except FileNotFoundError:
        return "paper"
    return "live" if text == "live" else "paper"


def risk_pct(limits: dict) -> float:
    r = limits["risk"]
    return r["per_trade_pct_live_phase1"] if r.get("live_phase", 0) == 1 else r["per_trade_pct"]
