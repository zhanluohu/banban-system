#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tdx_reader 离线单测：合成 .day / .blk，不依赖真机通达信目录。"""
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import tdx_reader as tdx  # noqa: E402


def _write_day(path, records):
    """records: list[(date_int, o, h, l, c, amt, vol)]，价格已是「分」整数。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        for d, o, h, l, c, amt, vol in records:
            f.write(struct.pack("<IIIIIfII", d, o, h, l, c, amt, vol, 0))


def test_market_and_bare_code():
    assert tdx.market_of("600519") == "sh"
    assert tdx.market_of("000001") == "sz"
    assert tdx.market_of("sh600519") == "sh"
    assert tdx.market_of("600519.SH") == "sh"
    assert tdx.bare_code("sh600519") == "600519"
    assert tdx.bare_code("000001.SZ") == "000001"


def test_read_day_and_pit(tmp_path, monkeypatch):
    root = str(tmp_path)
    recs = [
        (20210802, 166400, 175598, 162072, 175500, 1.65e10, 9740065),
        (20210803, 173000, 176899, 168880, 174930, 9.44e9, 5437475),
        (20261218, 149000, 152200, 148660, 151644, 5.04e9, 3347004),
        (20261221, 151717, 152650, 149210, 150093, 4.39e9, 2917421),
    ]
    _write_day(os.path.join(root, "vipdoc", "sh", "lday", "sh600519.day"), recs)
    monkeypatch.setattr(tdx, "ROOT", root)
    bars = tdx.read_day("600519")
    assert len(bars) == 4
    assert bars[0]["date"] == "2021-08-02"
    assert bars[-1]["close"] == 1500.93
    assert bars[-1]["vol"] == 2917421
    # PIT：截止 2026-12-18 应只含 3 根（排除 12-21）
    pit = tdx.bars_until("600519", "2026-12-18")
    assert [b["date"] for b in pit] == ["2021-08-02", "2021-08-03", "2026-12-18"]


def test_missing_file_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(tdx, "ROOT", str(tmp_path))
    assert tdx.read_day("999999") is None   # 缺文件 ≠ 空列表


def test_read_blk_parses_codes(tmp_path):
    p = tmp_path / "test.blk"
    p.write_bytes("1999999\r\n1600519\r\n0000001\r\n1601318\r\n".encode("gbk"))
    codes = tdx.read_blk(str(p))
    assert codes == ["600519", "000001", "601318"]


def test_read_blk_missing_returns_empty(tmp_path):
    assert tdx.read_blk(str(tmp_path / "nope.blk")) == []
