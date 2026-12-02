import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.common import load_limits, load_universe  # noqa: E402

TODAY = "2026-12-02"


@pytest.fixture
def limits():
    return copy.deepcopy(load_limits())


@pytest.fixture
def universe():
    return copy.deepcopy(load_universe())


def make_ledger(cash=5000.0, positions=None, **kw):
    positions = positions or {}
    led = {
        "mode": "paper",
        "cash": cash,
        "positions": positions,
        "closed_trades": [],
        "external_loss_sales": [],
        "trade_count": 0,
    }
    eq = cash + sum(p["shares"] * p.get("last_price", p["entry_price"]) for p in positions.values())
    led.update({
        "equity": eq,
        "equity_peak": eq,
        "day_start": {"date": TODAY, "equity": eq},
        "week_start": {"week": "2026-W49", "equity": eq},
        "equity_history": [],
    })
    led.update(kw)
    return led


def pos(shares, price, ai=False, stop=None, entry_date="2026-11-20"):
    return {"shares": shares, "entry_price": price, "last_price": price, "entry_date": entry_date,
            "stop": stop if stop is not None else round(price * 0.9, 2), "ai": ai}


@pytest.fixture
def ledger():
    return make_ledger()
