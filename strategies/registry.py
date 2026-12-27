#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略登记表 —— 系统的「单一事实源」：所有策略的逻辑/分级/期望值/阶段适配都在此声明。

设计意图：把 docs/策略逻辑全书 的核心元数据代码化，让 engine / best_select / daily_picks
能同源查询，避免"文档一套、代码一套"。改策略只改这里 + 对应 impl。

字段：
  id, name, source(banban/junge_ledger/landed/youzi/external),
  tier(buy/factor/evidence/veto/observe/stop),   # buy=可下单级; 其余皆证据/因子/风控/停推
  logic, ev, ev_verified(bool), phases{阶段:动作}, impl(模块:函数), status
铁律：ev_verified=False 的一律不得进买入级；未核实(ev=None)不得臆造。
"""

PHASES = ["冰点", "复苏", "发酵", "亢奋", "退潮"]
PHASE_POS_CAP = {"冰点": 0, "复苏": 33, "发酵": 60, "亢奋": 0, "退潮": 0, "未知": 0}

REGISTRY = {
    # ===== banban 打板主链（回测负 → 停推·观察，全 tier=stop）=====
    "s1_chase":   dict(name="竞价追板", source="banban", tier="stop", status="停推",
                       logic="主板·炸≤2·连板≤3·封板10:00-14:40·换手≥5·成交≥1亿·独食排除·score≥50",
                       ev=None, ev_verified=False, impl="run_all:strategy1_竞价追板",
                       phases={p: "停" for p in PHASES}),
    "s2_intraday": dict(name="盘中预判(弱6)", source="banban", tier="stop", status="停推",
                        logic="D-1涨停池∪活跃主板·0~5%·弱6信号≥4", ev=None, ev_verified=False,
                        impl="run_all:strategy2_盘中预判", phases={p: "停" for p in PHASES}),
    "s3_eod":     dict(name="尾盘选票", source="banban", tier="stop", status="停推",
                       logic="14:00前封·非一字·市值≤100亿·score≥50→D+1开盘买", ev=None, ev_verified=False,
                       impl="run_all:strategy3_尾盘选票", phases={p: "停" for p in PHASES}),
    "s4_eod_pred": dict(name="尾盘预判(弱8)", source="banban", tier="stop", status="停推",
                        logic="0~5%·未封过·弱8信号≥5", ev=None, ev_verified=False,
                        impl="run_all:strategy4_尾盘预判", phases={p: "停" for p in PHASES}),
    "s5_relay":   dict(name="2板接力", source="banban", tier="stop", status="停推·反证连板不适用",
                       logic="连板=2·炸1~2·换手≥8·10:30前封·市值≤100亿", ev=None, ev_verified=False,
                       impl="run_all:strategy5_2板接力", phases={p: "停" for p in PHASES}),
    "s6_dragon_back": dict(name="龙回头低吸", source="banban", tier="stop", status="停推",
                       logic="D-1涨停池·今日绿盘pct≤0·振幅≤12%", ev=None, ev_verified=False,
                       impl="run_all:strategy6_龙回头", phases={p: "停" for p in PHASES}),
    "s7_charge":  dict(name="冲板预警", source="banban", tier="observe", status="预警不建仓",
                       logic="涨7~9.5%未封·换手≥4·成交≥1亿·打分≥55", ev=None, ev_verified=False,
                       impl="run_all:scan_charge_watch", phases={p: "观察" for p in PHASES}),
    "s8_setup":   dict(name="前日布局", source="banban", tier="stop", status="停推",
                       logic="A龙回头深跌/B堆量2连阳/C炸板回封", ev=None, ev_verified=False,
                       impl="run_all:scan_prev_day_setup", phases={p: "停" for p in PHASES}),
    "s9_weak":    dict(name="弱转强", source="banban", tier="stop", status="停推",
                       logic="今日-5~+5%∩D-1强·振幅<8%·板块共振加分", ev=None, ev_verified=False,
                       impl="run_all:s_weak_turn", phases={p: "停" for p in PHASES}),
    "s10_lhb":    dict(name="龙虎榜次日", source="banban", tier="stop", status="停推",
                       logic="东财龙虎榜主板+市值≤100亿→次日竞价候选", ev=None, ev_verified=False,
                       impl="run_all:scan_dragon_tiger", phases={p: "停" for p in PHASES}),
    "s11_ambush": dict(name="提前埋伏(影子)", source="banban", tier="observe", status="影子",
                       logic="首板前·涨1~9.5%未封·市值≤100亿·换手≥5·板块共振", ev=None, ev_verified=False,
                       impl="run_all:scan_pre_ambush", phases={p: "观察" for p in PHASES}),

    # ===== 钧哥台账已验证（唯一买入级，ev_verified=True）=====
    "J_S1": dict(name="S1龙虎榜左侧", source="junge_ledger", tier="buy", status="正期望主链",
                 logic="龙虎榜净买>0 ∩ 左侧(价<15/距250高>60%/缩量<0.8) ∩ 近5日无涨停 ∩ 非停牌；D+1开盘买,高开>1%放弃,持5,止损10%",
                 ev="+12.71%/笔 胜率~78%（台账2026-12-02尾部风控8620笔，24/25/26均+12%）",
                 ev_verified=True, impl="tools/phase_strategy:STRATEGIES[S1] + strategies/engine",
                 phases={"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"}),
    "J_F8": dict(name="融合F8", source="junge_ledger", tier="buy", status="并集提覆盖",
                 logic="S1∪二波∪走势阶段∪市场阶段 −加速见顶 −只做筑底/下跌",
                 ev="82.1%/+14.19%（1460笔，台账融合最优）", ev_verified=True,
                 impl="tools/phase_strategy:STRATEGIES[融合F8]",
                 phases={"冰点": "停", "复苏": "主", "发酵": "主", "亢奋": "禁", "退潮": "停"}),
    "J_CHIP": dict(name="筑底资金", source="junge_ledger", tier="buy", status="最强组合",
                   logic="走势=筑底 ∩ 龙虎榜资金确认",
                   ev="86.5%/+14.92%（238万样本，台账走势阶段最强）", ev_verified=True,
                   impl="tools/phase_strategy + strategies/chip_fund",
                   phases={"冰点": "停", "复苏": "主", "发酵": "辅", "亢奋": "禁", "退潮": "停"}),

    # ===== 落盘/通达信 因子（非独立买入）=====
    "F_TDX": dict(name="量价左侧因子", source="landed", tier="factor",
                  logic="距250高/位置分位/缩量/换手/近5涨停/左侧布尔", ev=None, ev_verified=False,
                  impl="strategies/tdx_factors", phases={p: "因子" for p in PHASES}),
    "F_CONCEPT": dict(name="板块共振", source="landed", tier="factor",
                      logic="行业/地域/产业链+同板块候选扎堆(题材发酵)", ev=None, ev_verified=False,
                      impl="strategies/concept", phases={p: "因子" for p in PHASES}),
    "V_EVENT": dict(name="事件排雷", source="landed", tier="veto",
                    logic="硬雷一票否决;大额解禁caution;缺数据不当安全", ev=None, ev_verified=False,
                    impl="strategies/event_veto", phases={p: "否决闸" for p in PHASES}),

    # ===== 游资/龙头（证据级，ev 有来源但 tier≠buy）=====
    "Y_WUJIANG": dict(name="龙头接力·乌江望月", source="youzi", tier="evidence",
                      logic="只做板块最强/辨识度·龙空龙·学会空仓", ev="T+1跟单全负;亢奋相对正+1.45%(123笔)需盘中优势(台账)",
                      ev_verified=True, impl="strategies/dragon",
                      phases={"冰点": "禁", "复苏": "谨慎", "发酵": "关注", "亢奋": "⚠️相对正", "退潮": "灾难"}),
    "Y_SEAT": dict(name="席位跟单", source="youzi", tier="evidence",
                   logic="知名席位净买入", ev="T+1胜率39-44%、EV≈0(台账);赵老哥:龙虎榜不能当买入参考",
                   ev_verified=True, impl="strategies/engine:_seat_net", phases={p: "仅因子" for p in PHASES}),
    "Y_LEOPOLD": dict(name="利奥波德", source="youzi", tier="evidence", status="未核实",
                      logic=None, ev=None, ev_verified=False, impl=None,
                      phases={p: "未核实" for p in PHASES}),

    # ===== 外部回测（已证伪，不纳入买入）=====
    "E_SEQUOIA": dict(name="Sequoia-X底部埋伏", source="external", tier="evidence", status="回测无边际",
                      logic="8硬筛+EX1-EX7+MACD底背离金叉前夜",
                      ev="本地复现45306笔:胜率48-50%;自身纪律后39.5%中位负 → 无边际",
                      ev_verified=True, impl="tools/backtest_sequoia", phases={p: "不纳入" for p in PHASES}),

    # ===== lianban.net 盘感训练营方法论（候选，待本地回测验证后再定级）=====
    "L_RSNHBP": dict(name="蓄势补新高(RS先行)", source="lianban", tier="candidate", status="待本地验证",
                     logic="相对强度线(RS,对大盘)已创阶段新高、股价未破前高 → 赌20日内补创新高(欧奈尔式)",
                     ev="站方称有公开回测背书(/research/rsnhbp-validity.html),本地未复算",
                     ev_verified=False, impl="(待建)strategies/rs_breakout.py",
                     phases={"冰点": "停", "复苏": "关注", "发酵": "主", "亢奋": "谨慎", "退潮": "停"}),
    "L_WEINSTEIN": dict(name="韦恩斯坦四阶段", source="lianban", tier="factor", status="并入走势阶段",
                        logic="价 vs 150日均线位置+斜率 → 筑底/上升/做顶/下降",
                        ev="经典框架;等价于钧哥台账『走势阶段筑底/见顶』,已被筑底资金策略采用",
                        ev_verified=False, impl="strategies/tdx_factors(均线可扩)",
                        phases={p: "因子" for p in PHASES}),
    "L_BREADTH": dict(name="市场宽度择时", source="lianban", tier="factor", status="并入阶段判定",
                      logic="全市场站上20日线个股占比 → 判指数未来5日方向(背离/冰点/过热/拐点)",
                      ev="=钧哥阶段口径的 up_ratio 维度,已用于 phase 判定",
                      ev_verified=False, impl="run_all:classify_phase / phase_strategy:judge_phase",
                      phases={p: "因子" for p in PHASES}),
    "L_STRONGWEAK": dict(name="强弱对决", source="lianban", tier="factor", status="并入龙头辨识度",
                         logic="同日两只强度接近的强势股,判未来20日谁更强",
                         ev="对应板块龙头辨识度排序;无独立买入EV",
                         ev_verified=False, impl="strategies/dragon(板块龙头排名)",
                         phases={p: "因子" for p in PHASES}),

    # ===== 杨永兴「一夜持股法/尾盘战法」（右侧·隔夜溢价，待本地回测）=====
    "Y_YANG_TAIL": dict(name="杨永兴尾盘隔夜法", source="youzi", tier="candidate", status="待回测(重叠s3/s4)",
                        logic="主板·尾盘14:30买·涨幅3-5%·换手5-10%·量比>1·流通市值50-200亿·近20日有涨停·分时站均价上;次日9:30-9:40无条件卖(赚隔夜溢价)",
                        ev="游资口径回测:同类尾盘买口径涨停票+0.86%/胜41.1%(台账,优于次日开盘-2.24%)但依赖大盘周期+分时承接,散户难完整复刻;杨本人称非永动公式",
                        ev_verified=False, impl="(待建)tools/backtest_tailpick.py",
                        phases={"冰点": "停", "复苏": "关注", "发酵": "主", "亢奋": "谨慎", "退潮": "停"}),

    # ===== 题材发酵判定（板块层面择向，需资金确认才升买入级）=====
    "S_FERMENT": dict(name="题材发酵·板块主线", source="landed", tier="candidate", status="结构信号(S4资金确认待落盘)",
                      logic="前提:复苏/发酵期。六信号:S1同板块≥2涨停簇·S2梯队纵深(高板+2板+首板)·S3龙头辨识度·S4龙虎榜板块净买>0·S5宽度共振·S6事件催化。买龙头/补涨首板;炸板率飙升或龙头断板则退",
                      ev="无独立EV(板块择向框架);今日结构:电子/软件通信梯队较厚,旅游苗头,地产高标属点非面",
                      ev_verified=False, impl="strategies/dragon+concept;docs/题材发酵判定-20261222.md",
                      phases={"冰点": "停", "复苏": "关注", "发酵": "主", "亢奋": "禁", "退潮": "停"}),
}


def by_phase(phase):
    """给定阶段，返回 {tier: [ids]}（启用的策略动作非'停/禁/未核实/不纳入'）。"""
    out = {}
    for sid, s in REGISTRY.items():
        act = s["phases"].get(phase, "停")
        if act in ("停", "禁", "未核实", "不纳入"):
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
    print("=== 策略登记表 ===")
    print(table())
    if ph:
        print(f"\n阶段[{ph}] 启用: {by_phase(ph)}")
        print(f"可下单级(buy): {buy_tier_in(ph)}  仓位上限: {cap(ph)}%")
