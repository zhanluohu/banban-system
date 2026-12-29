#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""lhb_store 读取层单测：月文件/日文件/聚合文件、优先级、缺数据 None 语义。"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import lhb_store  # noqa: E402


def _setup(tmp_path, monkeypatch):
    d = tmp_path / "lhb"
    d.mkdir()
    monkeypatch.setenv("BANBAN_LHB_DIR", str(d))
    monkeypatch.setattr(lhb_store, "_DEFAULT_DIR", str(tmp_path / "nonexistent"))
    lhb_store.clear_cache()
    return d


def test_monthly_file(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch)
    (d / "lhb_20250101_20250131.json").write_text(json.dumps({
        "20250116": {"000001": {"name": "平安银行", "net": 123.0},
                     "000002": {"name": "万科A", "net": -5.0}},
    }, ensure_ascii=False), encoding="utf-8")
    assert lhb_store.net_on("000001", "20250116") == 123.0
    assert lhb_store.net_on("000001", "2025-01-16") == 123.0
    assert lhb_store.positive_codes("20250116") == ["000001"]
    assert lhb_store.positive_codes("20250117") is None
    assert lhb_store.net_on("000003", "20250116") is None
    assert lhb_store.names_on("20250116") == {"000001": "平安银行", "000002": "万科A"}


def test_daily_and_factors_and_priority(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch)
    # 聚合文件（优先级最低）
    (d / "factors.json").write_text(json.dumps({"lhb": {
        "2026-12-28": {"000001": 100.0, "600000": 50.0, "300001": 10.0},
    }}), encoding="utf-8")
    assert lhb_store.net_on("000001", "20261228") == 100.0
    # 月文件覆盖聚合文件
    (d / "lhb_20261201_20261231.json").write_text(json.dumps({
        "20261228": {"000001": {"name": "A", "net": 200.0}},
    }, ensure_ascii=False), encoding="utf-8")
    lhb_store.clear_cache()
    assert lhb_store.net_on("000001", "20261228") == 200.0
    # 日文件覆盖月文件
    (d / "lhb_20261228.json").write_text(json.dumps({
        "date": "20261228", "total": 2, "items": {
            "000001": {"name": "A", "net": 300.0},
            "600000": {"name": "B", "net": -1.0},
        }}, ensure_ascii=False), encoding="utf-8")
    lhb_store.clear_cache()
    assert lhb_store.net_on("000001", "20261228") == 300.0
    assert lhb_store.net_on("600000", "20261228") == -1.0
    pos = lhb_store.positive_codes("20261228")
    assert pos == ["000001"]
    # mainboard_only 过滤
    assert lhb_store.positive_codes("20261228", mainboard_only=True) == ["000001"]


def test_empty_day_is_empty_list_not_none(tmp_path, monkeypatch):
    d = _setup(tmp_path, monkeypatch)
    (d / "factors.json").write_text(json.dumps({"lhb": {
        "2026-12-28": {"000001": -1.0},
    }}), encoding="utf-8")
    assert lhb_store.positive_codes("20261228") == []
