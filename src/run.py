"""trade-run orchestration. Every step is deterministic Python; Claude's only inputs are
the MCP calls it makes (captured verbatim by .claude/hooks/capture_mcp.py) and
logs/<run_id>/review.json (vetoes + journal commentary, no numbers).

  python -m src.run preflight --kind open|close     # calendar, clock, KILL, mode -> run_id
  python -m src.run ingest                          # raw MCP captures -> market.json
  python -m src.run signals                         # -> signals.json + top candidates to review
  python -m src.run execute                         # stops, exits, sizing, paper fills, stop raises
  python -m src.run journal                         # -> journal/YYYY-MM-DD.md + notify
  python -m src.run record-cost <claude_output.json>  # wrapper stores total_cost_usd
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

from src import calendar as cal
from src import ledger as L
from src import notify, paper, signals
from src.common import (APPROVED_PATH, CURRENT_RUN_PATH, JOURNAL, KILL_PATH, LEDGER_PATH, LOGS,
                        load_limits, load_universe, read_json, read_mode, rh_tool, write_json)
from src.sizing import size_position


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _run() -> dict:
    run = read_json(CURRENT_RUN_PATH)
    if not run:
        sys.exit("no current run: call preflight first")
    return run


def _dir(run) -> Path:
    return LOGS / run["run_id"]


def _out(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


# ----------------------------------------------------------------------------- preflight
def preflight(kind: str, now: datetime | None = None, limits: dict | None = None,
              kill_exists: bool | None = None, mode: str | None = None) -> dict:
    limits = limits or load_limits()
    now = (now or cal.now_et()).astimezone(cal.ET)
    today = now.date()
    sch = limits["schedule"]
    kill = KILL_PATH.exists() if kill_exists is None else kill_exists
    mode = mode or read_mode()
    sess = cal.session(today)
    market_open = bool(sess) and sess[0] <= now < sess[1]
    notes = []
    if not sess:
        notes.append("NYSE closed today")
    elif not market_open:
        notes.append(f"market not in regular session at {now:%H:%M} ET; using last available quotes")
    if cal.is_early_close(today):
        notes.append("early close day (1:00 PM ET)")

    if kind == "open":
        deadline = datetime.combine(today, _hm(sch["open_entry_deadline_et"]), cal.ET)
        in_window = market_open and now <= deadline
        if market_open and not in_window:
            notes.append(f"started after {sch['open_entry_deadline_et']} ET: managing stops only")
    else:
        deadline = datetime.combine(today, _hm(sch["close_deadline_et"]), cal.ET)
        in_window = market_open and now <= deadline
        if market_open and not in_window:
            notes.append(f"started after {sch['close_deadline_et']} ET: managing stops only")

    entries_allowed = kind == "open" and in_window and not kill
    if kill:
        notes.append("state/KILL present: no new entries")
    return {
        "run_id": f"{today.isoformat()}-{kind}-{now:%H%M}",
        "kind": kind, "date": today.isoformat(), "started_et": now.isoformat(timespec="seconds"),
        "mode": mode, "trading_day": bool(sess), "market_open": market_open, "in_window": in_window,
        "entries_allowed": entries_allowed, "manage_positions": market_open, "kill": kill,
        "notes": notes, "entries": [],
    }


# ----------------------------------------------------------------------------- ingest
def _parse_response(resp):
    """MCP tool_response may be a dict, a JSON string, or a list of content blocks."""
    if isinstance(resp, dict) and "data" in resp:
        return resp
    if isinstance(resp, dict) and "content" in resp:
        resp = resp["content"]
    if isinstance(resp, list):
        resp = "".join(b.get("text", "") for b in resp if isinstance(b, dict))
    if isinstance(resp, str):
        return json.loads(resp)
    raise ValueError(f"unrecognised tool_response type {type(resp)}")


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def ingest_captures(capture_dir: Path) -> dict:
    """Build market.json from raw captures. Later captures of the same symbol win."""
    quotes, bars, earnings, positions, notes = {}, {}, {}, None, []
    for path in sorted(Path(capture_dir).glob("*.json")):
        cap = json.loads(path.read_text(encoding="utf-8"))
        tool = rh_tool(cap["tool_name"]) or cap["tool_name"]
        try:
            data = _parse_response(cap["tool_response"])["data"]
        except Exception as e:
            notes.append(f"{path.name}: unreadable ({e!r})")
            continue
        if tool == "get_equity_quotes":
            for r in data.get("results", []):
                q, c = r.get("quote") or {}, r.get("close") or {}
                quotes[r["symbol"]] = {
                    "bid": _f(q.get("bid_price")), "ask": _f(q.get("ask_price")),
                    "last": _f(q.get("last_trade_price")), "last_time": q.get("venue_last_trade_time"),
                    "bid_time": q.get("venue_bid_time"),
                    "close": _f(c.get("price")) or _f(q.get("previous_close")),
                    "close_date": c.get("date") or q.get("previous_close_date"),
                    "state": q.get("state"), "has_traded": q.get("has_traded"),
                    "source_file": path.name,
                }
        elif tool == "get_equity_historicals":
            for r in data.get("results", []):
                rows = []
                for b in r.get("bars", []):
                    if b.get("interpolated"):
                        continue
                    rows.append({"date": b["begins_at"][:10], "open": _f(b["open_price"]), "high": _f(b["high_price"]),
                                 "low": _f(b["low_price"]), "close": _f(b["close_price"]), "volume": b.get("volume")})
                bars[r["symbol"]] = rows
        elif tool == "get_earnings_calendar":
            for r in data.get("results", []):
                if (r.get("eps") or {}).get("actual") is None and r.get("report", {}).get("date"):
                    earnings.setdefault(r["symbol"], r["report"]["date"])
        elif tool == "get_equity_positions":
            positions = [{"symbol": p.get("symbol"), "quantity": _f(p.get("quantity"))}
                         for p in data.get("positions", [])]
    # Append the official close when the latest daily bar is not yet published.
    for sym, rows in bars.items():
        q = quotes.get(sym)
        if q and q.get("close") and q.get("close_date") and (not rows or q["close_date"] > rows[-1]["date"]):
            c = q["close"]
            rows.append({"date": q["close_date"], "open": c, "high": c, "low": c, "close": c,
                         "volume": None, "from_quote_close": True})
            notes.append(f"{sym}: {q['close_date']} bar not published yet; used official close {c}")
    return {"quotes": quotes, "bars": bars, "earnings": earnings, "broker_positions": positions, "notes": notes}


# ----------------------------------------------------------------------------- signals
def live_prices(market: dict, run: dict) -> dict:
    out = {}
    for s, q in market["quotes"].items():
        out[s] = q["last"] if run.get("market_open") and q.get("last") else (q.get("close") or q.get("last"))
    return out


def run_signals(market: dict, ledger: dict, limits: dict, universe: dict, run: dict) -> dict:
    sig = signals.generate(market["bars"], universe, limits, today=run["date"], prices=live_prices(market, run),
                           positions=ledger["positions"], earnings=market["earnings"])
    sig["to_review"] = sig["candidates"][: limits["signals"]["max_candidates_reviewed"]]
    return sig


def data_checks(market: dict, universe: dict, run: dict) -> list[str]:
    """Mechanical sanity checks Claude sees alongside its own review."""
    issues = []
    for s in universe:
        q = market["quotes"].get(s)
        if not q:
            issues.append(f"{s}: no quote")
            continue
        if q.get("state") != "active":
            issues.append(f"{s}: quote state {q.get('state')}")
        if q.get("bid") and q.get("ask") and q["ask"] < q["bid"]:
            issues.append(f"{s}: crossed quote bid {q['bid']} > ask {q['ask']}")
        if q.get("bid") and q.get("ask") and q["ask"] / q["bid"] - 1 > 0.01:
            issues.append(f"{s}: wide spread {q['ask'] / q['bid'] - 1:.2%}")
        rows = market["bars"].get(s) or []
        if rows and q.get("close") and abs(rows[-1]["close"] / q["close"] - 1) > 0.002 and not rows[-1].get("from_quote_close"):
            if rows[-1]["date"] == q.get("close_date"):
                issues.append(f"{s}: last bar close {rows[-1]['close']} != official close {q['close']}")
        if rows:
            last = date.fromisoformat(rows[-1]["date"])
            if cal.trading_days_between(last, cal.previous_trading_day(run["date"])) > 1:
                issues.append(f"{s}: bars stale (last {last})")
    return issues


# ----------------------------------------------------------------------------- execute
def execute(run: dict, market: dict, sig: dict, review: dict, ledger: dict, limits: dict, universe: dict) -> dict:
    slip = limits["paper"]["slippage_pct"]
    today, rid = run["date"], run["run_id"]
    quotes = market["quotes"]
    events = {"stops_hit": [], "exits": [], "entries": [], "sized_not_filled": [], "refusals": [],
              "vetoes": [], "stop_updates": [], "deferred_exits": []}
    paper.roll_periods(ledger, today)
    paper.mark(ledger, live_prices(market, run), today)

    if run["manage_positions"]:
        # 1. simulated broker stops (session low since entry day guards against missed triggers)
        lows = {s: r[-1]["low"] for s, r in market["bars"].items()
                if r and s in ledger["positions"] and r[-1]["date"] > ledger["positions"][s]["entry_date"]}
        events["stops_hit"] = paper.check_stops(ledger, quotes, today, slippage=slip, run_id=rid, session_lows=lows)
        # 2. rule exits
        for ex in sig["exits"]:
            s = ex["symbol"]
            if s in ledger["positions"] and not ex.get("hold") and quotes.get(s, {}).get("bid"):
                events["exits"].append(paper.sell(ledger, s, quotes[s]["bid"], today, ex["reason"], slippage=slip, run_id=rid))
    else:
        events["deferred_exits"] = sig["exits"]

    # 3. entries: reviewed candidates in rank order, minus vetoes
    vetoes = {k.upper(): v for k, v in (review.get("vetoes") or {}).items()}
    reviewed = {c["symbol"] for c in sig["to_review"]}
    approved, entries_this_run = [], 0
    eq = L.equity(ledger)
    skip_run = bool(review.get("skip_run"))
    for c in sig["to_review"]:
        s = c["symbol"]
        if s in vetoes:
            events["vetoes"].append({"symbol": s, "reason": vetoes[s]})
            continue
        q = quotes.get(s) or {}
        entry = q.get("ask") if run["market_open"] else (q.get("close") or q.get("last"))
        r = size_position(eq, entry, c["atr14"], ledger, limits, symbol=s, universe=universe,
                          entries_this_run=entries_this_run, today=today, kill=KILL_PATH.exists() or run["kill"])
        if not r["ok"]:
            events["refusals"].append({"symbol": s, "reason": r["reason"]})
            continue
        order = {"symbol": s, "shares": r["shares"], "limit_price": entry, "stop": r["stop"], "risk": r["risk"],
                 "notional": r["notional"], "caps": r["caps"], "rank": c["rank"]}
        if skip_run or not run["entries_allowed"]:
            order["why_not_filled"] = "Claude skipped the run" if skip_run else "outside entry window / entries not allowed"
            events["sized_not_filled"].append(order)
            continue
        approved.append(order)
        entries_this_run += 1
        if run["mode"] == "paper":
            fill = paper.buy(ledger, s, r["shares"], entry, r["stop"], today, ai=bool(universe[s].get("ai")),
                             slippage=slip, run_id=rid)
            events["entries"].append({**order, "fill": fill})
    for s in vetoes:
        if s not in reviewed:
            events["vetoes"].append({"symbol": s, "reason": vetoes[s], "ignored": "not a reviewed candidate"})
    write_json(APPROVED_PATH, {"run_id": rid, "orders": approved})

    # 4. raise stops (never lower) on what is still held
    for s, new in sig["stops"].items():
        if s in ledger["positions"]:
            old = ledger["positions"][s]["stop"]
            if paper.raise_stop(ledger, s, new) > old:
                events["stop_updates"].append({"symbol": s, "old": old, "new": ledger["positions"][s]["stop"]})

    # 5. mark, kill switch, reconciliation
    paper.mark(ledger, live_prices(market, run), today)
    if paper.kill_triggered(ledger, limits) and not KILL_PATH.exists():
        KILL_PATH.write_text(f"drawdown kill switch tripped {run['started_et']} "
                             f"equity {ledger['equity']} peak {ledger['equity_peak']}\n", encoding="utf-8")
        events["kill_created"] = True
    events["reconciliation"] = reconcile(ledger, market.get("broker_positions"), run["mode"])
    return events


def reconcile(ledger: dict, broker: list | None, mode: str) -> dict:
    if broker is None:
        return {"ok": False, "detail": "get_equity_positions not captured this run"}
    held = {p["symbol"]: p["quantity"] for p in broker if p.get("quantity")}
    if mode == "paper":
        return {"ok": True, "detail": f"paper mode: ledger is simulated; broker account holds {len(held)} positions "
                                      f"(informational)", "broker": held}
    mine = {s: p["shares"] for s, p in ledger["positions"].items()}
    diff = {s: {"ledger": mine.get(s, 0), "broker": held.get(s, 0)} for s in set(mine) | set(held)
            if mine.get(s, 0) != held.get(s, 0)}
    return {"ok": not diff, "detail": "match" if not diff else "MISMATCH", "diff": diff}


# ----------------------------------------------------------------------------- journal
def render_journal(run: dict, events: dict, sig: dict, review: dict, ledger: dict, market: dict) -> str:
    st = paper.stats(ledger)
    reg = sig["regime"]
    lines = [f"## {run['kind'].title()} run · {run['started_et'][11:16]} ET · {run['mode']} mode · `{run['run_id']}`", ""]
    for n in run["notes"] + market.get("notes", [])[:5]:
        lines.append(f"- Note: {n}")
    if len(market.get("notes", [])) > 5:
        lines.append(f"- Note: {len(market['notes']) - 5} more data notes in logs/{run['run_id']}/market.json")
    lines += ["", f"**Regime:** SPY {reg['spy_price']:.2f} vs 200-day SMA {reg['spy_sma200']:.2f} → "
              f"{'longs allowed' if reg['ok'] else 'NO new longs'}", ""]
    lines.append("**Candidates reviewed** (rank · momentum · price · ATR14):")
    for c in sig["to_review"]:
        lines.append(f"- #{c['rank']} {c['symbol']} · {c['momentum']:+.1%} · {c['price']:.2f} · {c['atr14']:.2f}"
                     + (" · ai" if c["ai"] else ""))
    if not sig["to_review"]:
        lines.append("- none passed the rules")
    lines.append("")
    def block(title, rows, fmt):
        if rows:
            lines.append(f"**{title}:**")
            lines.extend(f"- {fmt(r)}" for r in rows)
            lines.append("")
    block("Vetoes (Claude)", events["vetoes"], lambda r: f"{r['symbol']}: {r['reason']}" + (" (ignored: not reviewed)" if r.get("ignored") else ""))
    block("Sizing refusals", events["refusals"], lambda r: f"{r['symbol']}: {r['reason']}")
    block("Entries filled", events["entries"], lambda r: f"BUY {r['shares']} {r['symbol']} @ {r['fill']['price']} "
          f"(ask {r['limit_price']}), stop {r['stop']}, risk ${r['risk']}")
    block("Sized but not filled", events["sized_not_filled"], lambda r: f"{r['symbol']}: would buy {r['shares']} @ "
          f"{r['limit_price']} stop {r['stop']} risk ${r['risk']} ({r['why_not_filled']})")
    block("Stops hit", events["stops_hit"], lambda t: f"SOLD {t['shares']} {t['symbol']} @ {t['exit_price']} P&L ${t['pnl']}")
    block("Rule exits", events["exits"], lambda t: f"SOLD {t['shares']} {t['symbol']} @ {t['exit_price']} P&L ${t['pnl']} ({t['reason']})")
    block("Exits deferred (market closed)", events["deferred_exits"], lambda e: f"{e['symbol']}: {e['reason']}")
    block("Stops raised", events["stop_updates"], lambda r: f"{r['symbol']}: {r['old']} → {r['new']}")
    lines.append("**Positions:**")
    if ledger["positions"]:
        for s, p in ledger["positions"].items():
            lines.append(f"- {s}: {p['shares']} @ {p['entry_price']} · last {p['last_price']} · stop {p['stop']}")
    else:
        lines.append("- none (all cash)")
    lines += ["", f"**Account:** equity ${st['equity']:,.2f} · cash ${st['cash']:,.2f} · peak ${st['peak']:,.2f} · "
              f"day {st['daily_pnl_pct']:+.2%} · week {st['weekly_pnl_pct']:+.2%} · drawdown {st['drawdown_pct']:+.2%} · "
              f"closed trades {st['closed_trades']}",
              f"**Reconciliation:** {events['reconciliation']['detail']}"]
    if events.get("kill_created"):
        lines.append("**KILL SWITCH TRIPPED: state/KILL created. Only Parker can delete it.**")
    lines += ["", "**Claude's review:**", review.get("commentary", "(none)").strip(), ""]
    return "\n".join(lines)


def summary_line(run: dict, events: dict, ledger: dict) -> str:
    st = paper.stats(ledger)
    parts = [f"[{run['mode']}] {run['kind']} {run['date']}: equity ${st['equity']:,.2f} ({st['daily_pnl_pct']:+.2%} day)"]
    if events["entries"]:
        parts.append("bought " + ", ".join(f"{e['shares']} {e['symbol']}" for e in events["entries"]))
    sold = events["stops_hit"] + events["exits"]
    if sold:
        parts.append("sold " + ", ".join(f"{t['symbol']} ${t['pnl']:+}" for t in sold))
    if not events["entries"] and not sold:
        parts.append("no trades")
    if run["notes"]:
        parts.append(run["notes"][0])
    if not events["reconciliation"]["ok"]:
        parts.append("RECONCILIATION: " + events["reconciliation"]["detail"])
    if events.get("kill_created"):
        parts.append("KILL SWITCH TRIPPED")
    return " | ".join(parts)


# ----------------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m src.run")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preflight"); p.add_argument("--kind", choices=["open", "close"], required=True)
    sub.add_parser("ingest"); sub.add_parser("signals"); sub.add_parser("execute"); sub.add_parser("journal")
    p = sub.add_parser("record-cost"); p.add_argument("claude_json"); p.add_argument("--run-id")
    a = ap.parse_args(argv)
    limits, universe = load_limits(), load_universe()

    if a.cmd == "preflight":
        run = preflight(a.kind, limits=limits)
        write_json(CURRENT_RUN_PATH, run)
        write_json(LOGS / run["run_id"] / "preflight.json", run)
        if not LEDGER_PATH.exists():
            paper.save(paper.new_ledger(limits["starting_equity"], run["date"]))
            run["notes"].append(f"new paper ledger created with ${limits['starting_equity']:,.2f}")
            write_json(CURRENT_RUN_PATH, run)
        import os
        syms = list(universe)
        start = (date.fromisoformat(run["date"]) - timedelta(days=400)).isoformat()
        _out({**run,
              "account_number": os.environ.get(limits["orders"]["account_env_var"], "(not set)"),
              "fetch": {"quote_batches": [syms[i:i + 20] for i in range(0, len(syms), 20)],
                        "historicals": {"symbols": syms, "start_time": start, "interval": "day"},
                        "earnings": {"symbols": syms, "start_date": run["date"], "days": 10}}})
        return 0

    run = _run()
    d = _dir(run)
    if a.cmd == "ingest":
        market = ingest_captures(d / "mcp")
        write_json(d / "market.json", market)
        missing_q = [s for s in universe if s not in market["quotes"]]
        missing_b = [s for s in universe if s not in market["bars"]]
        _out({"quotes": len(market["quotes"]), "bars": len(market["bars"]), "earnings": market["earnings"],
              "broker_positions": market["broker_positions"], "missing_quotes": missing_q,
              "missing_bars": missing_b, "notes": market["notes"][:8]})
        return 1 if (missing_q or missing_b or market["broker_positions"] is None) else 0

    if a.cmd == "signals":
        market = read_json(d / "market.json")
        ledger = paper.load()
        sig = run_signals(market, ledger, limits, universe, run)
        sig["data_checks"] = data_checks(market, universe, run)
        write_json(d / "signals.json", sig)
        _out({"regime": sig["regime"], "to_review": sig["to_review"], "exits": sig["exits"],
              "stops": sig["stops"], "data_checks": sig["data_checks"],
              "review_file": str((d / "review.json").relative_to(LOGS.parent))})
        return 0

    if a.cmd == "execute":
        market, sig = read_json(d / "market.json"), read_json(d / "signals.json")
        review = read_json(d / "review.json")
        if review is None:
            sys.exit(f"missing {d / 'review.json'}: Claude must write the review (vetoes may be empty)")
        ledger = paper.load()
        events = execute(run, market, sig, review, ledger, limits, universe)
        paper.save(ledger)
        write_json(d / "events.json", events)
        write_json(d / "run.json", {"run": run, "events": events, "stats": paper.stats(ledger), "total_cost_usd": None})
        _out({"entries": events["entries"], "sized_not_filled": events["sized_not_filled"],
              "refusals": events["refusals"], "vetoes": events["vetoes"], "stops_hit": events["stops_hit"],
              "exits": events["exits"], "stop_updates": events["stop_updates"],
              "reconciliation": events["reconciliation"], "stats": paper.stats(ledger)})
        return 0

    if a.cmd == "journal":
        rec = read_json(d / "run.json")
        sig, market, review = read_json(d / "signals.json"), read_json(d / "market.json"), read_json(d / "review.json")
        ledger = paper.load()
        text = render_journal(run, rec["events"], sig, review, ledger, market)
        jp = JOURNAL / f"{run['date']}.md"
        JOURNAL.mkdir(exist_ok=True)
        header = "" if jp.exists() else f"# Trading journal · {run['date']}\n\n"
        with open(jp, "a", encoding="utf-8") as f:
            f.write(header + text + "\n")
        line = summary_line(run, rec["events"], ledger)
        rec["summary"] = line
        rec["notified"] = notify.send(line)
        write_json(d / "run.json", rec)
        _out({"journal": str(jp), "summary": line, "notified": rec["notified"]})
        return 0

    if a.cmd == "record-cost":
        raw = Path(a.claude_json).read_text(encoding="utf-8-sig")
        try:
            out = json.loads(raw)
        except ValueError:
            out = json.loads(raw.strip().splitlines()[-1])
        if isinstance(out, list):
            out = next((x for x in reversed(out) if isinstance(x, dict) and "total_cost_usd" in x), {})
        cost = out.get("total_cost_usd")
        rid = a.run_id or run["run_id"]
        rec = read_json(LOGS / rid / "run.json") or {"run": run}
        rec["total_cost_usd"] = cost
        rec["claude"] = {k: out.get(k) for k in ("duration_ms", "num_turns", "session_id", "is_error", "usage")}
        write_json(LOGS / rid / "run.json", rec)
        _out({"run_id": rid, "total_cost_usd": cost})
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
