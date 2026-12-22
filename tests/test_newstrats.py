#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""newstrats 离线单测（打桩 dataset_store，不联网、不依赖落盘文件）。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import newstrats as ns  # noqa: E402
import dataset_store as store  # noqa: E402


def test_chip_fund_requires_concentrating_and_profit(monkeypatch):
    # 000001 户数下降 + EPS>0 -> 入选；600519 户数上升 -> 剔除
    monkeypatch.setattr(store, "holdernum_series", lambda c, t=None: {
        "000001": [{"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 500000},
                   {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 400000}],
        "600519": [{"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 200000},
                   {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 250000}],
    }.get(c))
    monkeypatch.setattr(store, "mainind", lambda c, t=None: {"EPSJB": 2.0, "REPORT_DATE": "2026-09-30"})
    board = ns.scan_chip_fund(["000001", "600519"], "2026-12-22")
    assert [b["code"] for b in board] == ["000001"]
    assert board[0]["holder_chg_pct"] < 0


def test_chip_fund_missing_data_is_unknown(monkeypatch):
    monkeypatch.setattr(store, "holdernum_series", lambda c, t=None: None)
    monkeypatch.setattr(store, "mainind", lambda c, t=None: None)
    assert ns.scan_chip_fund(["999999"], "2026-12-22") == []  # 缺数据不当 0


def test_seat_relay_ranks_by_net_buy(monkeypatch):
    monkeypatch.setattr(store, "seat_recent", lambda c, t=None: {
        "A": [{"ONLIST_DATE": "2026-12-20", "TOTAL_NETAMT": 5e6, "BUYER_APPEAR_NUM": 3}],
        "B": [{"ONLIST_DATE": "2026-12-21", "TOTAL_NETAMT": 2e7, "BUYER_APPEAR_NUM": 8}],
    }.get(c))
    board = ns.scan_seat_relay(["A", "B"], "2026-12-22", lookback=7)
    assert board and board[0]["code"] == "B"  # 净买更大者靠前


def test_seat_relay_skips_negative_net(monkeypatch):
    monkeypatch.setattr(store, "seat_recent", lambda c, t=None: [
        {"ONLIST_DATE": "2026-12-20", "TOTAL_NETAMT": -1e6, "BUYER_APPEAR_NUM": 1}])
    assert ns.scan_seat_relay(["X"], "2026-12-22", lookback=7) == []


def test_event_risk_uses_hard_tags(monkeypatch):
    monkeypatch.setattr(store, "lifts", lambda c, t=None, w=30: [])
    monkeypatch.setattr(store, "announcements", lambda c, t=None, s=None: [
        {"hard": ["立案"], "soft": [], "disclosure_date": "2026-12-01"}])
    board = ns.scan_event_risk(["R"], "2026-12-22", ann_days=90)
    assert board and board[0]["risk"] == "high" and "立案" in board[0]["hard_tags"]


def test_build_boards_shape(monkeypatch):
    monkeypatch.setattr(store, "seat_recent", lambda c, t=None: None)
    monkeypatch.setattr(store, "holdernum_series", lambda c, t=None: None)
    monkeypatch.setattr(store, "mainind", lambda c, t=None: None)
    monkeypatch.setattr(store, "lifts", lambda c, t=None, w=30: None)
    monkeypatch.setattr(store, "announcements", lambda c, t=None, s=None: None)
    b = ns.build_boards(["600519"], "2026-12-22")
    assert set(b) == {"asof", "seat_relay", "chip_fund", "event_risk"}
    assert b["asof"] == "2026-12-22"
