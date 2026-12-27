#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钧哥天下无双 · 落盘数据 × 通达信量价 · 阶段自适应策略引擎（单策略版）

2026-12-27 收敛为单策略：只跑 J_S1（龙虎榜左侧）。
  1) event_veto   —— 硬雷/大额解禁一票否决
  2) tdx_factors  —— 左侧/缩量/位置/涨停形态（通达信 .day）
  3) 席位资金     —— 龙虎榜净买入（S1 的入场确认条件）
再叠加 phase_strategy 的「市场阶段 × S1」门控与仓位上限，产出 buy/watch/veto 三档。

台账裁定（2026-12-02）：S1_龙虎榜左侧 = 唯一买入级（复苏/发酵主，亢奋/冰点/退潮停）。
已删除：筑底资金、融合F8（并集）、席位跟单/龙头接力（仅证据，不进买入）。

纪律：缺数据不当 0；单票异常隔离；结论先行、数字具体；末尾加免责声明。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))          # repo root
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import dataset_store as store            # noqa: E402
import phase_strategy as ps              # noqa: E402
import tdx_reader as tdx                 # noqa: E402
from strategies import tdx_factors, event_veto, concept  # noqa: E402


def _seat_net(code, target, lookback=7):
    """近 lookback 日龙虎榜席位净买入（万元）+ 席位活跃度；无落盘 → None（缺≠0）。"""
    rows = store.seat_recent(code, target)
    if rows is None:
        return None
    import datetime as _dt
    try:
        since = (_dt.date.fromisoformat(target) - _dt.timedelta(days=lookback)).isoformat()
    except (ValueError, TypeError):
        since = None
    net, active = 0.0, 0
    hit = False
    for r in rows:
        d = str(r.get("ONLIST_DATE") or "")[:10]
        if since and d and d < since:
            continue
        hit = True
        net += float(r.get("TOTAL_NETAMT") or 0)
        active += int(r.get("BUYER_APPEAR_NUM") or 0)
    if not hit and not rows:
        return None
    return {"net_wan": round(net / 1e4, 1), "seat_active": active}


def _assess(code, target, seat):
    """单票：算因子 → 判定命中的买入级策略 → 汇总证据。返回 dict。"""
    ev = event_veto.check(code, target)
    fac = tdx_factors.compute_factors(code, target)

    # 退市/ST/面值硬闸（修复：绝不把退市风险票当机会推）
    if tdx.is_st_or_delist(code):
        return {"code": code, "tier": "veto", "reasons": ["ST/退市风险(名称判定)"],
                "hard_tags": [], "st_delist": True}
    if fac.get("close") is not None and fac["close"] < 2.0:
        return {"code": code, "tier": "veto", "reasons": [f"面值退市风险(现价{fac['close']}<2元)"],
                "hard_tags": [], "st_delist": True}

    if ev["veto"]:
        return {"code": code, "tier": "veto", "reasons": ev["reasons"],
                "hard_tags": ev["hard_tags"], "next_lift": ev["next_lift"]}

    reasons, matched = [], []
    left = fac.get("status") == "ok" and (
        fac.get("left_side") or fac.get("below_15") or fac.get("shrink"))
    no_recent_limit = fac.get("status") == "ok" and fac.get("limit_up_5d", 9) == 0

    # S1（唯一策略）：龙虎榜净买入>0 + 左侧 + 近5日无涨停
    if seat and seat["net_wan"] > 0:
        reasons.append(f"席位净买+{seat['net_wan']}万")
        if left and no_recent_limit:
            matched.append("S1_龙虎榜左侧")
            reasons.append(f"左侧(距高{fac.get('dist_high_250_pct')}%/缩量{fac.get('vol_ratio_20')})")
        else:
            reasons.append("净买在，但左侧/近5日无涨停条件不满足")
    elif seat is None:
        reasons.append("席位数据缺→无法确认S1净买(不当通过)")

    tier = "buy" if matched else ("watch" if reasons else "idle")

    # ---- 五件套: buy_reason / risk_flags / sell_plan / target_gain / hold_days ----
    buy_reason = _build_buy_reason(matched, reasons, seat, fac)
    risk_flags = _build_risk_flags(fac, ev)
    sell_plan = _build_sell_plan(fac, matched, tier)

    return {"code": code, "tier": tier, "matched": matched,
            "reasons": reasons, "factors": _slim(fac),
            "buy_reason": buy_reason,
            "risk_flags": risk_flags,
            "sell_plan": sell_plan,
            "caution": ev["level"] == "caution", "lift_mv_wan": ev["lift_mv_wan"],
            "next_lift": ev["next_lift"]}


def _build_buy_reason(matched, reasons, seat, fac):
    """叙事体买入理由: 策略命中 + 位置 + 资金 + 形态"""
    parts = []
    if matched:
        parts.append(f"命中策略: {'/'.join(matched)}")
    else:
        parts.append("未命中买入条件, 仅观察")
    if seat and seat.get("net_wan"):
        parts.append(f"龙虎榜席位净买+{seat['net_wan']}万")
    if fac.get("status") == "ok":
        if fac.get("left_side"):
            parts.append(f"左侧位置(距250日高点{fac.get('dist_high_250_pct')}%)")
        if fac.get("shrink"):
            parts.append(f"缩量企稳(量比{fac.get('vol_ratio_20')})")
        if fac.get("below_15"):
            parts.append("低价股(<15元)")
        if fac.get("limit_up_5d", 0) == 0:
            parts.append("近5日无涨停(上方无抛压)")
    return ' | '.join(parts)


def _build_risk_flags(fac, ev):
    """风险标记列表"""
    flags = []
    if fac.get("status") == "ok":
        if fac.get("dist_high_250_pct") is not None and fac["dist_high_250_pct"] < 30:
            flags.append(f"距250日高点仅{fac['dist_high_250_pct']}% (追高风险)")
        if fac.get("pos_pct_250") is not None and fac["pos_pct_250"] >= 80:
            flags.append(f"250日位置分位{fac['pos_pct_250']}% (高位)")
        if fac.get("ret_20d") is not None and fac["ret_20d"] >= 15:
            flags.append(f"20日涨幅{fac['ret_20d']}% (短线超买)")
        if fac.get("turnover_pct") is not None and fac["turnover_pct"] >= 15:
            flags.append(f"换手率{fac['turnover_pct']}% (筹码松动)")
    if ev.get("veto"):
        flags.append("硬雷否决: " + "; ".join(ev.get("reasons", [])))
    elif ev.get("level") == "caution":
        flags.append("谨慎标记: 接近解禁/大额减持")
    return flags


def _build_sell_plan(fac, matched, tier):
    """卖出计划: 持有期 + 目标收益 + 止损"""
    # 基于位置定持有期: 左侧深跌→短线, 高位→快进快出
    if fac.get("status") != "ok":
        return {"hold_days": "D+3", "target_gain_pct": 5, "stop_loss_pct": -7,
                "sell_rule": "D+3收盘卖出, -7%无条件止损", "basis": "数据不足→默认参数"}

    dist = fac.get("dist_high_250_pct") or 50
    pos = fac.get("pos_pct_250") or 50

    if tier == "buy":
        # 买入级: 左侧深跌做反弹, 目标10%, 3~5天
        hold = "D+3~D+5"
        target = 10 if dist >= 60 else (7 if dist >= 30 else 5)
        basis = f"左侧深度(距高{dist}%)→反弹目标{target}%"
    elif tier == "watch":
        # 观察级: 不确定, 保守
        hold = "D+3"
        target = 5
        basis = "观察级→保守目标5%"
    else:
        hold = "D+1"
        target = 3
        basis = "idle→不建议持有"

    stop = -7  # 铁律
    rule = f"{hold}卖出, 目标+{target}%, 止损{stop}%"
    return {"hold_days": hold, "target_gain_pct": target, "stop_loss_pct": stop,
            "sell_rule": rule, "basis": basis}


def _slim(fac):
    if fac.get("status") != "ok":
        return {"status": fac.get("status", "insufficient")}
    return {k: fac.get(k) for k in
            ("close", "dist_high_250_pct", "pos_pct_250", "vol_ratio_20",
             "limit_up_5d", "left_side", "shrink", "below_15", "turnover_pct",
             "industry", "region")}


def run(codes, date, market=None, phase=None):
    """主入口：候选 → 引擎 → 阶段门控 → 三档结果。"""
    if not codes:
        return {"asof": date, "status": "no_candidates"}

    if phase is None:
        phase = ps.judge_phase(market or {})
    sel = ps.select(phase)
    cap = sel["position_cap_pct"]

    buy, watch, veto = [], [], []
    for code in codes:
        try:
            seat = _seat_net(code, date)
            r = _assess(code, date, seat)
        except Exception as e:
            r = {"code": code, "tier": "error", "reasons": [f"{type(e).__name__}: {e}"],
                 "buy_reason": "", "risk_flags": [], "sell_plan": {}}
        # 补股票名称
        try:
            r["name"] = tdx.name_of(code) or ""
        except Exception:
            r["name"] = ""
        if r["tier"] == "veto":
            veto.append(r)
        elif r["tier"] == "buy" and cap > 0:
            buy.append(r)
        else:
            watch.append(r)

    # watch 截断到 5 只 (避免刷屏)
    WATCH_MAX = 5
    watch_truncated = len(watch) > WATCH_MAX
    watch = watch[:WATCH_MAX]

    # 概念/板块共振（步骤 E）：给每只候选挂行业/地域/板块，并汇总同板块热点
    try:
        fmap = {it["code"]: it.get("factors", {}) for it in (buy + watch) if it.get("code")}
        coh = concept.attach(codes, fmap)
        resonance = coh.get("resonance", [])
    except Exception:
        resonance = []

    return {
        "asof": date, "phase": phase, "position_cap_pct": cap,
        "verdict": sel["verdict"],
        "buy_strategies_enabled": sel["buy_strategies"],
        "buy": buy, "watch": watch, "veto": veto,
        "concept_resonance": resonance,
        "counts": {"buy": len(buy), "watch": len(watch), "veto": len(veto)},
        "watch_total": len(watch) + (len(veto) if watch_truncated else 0),  # 截断前总数
        "watch_truncated": watch_truncated,
        "tdx": tdx.availability(codes[0]) if codes else {},
        "note": "单策略引擎：只跑 J_S1（龙虎榜左侧），其余策略已删除。",
        "disclaimer": "以上为纪律工具输出，不构成投资建议。",
    }


def _selftest_codes():
    """无候选时从 run_all_result.json 兜底取票（自检用）。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "run_all_result.json")
    import json
    try:
        with open(p, encoding="utf-8") as f:
            r = json.load(f)
    except Exception:
        return []
    codes = set()
    for k, v in r.items():
        if k.startswith("s") and isinstance(v, list):
            for it in v:
                if isinstance(it, dict) and it.get("code"):
                    codes.add(it["code"])
    return sorted(codes)


if __name__ == "__main__":
    import json
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", nargs="*")
    ap.add_argument("--date", default=None)
    ap.add_argument("--phase", choices=ps.PHASES)
    ap.add_argument("--market", nargs="*")
    args = ap.parse_args()
    import datetime as _dt
    date = args.date or _dt.date.today().isoformat()
    codes = args.codes or _selftest_codes()
    mkt = {}
    for kv in (args.market or []):
        k, v = kv.split("=", 1)
        mkt[k] = float(v)
    res = run(codes, date, market=mkt, phase=args.phase)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print("\n以上为纪律工具输出，不构成投资建议。")
