import json
from datetime import datetime

from src import notify
from src.calendar import ET


class FakeResp:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_no_url_returns_false(monkeypatch):
    monkeypatch.delenv("TRADING_WEBHOOK_URL", raising=False)
    assert notify.send("hi") is False


def test_send_posts_one_line_json(monkeypatch):
    seen = {}
    def fake(req, timeout):
        seen["url"] = req.full_url
        seen["body"] = json.loads(req.data)
        return FakeResp()
    monkeypatch.setenv("TRADING_WEBHOOK_URL", "https://example.invalid/hook")
    monkeypatch.setattr(notify.urllib.request, "urlopen", fake)
    assert notify.send("line one\nline two") is True
    assert seen["url"] == "https://example.invalid/hook"
    assert seen["body"]["text"] == "line one line two" == seen["body"]["content"]


def test_send_failure_is_swallowed(monkeypatch):
    def boom(req, timeout): raise OSError("down")
    monkeypatch.setattr(notify.urllib.request, "urlopen", boom)
    assert notify.send("x", url="https://example.invalid") is False


def test_deadman(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr(notify, "send", lambda text, url=None: sent.append(text) or True)
    now = datetime(2026, 12, 2, 10, 15, tzinfo=ET)
    assert notify.deadman(now, tmp_path) == "alerted" and "DEAD-MAN" in sent[0]
    run = tmp_path / "2026-12-02-open-0945"
    run.mkdir()
    (run / "run.json").write_text("{}")
    assert notify.deadman(now, tmp_path) == "ok"
    assert notify.deadman(datetime(2026, 12, 5, 10, 15, tzinfo=ET), tmp_path) == "market closed today"
