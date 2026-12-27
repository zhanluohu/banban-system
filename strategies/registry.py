#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略登记表 —— 系统的「单一事实源」：所有策略的逻辑/分级/期望值/阶段适配都在此声明。

2026-12-27 收敛为**单策略模式**：只保留 J_S1（龙虎榜左侧），它是台账里唯一
ev_verified=True 的正期望主链（+12.71%/笔、胜率~78%）。其余 10 条打板策略
（s1~s11）与融合F8/筑底资金/游资证据级/外部回测/方法论候选条目全部删除——
多轮对话里层层叠加、且已被 250 日回测证伪（-0.72%/笔、胜率 40.8%）。

保留的非策略条目只有 S1 自己要用到的构件：
  F_TDX     通达信量价因子（左侧/缩量/位置/近5日涨停）—— S1 入场条件
  F_CONCEPT 板块共振                                   —— S1 排序加分
  V_EVENT   事件排雷硬闸（硬雷一票否决）               —— S1 前的风控闸

字段：
  id, name, source, tier(buy/factor/veto), logic, ev, ev_verified, phases, impl, status
铁律：ev_verified=False 的一律不得进买入级；未核实(ev=None)不得臆造。
"""

PHASES = ["冰点", "复苏", "发酵", "亢奋", "退潮"]
PHASE_POS_CAP = {"冰点": 0, "复苏": 33, "发酵": 60, "亢奋": 0, "退潮": 0, "未知": 0}

REGISTRY = {
    # ===== 唯一买入级策略 =====
    "J_S1": dict(name="S1龙虎榜左侧", source="junge_ledger", tier="buy", status="唯一主链",
                 logic="龙虎榜净买>0 ∩ 左侧(价<15/距250高>60%/缩量<0.8) ∩ 近5日无涨停 ∩ 非停牌；"
                       "D+1开盘买，高开>1%放弃，持5天，止损10%",
                 ev="+12.71%/笔 胜率~78%（台账2026-12-02尾部风控8620笔，24/25/26均+12%）",
                 ev_verified=True, impl="tools/phase_strategy:STRATEGIES[S1_龙虎榜左侧] + strategies/engine",
                 phases={"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"}),

    # ===== S1 的构件（非独立买入）=====
    "F_TDX": dict(name="量价左侧因子", source="landed", tier="factor",
                  logic="距250高/位置分位/缩量/换手/近5涨停/左侧布尔", ev=None, ev_verified=False,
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
    out = {}
    for sid, s in REGISTRY.items():
        act = s["phases"].get(phase, "停")
        if act in ("停", "禁"):
            continue
        out.setdefault(s["tier"], []).append((sid, act))
    return out


def buy_tier_in(phase):
    """该阶段可下单级 = tier==buy 且 ev_verified 且动作∈(主/辅)。"""
    return [sid for sid, act in by_phase(phase).get("buy", [])
            if REGISTRY[sid]["ev_verified"] and act in ("主", "辅")]


def cap(phase):
    return PHASE_POS_CAP.get(phase, 0)


def table():
    lines = []
    for sid, s in REGISTRY.items():
        ev = "✔" if s["ev_verified"] else "✘"
        lines.append(f"{sid:<14}| {s['tier']:<8}| ev{ev:<2}| {s['source']:<12}| {s['name']}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    ph = sys.argv[1] if len(sys.argv) > 1 else None
    print("=== 策略登记表（单策略：J_S1） ===")
    print(table())
    if ph:
        print(f"\n阶段[{ph}] 启用: {by_phase(ph)}")
        print(f"可下单级(buy): {buy_tier_in(ph)}  仓位上限: {cap(ph)}%")
