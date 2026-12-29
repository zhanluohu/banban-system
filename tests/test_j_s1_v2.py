#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""J_S1 v2 改造回归：阶段映射 / 证据闸门 / 数据新鲜度闸门 / 统一规则 / LHB 数据源。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import phase_strategy as ps             # noqa: E402
from strategies import engine, registry, j_s1_spec as spec, tdx_factors  # noqa: E402


# ---- 阶段映射（生产 5 阶段 → 钧哥 5 阶段）------------------------------------
def test_production_phase_mapping():
    cases = {
        "冰点/退潮": ("冰点", 0),
        "分歧期": ("退潮", 0),
        "震荡期": ("复苏", 33),
        "主升期": ("发酵", 60),
        "回暖期": ("复苏", 33),
    }
    for raw, (canon, cap) in cases.items():
        sel = ps.select(raw)
        assert sel["phase"] == canon, (raw, sel)
        assert sel["phase_input"] == raw
        assert sel["position_cap_pct"] == cap, (raw, cap, sel)
        # ev_verified=False → 不出现买入级；结论不得说"可下单"
        assert sel["buy_strategies"] == [], sel
        assert "可下单" not in sel["verdict"]
        if cap > 0:
            assert [n for n, _ in sel["evidence_only"]] == ["S1_龙虎榜左侧"]
        else:
            assert sel["evidence_only"] == []


def test_canonical_phases_pass_through():
    for p in ps.PHASES:
        sel = ps.select(p)
        assert sel["phase"] == p
        assert sel["phase_input"] == p


def test_unknown_phase_fail_closed():
    sel = ps.select("某未知阶段")
    assert sel["phase"] is None
    assert sel["position_cap_pct"] == 0
    assert sel["buy_strategies"] == []
    assert "0%" in sel["verdict"]


def test_registry_downgraded():
    s = registry.REGISTRY["J_S1"]
    assert s["ev_verified"] is False
    assert s["tier"] != "buy"
    assert "观察" in s["status"]
    for p in list(ps.PHASES) + list(ps.PHASE_ALIAS):
        assert registry.buy_tier_in(p) == []


# ---- 证据闸门 / 数据新鲜度闸门 ------------------------------------------------
def test_evidence_gate_blocks_buy(monkeypatch):
    # 默认 ev_verified=False：即使阶段 cap>0、数据新鲜、个股命中，也不能 buy
    monkeypatch.setattr(engine, "_lhb_net", lambda c, t: {"net_wan": 100.0, "source": "lhb"})
    monkeypatch.setattr(engine, "_assess", lambda c, t, seat: {
        "code": c, "tier": "buy", "matched": ["S1_龙虎榜左侧"], "reasons": [],
        "factors": {"status": "ok"}, "factor_date": "2026-12-22"})
    r = engine.run(["600000"], "2026-12-22", phase="发酵", candidate_source="lhb_net_positive")
    assert r["phase"] == "发酵"
    assert r["phase_position_cap_pct"] == 60
    assert r["effective_position_cap_pct"] == 0
    assert r["position_cap_pct"] == 0
    assert r["buy"] == [] and [x["code"] for x in r["watch"]] == ["600000"]
    assert r["gates"]["phase"]["pass"] is True
    assert r["gates"]["evidence"]["pass"] is False
    assert r["gates"]["data_freshness"]["pass"] is True
    assert "证据闸门未通过" in r["verdict"]


def test_data_freshness_gate_blocks_buy(monkeypatch):
    monkeypatch.setitem(engine.registry.REGISTRY["J_S1"], "ev_verified", True)
    monkeypatch.setattr(engine, "_lhb_net", lambda c, t: {"net_wan": 100.0, "source": "lhb"})
    monkeypatch.setattr(engine, "_assess", lambda c, t, seat: {
        "code": c, "tier": "buy", "matched": ["S1_龙虎榜左侧"], "reasons": [],
        "factors": {"status": "ok"}, "factor_date": "2026-12-22"})
    r = engine.run(["600000"], "2026-12-28", phase="发酵")
    assert r["buy"] == []
    assert r["effective_position_cap_pct"] == 0
    assert r["phase_position_cap_pct"] == 60
    assert r["gates"]["data_freshness"]["pass"] is False
    assert r["gates"]["data_freshness"]["factor_asof"] == "2026-12-22"
    assert "数据闸门未通过" in r["verdict"]


def test_recovery_phase_maps_and_can_buy_when_verified_and_fresh(monkeypatch):
    monkeypatch.setitem(engine.registry.REGISTRY["J_S1"], "ev_verified", True)
    monkeypatch.setattr(engine, "_lhb_net", lambda c, t: {"net_wan": 100.0, "source": "lhb"})
    monkeypatch.setattr(engine, "_assess", lambda c, t, seat: {
        "code": c, "tier": "buy", "matched": ["S1_龙虎榜左侧"], "reasons": [],
        "factors": {"status": "ok"}, "factor_date": "2026-12-22"})
    r = engine.run(["600000"], "2026-12-22", phase="回暖期")
    assert r["phase"] == "复苏"
    assert r["phase_input"] == "回暖期"
    assert r["phase_position_cap_pct"] == 33
    assert r["position_cap_pct"] == 33
    assert [x["code"] for x in r["buy"]] == ["600000"]


# ---- 统一规则：左侧 OR / 涨停 / LHB / 主板 / 新鲜度 ---------------------------
def _stub_assess(monkeypatch, fac_over=None, lhb=None, code="000001", target="2026-12-22"):
    base = {
        "status": "ok", "date": target, "close": 10.0,
        "dist_high_250_pct": 20.0, "pos_pct_250": 50.0, "vol_ratio_20": 1.2,
        "limit_up_5d": 0, "left_side": True, "shrink": False, "below_15": True,
        "ret_20d": 1.0, "turnover_pct": 5.0, "industry": "x", "region": "y",
    }
    if fac_over:
        base.update(fac_over)
    monkeypatch.setattr(engine.tdx, "is_st_or_delist", lambda c, **kw: False)
    monkeypatch.setattr(engine.tdx, "name_of", lambda c, **kw: "测试")
    monkeypatch.setattr(engine.event_veto, "check", lambda c, t: {
        "veto": False, "level": "none", "reasons": [], "hard_tags": [],
        "next_lift": {}, "lift_mv_wan": 0, "has_data": True})
    monkeypatch.setattr(engine.tdx_factors, "compute_factors", lambda c, t: dict(base))
    return engine._assess(code, target, lhb)


def test_rule_left_or_shrink_only(monkeypatch):
    # 价不低、距高不足 60%，但量比 < 0.8 → 左侧成立
    r = _stub_assess(monkeypatch, {"below_15": False, "dist_high_250_pct": 20.0,
                                   "vol_ratio_20": 0.7, "shrink": True},
                     lhb={"net_wan": 500.0})
    assert r["tier"] == "buy"
    assert "S1_龙虎榜左侧" in r["matched"]


def test_rule_pos_rank_not_part_of_left(monkeypatch):
    # 250 日分位低、但价不低/距高不足/不缩量 → 左侧不成立（旧版会把 pos<=30 算进 left）
    r = _stub_assess(monkeypatch, {"below_15": False, "dist_high_250_pct": 20.0,
                                   "vol_ratio_20": 1.2, "shrink": False,
                                   "pos_pct_250": 10.0, "left_side": False},
                     lhb={"net_wan": 500.0})
    assert r["tier"] == "watch"
    assert r["matched"] == []


def test_rule_limit_up_blocks(monkeypatch):
    r = _stub_assess(monkeypatch, {"limit_up_5d": 1}, lhb={"net_wan": 500.0})
    assert r["tier"] == "watch"
    assert any("近5日涨停" in x for x in r["reasons"])


def test_rule_lhb_required(monkeypatch):
    r_none = _stub_assess(monkeypatch, lhb=None)
    assert r_none["tier"] == "watch"
    assert any("龙虎榜净买数据缺" in x for x in r_none["reasons"])
    r_neg = _stub_assess(monkeypatch, lhb={"net_wan": -5.0})
    assert r_neg["tier"] == "watch"
    assert any("不满足净买>0" in x for x in r_neg["reasons"])


def test_rule_non_mainboard_blocked(monkeypatch):
    r = _stub_assess(monkeypatch, code="300001", lhb={"net_wan": 500.0})
    assert r["tier"] == "watch"
    assert any("非主板" in x for x in r["reasons"])


def test_rule_stale_factor_blocked(monkeypatch):
    # 目标日 12-28，因子只到 12-22 → 不得 buy
    r = _stub_assess(monkeypatch, fac_over={"date": "2026-12-22"},
                     lhb={"net_wan": 500.0}, target="2026-12-28")
    assert r["tier"] == "watch"
    assert r["data_stale"] is True
    assert any("行情未更新" in x for x in r["reasons"])


def test_lhb_net_uses_store(monkeypatch):
    monkeypatch.setattr(engine.lhb_data, "net_on", lambda c, t: 12_345_678.0)
    r = engine._lhb_net("000001", "20261228")
    assert r["net_wan"] == 1234.6 and r["source"] == "lhb"
    monkeypatch.setattr(engine.lhb_data, "net_on", lambda c, t: None)
    assert engine._lhb_net("000001", "20261228") is None


def test_sell_plan_unified():
    buy = engine._build_sell_plan({"status": "ok"}, ["S1"], "buy")
    assert buy["hold_days"] == "D+5"
    assert buy["stop_loss_pct"] == spec.STOP_LOSS_PCT == -10
    assert buy["target_gain_pct"] is None
    watch = engine._build_sell_plan({"status": "ok"}, [], "watch")
    assert watch["hold_days"] == "D+5"
    assert "未验证" in watch["basis"]


def test_tdx_factor_left_excludes_pos_rank(monkeypatch):
    # 260 根：前期高位 100、后期 50；close=50（不低价）、距高 50%（不足 60%）、量比 1.0 → 左侧 False
    bars = []
    for i in range(260):
        px = 100.0 if i < 100 else 50.0
        bars.append({"date": f"2025-{1 + i // 30:02d}-{1 + i % 30:02d}",
                     "open": px, "high": px, "low": px, "close": px, "amount": 1e8, "vol": 1000})
    bars[-1]["high"] = 50.0
    monkeypatch.setattr(tdx_factors.tdx, "bars_until", lambda c, t=None, root=None: bars)
    f = tdx_factors.compute_factors("Z", "2099-12-31")
    assert f["status"] == "ok"
    assert f["below_15"] is False and f["dist_high_250_pct"] <= 60
    assert f["left_side"] is False
