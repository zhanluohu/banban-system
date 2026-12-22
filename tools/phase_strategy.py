#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钧哥天下无双 · 阶段自适应策略选择器

把 钧哥Harness/台账.md 里【已回测验证】的「策略 × 市场阶段」结论固化成可执行选择器。
所有 EV/胜率数字都标注台账来源，不编造；席位跟单按台账「席位信号验证」+ 外部共识
（赵老哥「龙虎榜不能当买入参考」）判为「仅因子、不买入」。

用法：
  python3 tools/phase_strategy.py --phase 复苏
  python3 tools/phase_strategy.py --market rate=75 max_board=2 up_ratio=0.3   # 自动判阶段
铁律：以上为纪律工具输出，不构成投资建议。
"""
import argparse

# 钧哥 5 阶段（台账 动态看盘 + 阶段周期回测 2026-12-02）
PHASES = ["冰点", "复苏", "发酵", "亢奋", "退潮"]

# 阶段仓位上限（台账：复苏33% / 发酵60% / 亢奋退潮冰点禁开仓）
PHASE_POS_CAP = {"冰点": 0, "复苏": 33, "发酵": 60, "亢奋": 0, "退潮": 0}

# 阶段持续与转移（台账 阶段周期回测：1290 天中位天数）
PHASE_MEDIAN_DAYS = {"冰点": 1, "复苏": 2, "发酵": 1, "亢奋": 1, "退潮": None}
PHASE_NEXT_HINT = {"亢奋": "64%→复苏 32%→发酵", "发酵": "81%→复苏", "复苏": "60%→发酵"}

# 策略库：logic + 台账回测 EV + 各阶段适配 + 是否买入级
STRATEGIES = {
    "S1_龙虎榜左侧": {
        "buy": True,
        "logic": "龙虎榜净买入>0（0~200万档最优85.3%）+ 左侧（价<15 / 距250高>60% / 缩量<0.8）"
                 "+ 近5日无涨停 + 非停牌；D+1开盘买，高开>1%放弃，持5天，止损10%",
        "ev": "+12.71%/笔 胜率~78%（台账 2026-12-02 尾部风控 exec_samples 8620笔；2024/25/26 三年均+12%）",
        "phase": {"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"},
        "why": "唯一正期望主链；亢奋期追高必套（科蓝事故），冰点/退潮无承接",
    },
    "融合F8": {
        "buy": True,
        "logic": "S1∪二波∪走势阶段∪市场阶段 并集 − 加速见顶 − 只做走势筑底/下跌",
        "ev": "验证 82.1%/+14.19%（1460笔，台账 2026-12-02 融合回测最优）",
        "phase": {"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"},
        "why": "并集提覆盖，筑底/下跌限定把追高票挡在外面",
    },
    "筑底资金": {
        "buy": True,
        "logic": "个股走势阶段=筑底 ∩ 龙虎榜资金确认",
        "ev": "86.5%/+14.92%（238万样本，台账 2026-12-02 走势阶段回测最强）",
        "phase": {"冰点": "停", "复苏": "主", "发酵": "辅", "亢奋": "禁", "退潮": "停"},
        "why": "筑底+资金是所有阶段维度里最强组合；见顶阶段直接排除",
    },
    "龙头接力_乌江赵": {
        "buy": False,  # 只作证据/观察，不下单（台账裁定 + 需盘中排队优势）
        "logic": "只做板块最强/辨识度最高（乌江望月）；二板定龙头（赵老哥）；打板需排队通道",
        "ev": "T+1跟单全负（台账 2026-12-02 游资蒸馏）；亢奋期唯一相对正 +1.45%（123笔）但需盘中执行优势",
        "phase": {"冰点": "禁", "复苏": "谨慎", "发酵": "关注", "亢奋": "⚠️相对正", "退潮": "灾难"},
        "why": "普通人复刻不了其盘中优势；只作资金/题材因子输入，不独立成买入",
    },
    "席位跟单": {
        "buy": False,
        "logic": "知名游资席位净买入（乌江望月/章盟主/作手新一…）",
        "ev": "T+1 胜率 39-44%、EV≈0（台账 2026-12-02 席位信号验证）；外部共识『龙虎榜不能当买入参考』",
        "phase": {p: "仅因子" for p in PHASES},
        "why": "对次日涨跌无预测力，剔除沪股通/机构后更差；只作 S1/融合 的资金加分项",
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
    """给定阶段，返回启用策略 + 动作 + 仓位上限 + 结论。"""
    cap = PHASE_POS_CAP.get(phase, 0)
    enabled, evidence = [], []
    for name, s in STRATEGIES.items():
        act = s["phase"].get(phase, "停")
        if act in ("主", "辅", "关注", "谨慎", "⚠️相对正"):
            (enabled if s["buy"] else evidence).append((name, act))
    return {
        "phase": phase,
        "position_cap_pct": cap,
        "buy_strategies": enabled,
        "evidence_only": evidence,
        "median_days": PHASE_MEDIAN_DAYS.get(phase),
        "next_phase_hint": PHASE_NEXT_HINT.get(phase, ""),
        "verdict": _verdict(phase, cap, enabled),
    }


def _verdict(phase, cap, enabled):
    if cap == 0:
        return f"{phase}期：仓位上限 0%，不开仓（空仓也是操作）。仅观察，不买入。"
    names = "、".join(n for n, _ in enabled) or "无"
    return f"{phase}期：仓位上限 {cap}%，买入级启用【{names}】；席位/龙头接力仅作因子/证据，不独立下单。"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=PHASES)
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
    print(f"\n=== 阶段自适应策略选择 · {phase} ===")
    print(f"结论：{r['verdict']}")
    print(f"阶段中位持续：{r['median_days']} 天  明日倾向：{r['next_phase_hint'] or '—'}")
    print("\n买入级：")
    for name, act in r["buy_strategies"]:
        s = STRATEGIES[name]
        print(f"  [{act}] {name}\n        逻辑: {s['logic']}\n        依据: {s['ev']}")
    print("仅因子/证据（不下单）：")
    for name, act in r["evidence_only"]:
        print(f"  [{act}] {name} — {STRATEGIES[name]['ev']}")
    print("\n以上为纪律工具输出，不构成投资建议。")


if __name__ == "__main__":
    main()
