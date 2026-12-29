#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""strategies 包离线单测（打桩 store / tdx，不联网、不依赖真机）。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from strategies import chip_fund, event_veto, tdx_factors, engine  # noqa: E402
import tdx_reader as tdx_mod  # noqa: E402


# ---- chip_fund --------------------------------------------------------------
def test_chip_fund_requires_decline_and_profit(monkeypatch):
    monkeypatch.setattr(chip_fund.store, "holdernum_series", lambda c, t=None: {
        "A": [{"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 500000},
              {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 420000}],
        "B": [{"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 200000},
              {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 260000}],  # 户数增→剔除
    }.get(c))
    monkeypatch.setattr(chip_fund.store, "mainind",
                        lambda c, t=None: {"EPSJB": 2.0, "REPORT_DATE": "2026-09-30"})
    board = chip_fund.scan(["A", "B"], "2026-12-22", min_periods=1)
    assert [b["code"] for b in board] == ["A"]
    assert board[0]["holder_chg_avg_pct"] > 0  # 户数减少=正值


def test_chip_fund_skips_loss_and_missing(monkeypatch):
    monkeypatch.setattr(chip_fund.store, "holdernum_series", lambda c, t=None: [
        {"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 500000},
        {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 400000}])
    monkeypatch.setattr(chip_fund.store, "mainind",
                        lambda c, t=None: {"EPSJB": -1.0, "REPORT_DATE": "2026-09-30"})
    assert chip_fund.scan(["X"], "2026-12-22") == []  # 亏损不入选


# ---- event_veto -------------------------------------------------------------
def test_event_veto_hard_tag_kills(monkeypatch):
    monkeypatch.setattr(event_veto.store, "lifts", lambda c, t=None, w=30: [])
    monkeypatch.setattr(event_veto.store, "announcements", lambda c, t=None, s=None: [
        {"hard": ["立案"], "soft": [], "disclosure_date": "2026-12-01"}])
    r = event_veto.check("R", "2026-12-22")
    assert r["veto"] and r["level"] == "high" and "立案" in r["hard_tags"]


def test_event_veto_lift_is_caution_not_veto(monkeypatch):
    monkeypatch.setattr(event_veto.store, "lifts", lambda c, t=None, w=30: [
        {"FREE_DATE": "2027-01-05", "LIFT_MARKET_CAP": 80000.0}])
    monkeypatch.setattr(event_veto.store, "announcements", lambda c, t=None, s=None: [])
    r = event_veto.check("L", "2026-12-22")
    assert not r["veto"] and r["level"] == "caution" and r["lift_mv_wan"] > 0


def test_event_veto_missing_data_not_safe(monkeypatch):
    monkeypatch.setattr(event_veto.store, "lifts", lambda c, t=None, w=30: None)
    monkeypatch.setattr(event_veto.store, "announcements", lambda c, t=None, s=None: None)
    r = event_veto.check("N", "2026-12-22")
    assert not r["veto"] and r["has_data"] is False  # 缺数据≠安全，交调用方降级


# ---- tdx_factors ------------------------------------------------------------
def test_tdx_factors_left_and_shrink(monkeypatch):
    # 高位崩到低位后横住 + 今日缩量 → 左侧/缩量成立
    bars = []
    hi = 100.0
    for i in range(260):
        px = hi * (1.4 if i < 200 else 0.3)  # 前段高位, 后段跌到低位并横住
        bars.append({"date": f"20{i//365:02d}", "open": px, "high": px,
                     "low": px, "close": px, "amount": 1e8, "vol": 1000})
    bars[-1]["vol"] = 300  # 缩量
    monkeypatch.setattr(tdx_factors.tdx, "bars_until", lambda c, t=None, root=None: bars)
    f = tdx_factors.compute_factors("Z", "2099-12-31")
    assert f["status"] == "ok"
    assert f["left_side"] is True and f["dist_high_250_pct"] > 60
    assert f["shrink"] is True


def test_tdx_factors_insufficient(monkeypatch):
    monkeypatch.setattr(tdx_factors.tdx, "bars_until", lambda c, t=None, root=None: [
        {"date": "2026-01-01", "open": 1, "high": 1, "low": 1, "close": 1,
         "amount": 1, "vol": 1}])
    assert tdx_factors.compute_factors("Z", "2026-12-22")["status"] == "insufficient"


# ---- engine 阶段门控 --------------------------------------------------------
def test_engine_phase_gate_moves_buy_to_watch(monkeypatch):
    # v2：证据闸门默认关闭 → 先临时把 J_S1 置为已验证，单独验证阶段门控
    monkeypatch.setitem(engine.registry.REGISTRY["J_S1"], "ev_verified", True)
    monkeypatch.setattr(engine, "_lhb_net", lambda c, t: {"net_wan": 100.0, "source": "lhb"})
    monkeypatch.setattr(engine, "_assess", lambda c, t, seat: {
        "code": c, "tier": "buy", "matched": ["S1_龙虎榜左侧"], "reasons": ["席位净买>0"],
        "factors": {"status": "ok"}, "factor_date": "2026-12-22"})
    r_fer = engine.run(["600000"], "2026-12-22", phase="发酵")
    assert r_fer["position_cap_pct"] == 60
    assert r_fer["phase_position_cap_pct"] == 60
    assert [x["code"] for x in r_fer["buy"]] == ["600000"]
    r_cold = engine.run(["600000"], "2026-12-22", phase="冰点")
    assert r_cold["position_cap_pct"] == 0
    assert r_cold["buy"] == [] and [x["code"] for x in r_cold["watch"]] == ["600000"]


def test_engine_veto_excluded(monkeypatch):
    monkeypatch.setattr(engine, "_lhb_net", lambda c, t: None)
    monkeypatch.setattr(engine, "_assess", lambda c, t, seat: {
        "code": c, "tier": "veto", "reasons": ["硬雷:立案"], "hard_tags": ["立案"]})
    r = engine.run(["000001"], "2026-12-22", phase="复苏")
    assert r["counts"]["veto"] == 1 and r["buy"] == []


def test_engine_no_candidates():
    r = engine.run([], "2026-12-22", phase="复苏")
    assert r["status"] == "no_candidates"


# ---- 退市/ST 安全闸（修复回归锁定）----
def test_st_delist_filter(monkeypatch):
    monkeypatch.setattr(tdx_mod, "load_names", lambda root=None: {"002759": "ST天际", "000078": "ST海王", "600519": "贵州茅台"})
    monkeypatch.setattr(tdx_mod, "_NAMES_CACHE", {}, raising=False)
    assert tdx_mod.is_st_or_delist("002759") is True
    assert tdx_mod.is_st_or_delist("600519") is False


def test_screen_safety_drops_delisting(monkeypatch):
    # 模拟一只 0.5元/微市值 的"垃圾筑底"，应被 _safety_ok 拒绝
    f_bad = {"code": "X", "name": None, "close": 0.5, "mv_yi": 3.0, "amt20_wan": 500.0, "rebound60": 1.0}
    f_ok = {"code": "Y", "name": "正常股", "close": 9.0, "mv_yi": 45.0, "amt20_wan": 8000.0, "rebound60": 1.2}
    import screen_day
    assert screen_day._safety_ok(f_bad) is False
    assert screen_day._safety_ok(f_ok) is True
