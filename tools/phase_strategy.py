#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钧哥天下无双 · 阶段自适应策略选择器（v2，2026-12-28 改造）

- 阶段 / 仓位上限 / 阶段别名 / 策略元数据统一从 strategies/registry.py 读取（单一事实源）。
- 生产阶段名（run_all.classify_phase）通过 PHASE_ALIAS 映射到钧哥 5 阶段：
    冰点/退潮→冰点(0%)、分歧期→退潮(0%)、震荡期→复苏(33%)、主升期→发酵(60%)、回暖期→复苏(33%)。
- 只有 ev_verified=True 的策略才进买入级；J_S1 当前 ev_verified=False → 仅观察/证据。
- 未知阶段 fail-closed：仓位上限 0%。

用法：
  python3 tools/phase_strategy.py --phase 复苏
  python3 tools/phase_strategy.py --phase 回暖期
  python3 tools/phase_strategy.py --market rate=75 max_board=2 up_ratio=0.3   # 自动判阶段
铁律：以上为纪律工具输出，不构成投资建议。
"""
import argparse
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from strategies.registry import (  # noqa: E402
    PHASES, PHASE_POS_CAP, PHASE_ALIAS, canonical_phase, REGISTRY,
)

__all__ = ["PHASES", "PHASE_POS_CAP", "PHASE_ALIAS", "canonical_phase",
           "STRATEGIES", "judge_phase", "select"]

# 阶段持续与转移（台账 阶段周期回测：1290 天中位天数）
PHASE_MEDIAN_DAYS = {"冰点": 1, "复苏": 2, "发酵": 1, "亢奋": 1, "退潮": None}
PHASE_NEXT_HINT = {"亢奋": "64%→复苏 32%→发酵", "发酵": "81%→复苏", "复苏": "60%→发酵"}

# 策略（2026-12-27 收敛为单策略；2026-12-28 降级为观察 · 未验证）
STRATEGIES = {
    "S1_龙虎榜左侧": {
        "buy": bool(REGISTRY["J_S1"]["ev_verified"]),   # False → 不进买入级，仅观察/证据
        "ev_verified": bool(REGISTRY["J_S1"]["ev_verified"]),
        "logic": REGISTRY["J_S1"]["logic"],
        "ev": REGISTRY["J_S1"]["ev"],
        "phase": REGISTRY["J_S1"]["phases"],
        "why": "2026-12-28 联合复核：8620 笔证据已被仓库自己判『不可引用、已证伪』，"
               "干净口径 P2-10 未过验收；v2 口径已统一，待干净 T+1 回测过验收后才可能恢复买入级。",
    },
}


def judge_phase(market):
    """参考实现：用 banban-system 已文档化的情绪阈值映射到钧哥 5 阶段。
    注：钧哥权威判定在 junge-stock/动态看盘.py，本函数仅为独立可跑的代理口径。
    market: rate(炸板率%), max_board(最高连板), up_ratio(上涨占比 0~1)"""
    rate = market.get("rate", 100)
    board = market.get("max_board", 0)
    up = market.get("up_ratio", 0.5)
    if rate >= 72 or board <= 1:
        return "冰点"
    if rate >= 67:
        return "退潮"          # 高位炸板分歧 → 钧哥口径偏退潮/防守
    if rate >= 61:
        return "复苏"
    if board >= 7:
        return "亢奋"
    return "发酵" if up >= 0.6 else "复苏"


def select(phase):
    """给定阶段（生产名或钧哥名），返回启用策略 + 动作 + 阶段仓位上限 + 结论。

    position_cap_pct = 阶段上限（市场温度决定的仓位天花板）；
    是否真的能下单还要看 engine 的证据闸门 / 数据新鲜度闸门。"""
    raw = phase
    canon = canonical_phase(raw)
    if canon is None:
        return {
            "phase": None, "canonical_phase": None, "phase_input": raw,
            "position_cap_pct": 0, "buy_strategies": [], "evidence_only": [],
            "median_days": None, "next_phase_hint": "",
            "verdict": f"未知阶段「{raw}」：映射表无此阶段，按 0% 处理，仅观察。",
        }
    cap = PHASE_POS_CAP.get(canon, 0)
    enabled, evidence = [], []
    for name, s in STRATEGIES.items():
        act = s["phase"].get(canon, "停")
        if act in ("主", "辅", "关注", "谨慎", "⚠️相对正"):
            if s.get("ev_verified"):
                enabled.append((name, act))
            else:
                evidence.append((name, "观察"))
    return {
        "phase": canon, "canonical_phase": canon, "phase_input": raw,
        "position_cap_pct": cap,
        "buy_strategies": enabled,
        "evidence_only": evidence,
        "median_days": PHASE_MEDIAN_DAYS.get(canon),
        "next_phase_hint": PHASE_NEXT_HINT.get(canon, ""),
        "verdict": _verdict(canon, cap, enabled, evidence),
    }


def _verdict(phase, cap, enabled, evidence):
    if cap == 0:
        return f"{phase}期：仓位上限 0%，不开仓（空仓也是操作）。仅观察，不买入。"
    if not enabled:
        ev = "、".join(n for n, _ in evidence) or "无"
        return (f"{phase}期：阶段上限 {cap}%，但没有已验证的买入级策略"
                f"（{ev} 仅观察/未验证）→ 有效仓位 0%，不买入。")
    names = "、".join(n for n, _ in enabled) or "无"
    return f"{phase}期：仓位上限 {cap}%，唯一已验证策略【{names}】可下单。"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", help="阶段名：冰点/复苏/发酵/亢奋/退潮，或生产名 冰点/退潮、分歧期、震荡期、主升期、回暖期")
    ap.add_argument("--market", nargs="*", help="k=v，如 rate=75 max_board=2 up_ratio=0.3")
    args = ap.parse_args()

    if args.phase:
        phase = args.phase
    elif args.market:
        m = {}
        for kv in args.market:
            k, v = kv.split("=", 1)
            m[k] = float(v)
        phase = judge_phase(m)
        print(f"[判阶段] {m} → {phase}")
    else:
        phase = "复苏"

    r = select(phase)
    print(f"\n=== 阶段自适应策略选择 · {phase} → {r['phase']} ===")
    print(f"结论：{r['verdict']}")
    print(f"阶段上限：{r['position_cap_pct']}%   阶段中位持续：{r['median_days']} 天  明日倾向：{r['next_phase_hint'] or '—'}")
    print("\n买入级（已验证）：")
    for name, act in r["buy_strategies"]:
        s = STRATEGIES[name]
        print(f"  [{act}] {name}\n        逻辑: {s['logic']}\n        依据: {s['ev']}")
    if not r["buy_strategies"]:
        print("  （无）")
    if r["evidence_only"]:
        print("仅观察/证据（未验证，不下单）：")
        for name, act in r["evidence_only"]:
            print(f"  [{act}] {name} — {STRATEGIES[name]['ev']}")
    print("\n以上为纪律工具输出，不构成投资建议。")


if __name__ == "__main__":
    main()
