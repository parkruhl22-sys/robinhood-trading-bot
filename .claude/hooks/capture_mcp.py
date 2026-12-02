#!/usr/bin/env python3
"""PostToolUse hook for mcp__(claude_ai_)?Robinhood__.* -- saves every raw tool response to
logs/<run_id>/mcp/NNN_<tool>.json so Python reads market data straight from the tool
output. Claude never retypes prices. Never blocks: always exits 0."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get("TRADING_BOT_ROOT") or os.environ.get("CLAUDE_PROJECT_DIR")
            or Path(__file__).resolve().parents[2])


def capture(payload: dict, root: Path) -> Path | None:
    tool = payload.get("tool_name", "")
    # stdlib only (same pattern as src.common.RH_TOOL_PREFIX) so a read is never lost to an import
    m = re.match(r"^mcp__(?:claude_ai_)?Robinhood__", tool)
    if not m:
        return None
    try:
        run = json.loads((root / "state" / "current_run.json").read_text(encoding="utf-8"))
        run_id = run.get("run_id") or "adhoc"
    except (FileNotFoundError, ValueError):
        run_id = "adhoc"
    out = root / "logs" / run_id / "mcp"
    out.mkdir(parents=True, exist_ok=True)
    n = len(list(out.glob("*.json"))) + 1
    short = tool[m.end():]
    path = out / f"{n:03d}_{short}.json"
    path.write_text(json.dumps({
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "tool_name": tool,
        "tool_input": payload.get("tool_input"),
        "tool_response": payload.get("tool_response"),
    }, indent=1), encoding="utf-8")
    return path


def main() -> int:
    try:
        capture(json.load(sys.stdin), ROOT)
    except Exception as e:  # never block a read
        print(f"capture_mcp: {e!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
