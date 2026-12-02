"""One-line run summaries and the dead-man alert, sent to a webhook.

The URL comes only from the TRADING_WEBHOOK_URL environment variable (never the repo).
Payload carries both "text" (Slack) and "content" (Discord) so either works.

CLI:
  python -m src.notify send "message"
  python -m src.notify deadman        # schedule at 10:15 ET: alerts if no open run today
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

ENV_VAR = "TRADING_WEBHOOK_URL"


def send(text: str, *, url: str | None = None, timeout: float = 10.0) -> bool:
    url = url or os.environ.get(ENV_VAR, "").strip()
    text = " ".join(str(text).split())[:1800]   # one line, webhook-safe length
    if not url:
        print(f"[notify] {ENV_VAR} not set; message not sent: {text}", file=sys.stderr)
        return False
    body = json.dumps({"text": text, "content": text}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                          "User-Agent": "trading-bot-notify"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return 200 <= r.status < 300
    except Exception as e:  # never crash a run because the webhook is down
        print(f"[notify] send failed: {e!r}", file=sys.stderr)
        return False


def open_run_happened(logs_dir, day: str) -> bool:
    from pathlib import Path
    for d in Path(logs_dir).glob(f"{day}-open-*"):
        if (d / "run.json").exists():
            return True
    return False


def deadman(now=None, logs_dir=None, url=None) -> str:
    from src import calendar as cal
    from src.common import LOGS
    now = now or cal.now_et()
    day = now.date().isoformat()
    if not cal.is_trading_day(now.date()):
        return "market closed today"
    if open_run_happened(logs_dir or LOGS, day):
        return "ok"
    send(f"DEAD-MAN: no trade-run open run logged by {now:%H:%M} ET on {day}. Check the PC and Task Scheduler.", url=url)
    return "alerted"


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "send":
        sys.exit(0 if send(" ".join(sys.argv[2:])) else 1)
    elif cmd == "deadman":
        print(deadman())
    else:
        print(__doc__)
        sys.exit(2)
