"""健康检查的 GitHub 历史归档探测: 不写死日期, 跳过周末, 带缓存.

背景: server.py 曾写死 fetch_github_history('2026-12-15'), 过了那天就长期误报 down。
"""
import datetime
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# server.py 依赖 flask (本地可能没装) → 本地 skip, CI (requirements-dev) 会真跑
pytest.importorskip("flask")
import server  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_cache():
    server._HIST_PROBE_CACHE.update({"at": 0.0, "date": None, "ok": False})
    yield
    server._HIST_PROBE_CACHE.update({"at": 0.0, "date": None, "ok": False})


def test_skips_weekend_and_finds_last_friday(monkeypatch):
    """今天周一(12-21) 只有周五(12-18) 有归档 → 命中 12-18, 不试周六日."""
    seen = []

    def fake(date):
        seen.append(date)
        return {"date": date} if date == "2026-12-18" else None

    monkeypatch.setattr(server, "fetch_github_history", fake)
    date, ok = server.probe_github_history(today=datetime.date(2026, 12, 21))
    assert (date, ok) == ("2026-12-18", True)
    assert "2026-12-19" not in seen and "2026-12-20" not in seen
    assert seen[0] == "2026-12-21"


def test_falls_back_when_nothing_found(monkeypatch):
    monkeypatch.setattr(server, "fetch_github_history", lambda d: None)
    date, ok = server.probe_github_history(today=datetime.date(2026, 12, 21))
    assert (date, ok) == (None, False)


def test_result_is_cached(monkeypatch):
    calls = []

    def fake(date):
        calls.append(date)
        return {"date": date}

    monkeypatch.setattr(server, "fetch_github_history", fake)
    server.probe_github_history(today=datetime.date(2026, 12, 21))
    n = len(calls)
    server.probe_github_history(today=datetime.date(2026, 12, 21))
    assert len(calls) == n, "第二次探测应命中缓存, 不再发请求"


def test_holiday_gap_still_recovers(monkeypatch):
    """连续假期: 最近 3 个工作日都没归档 → 继续往前试到第 4 个."""
    have = {"2026-10-09"}   # 假设 10-01~10-08 长假

    def fake(date):
        return {"date": date} if date in have else None

    monkeypatch.setattr(server, "fetch_github_history", fake)
    date, ok = server.probe_github_history(today=datetime.date(2026, 10, 9), days=5)
    assert (date, ok) == ("2026-10-09", True)
