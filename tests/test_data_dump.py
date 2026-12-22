#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data_dump 离线单测（不联网，纯逻辑 + 打桩）。"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import data_dump as dd  # noqa: E402


def test_secucode():
    assert dd.secucode("600519") == "600519.SH"
    assert dd.secucode("688981") == "688981.SH"
    assert dd.secucode("000001") == "000001.SZ"
    assert dd.secucode("300750") == "300750.SZ"


def test_is_mainboard():
    assert dd.is_mainboard("600519")
    assert dd.is_mainboard("000001")
    assert dd.is_mainboard("002415")
    assert not dd.is_mainboard("300750")   # 创业板
    assert not dd.is_mainboard("688981")   # 科创板
    assert not dd.is_mainboard("830799")   # 北交所


def test_validate_counts_and_years():
    rows = [
        {"END_DATE": "2026-05-28 00:00:00", "TOTAL_SHARES": 1250081601},
        {"END_DATE": "2025-09-01 00:00:00", "TOTAL_SHARES": 1252270215},
        {"END_DATE": "2024-01-01 00:00:00", "TOTAL_SHARES": None},  # 脏: 必填为 None
    ]
    ok, bad, years = dd.validate(rows, ["END_DATE", "TOTAL_SHARES"])
    assert ok == 2 and bad == 1
    assert years == ["2025", "2026"]


def test_validate_announce_pit_date():
    rows = [{"title": "立案告知书", "disclosure_date": "2026-01-05"}]
    ok, bad, years = dd.validate(rows, ["title", "disclosure_date"])
    assert ok == 1 and years == ["2026"]


def test_busy_detection():
    assert dd._busy({"code": 9701, "message": "服务器繁忙"})
    assert not dd._busy({"code": 9501, "message": "报表配置不存在"})
    assert not dd._busy({"result": {"data": []}})


def test_resume_skips_ok_keeps_error(tmp_path, monkeypatch):
    monkeypatch.setattr(dd, "OUT", str(tmp_path))
    good = {"code": "600519", "dataset": "equity", "status": "ok", "rows": 3,
            "ok": 3, "bad": 0, "years": ["2026"], "data": [{}] * 3}
    os.makedirs(os.path.dirname(dd.path_of("equity", "600519")), exist_ok=True)
    with open(dd.path_of("equity", "600519"), "w", encoding="utf-8") as f:
        json.dump(good, f)
    # dump_one 会读到 status=ok 直接跳过（不触网），返回原记录
    class A:
        sleep = 0.0; ann_start = "2021-01-01"; ann_end = "2026-12-31"; concept = "BK0707"
    out = dd.dump_one("600519", ["equity"], A())
    assert out["equity"]["status"] == "ok" and out["equity"]["rows"] == 3


def test_announce_classify_uses_risk_scan():
    # 命中 risk_scan HARD 词 -> hard 标签（唯一真源）
    tags = dd.classify_title("关于收到证监会立案调查通知书的公告")
    assert any(lv == "hard" for lv, _ in tags)
    # 撤销语境不算硬雷
    tags2 = dd.classify_title("关于撤销退市风险警示的公告")
    assert not any(lv == "hard" for lv, _ in tags2)
