#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略登记表 —— 系统的「单一事实源」：所有策略的逻辑/分级/期望值/阶段适配都在此声明。

2026-12-28 改造（J_S1 返工）：
  - J_S1 的 8620 笔证据已被仓库自己（docs/优点融合方案-20261221.md §3.7）判为
    「不可引用、已证伪」；干净口径小样（P2-10）也未过验收。
  - 因此 J_S1 立即降级：tier=watch、status=观察 · 未验证、ev_verified=False。
  - 铁律落地：ev_verified=False → engine 不得把它放进买入级（证据闸门）。
  - 口径统一到 strategies/j_s1_spec.py（v2），不再各处各写一套。

字段：
  id, name, source, tier(buy/watch/factor/veto), logic, ev, ev_verified, phases, impl, status
铁律：ev_verified=False 的一律不得进买入级；未核实(ev=None)不得臆造。
"""

PHASES = ["冰点", "复苏", "发酵", "亢奋", "退潮"]
PHASE_POS_CAP = {"冰点": 0, "复苏": 33, "发酵": 60, "亢奋": 0, "退潮": 0, "未知": 0}

# 生产阶段（run_all.classify_phase）→ 钧哥 5 阶段
# 冰点/退潮 → 冰点（停）；分歧期 → 退潮（高位炸板分歧，防守）；
# 震荡期 → 复苏（轻仓）；主升期 → 发酵（最高板≥7 且炸板率<61% 的主升段）；
# 回暖期 → 复苏（未确认的修复段，轻仓）。
PHASE_ALIAS = {
    "冰点/退潮": "冰点",
    "分歧期": "退潮",
    "震荡期": "复苏",
    "主升期": "发酵",
    "回暖期": "复苏",
}


def canonical_phase(phase):
    """把任意阶段名归一为钧哥 5 阶段；未知返回 None（调用方按 0% 处理）。"""
    if phase in PHASES:
        return phase
    return PHASE_ALIAS.get(phase)


REGISTRY = {
    # ===== J_S1：观察 · 未验证（不得进买入级）=====
    "J_S1": dict(name="S1龙虎榜左侧", source="junge_ledger", tier="watch", status="观察 · 未验证",
                 logic="v2 统一口径：主板；T 日龙虎榜净买>0 ∩ 左侧(价<15 或 距250日高>60% 或 缩量<0.8 三选一) "
                       "∩ 近5个交易日无涨停 ∩ 非停牌；D+1 开盘买、高开>1%放弃、停牌不买（执行/回测层）；"
                       "持5个交易日（D+5 收盘）；自 D+2 起 -10% 止损（T+1 合规）",
                 ev="未验证：8620 笔样本已证伪/不可引用；干净口径 P2-10 未过验收；"
                    "待 v2 干净 T+1 回测（LHB + 前复权 + 去重 + 扣费）结果",
                 ev_verified=False,
                 impl="strategies/j_s1_spec.py（口径） + strategies/engine.py（在线候选） "
                      "+ tools/lhb_store.py（T日龙虎榜净买） + tools/s1_backtest.py（干净回测）",
                 phases={"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"}),

    # ===== S1 的构件（非独立买入）=====
    "F_TDX": dict(name="量价左侧因子", source="landed", tier="factor",
                  logic="距250日高/位置分位/缩量/换手/近5日涨停/左侧布尔（v2：价<15 或 距250高>60% 或 缩量<0.8）",
                  ev=None, ev_verified=False,
                  impl="strategies/tdx_factors", phases={p: "因子" for p in PHASES}),
    "F_CONCEPT": dict(name="板块共振", source="landed", tier="factor",
                      logic="行业/地域/产业链同板块候选扎堆", ev=None, ev_verified=False,
                      impl="strategies/concept", phases={p: "因子" for p in PHASES}),
    "V_EVENT": dict(name="事件排雷", source="landed", tier="veto",
                    logic="硬雷一票否决；大额解禁caution；缺数据不当安全", ev=None, ev_verified=False,
                    impl="strategies/event_veto", phases={p: "否决闸" for p in PHASES}),
}


def by_phase(phase):
    """给定阶段，返回 {tier: [(id, 动作)]}（启用的条目动作非'停/禁'）。"""
    canon = canonical_phase(phase) or phase
    out = {}
    for sid, s in REGISTRY.items():
        act = s["phases"].get(canon, "停")
        if act in ("停", "禁"):
            continue
        out.setdefault(s["tier"], []).append((sid, act))
    return out


def buy_tier_in(phase):
    """该阶段可下单级 = tier==buy 且 ev_verified 且动作∈(主/辅)。"""
    return [sid for sid, act in by_phase(phase).get("buy", [])
            if REGISTRY[sid]["ev_verified"] and act in ("主", "辅")]


def cap(phase):
    canon = canonical_phase(phase)
    return PHASE_POS_CAP.get(canon or "未知", 0)


def table():
    lines = []
    for sid, s in REGISTRY.items():
        ev = "✔" if s["ev_verified"] else "✘"
        lines.append(f"{sid:<14}| {s['tier']:<8}| ev{ev:<2}| {s['source']:<12}| {s['name']}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    ph = sys.argv[1] if len(sys.argv) > 1 else None
    print("=== 策略登记表（J_S1 观察 · 未验证） ===")
    print(table())
    if ph:
        print(f"\n阶段[{ph}] → 规范阶段[{canonical_phase(ph)}] 启用: {by_phase(ph)}")
        print(f"可下单级(buy): {buy_tier_in(ph)}  阶段仓位上限: {cap(ph)}%")
