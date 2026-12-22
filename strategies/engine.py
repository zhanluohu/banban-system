#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钧哥天下无双 · 落盘数据 × 通达信量价 · 阶段自适应策略引擎

把三块拼成一条决策链（全部离线数据驱动，零联网）：
  1) event_veto   —— 硬雷/大额解禁一票否决（步骤 B）
  2) tdx_factors  —— 左侧/缩量/位置/涨停形态（步骤 C：通达信 .day）
  3) chip_fund / seat_factor —— 筹码集中选股 + 席位资金加分（步骤 A + 仅因子）
再叠加 phase_strategy 的「市场阶段 × 策略」门控与仓位上限，产出 buy/watch/veto 三档。

台账裁定（2026-12-02）内建：
  - S1_龙虎榜左侧 / 融合F8 / 筑底资金 = 买入级（复苏/发酵主，亢奋/冰点/退潮停）。
  - 席位跟单、龙头接力 = 仅因子/证据，绝不独立成买入（席位 T+1 胜率 39-44%、EV≈0）。

纪律：缺数据不当 0；单票异常隔离；结论先行、数字具体；末尾加免责声明。
引擎为「影子层」——不进 s1~s11 主链、不改权重/推送/回测。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))          # repo root
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import dataset_store as store            # noqa: E402
import phase_strategy as ps              # noqa: E402
import tdx_reader as tdx                 # noqa: E402
from strategies import tdx_factors, chip_fund, event_veto, concept  # noqa: E402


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

    chip = chip_fund.scan([code], target, require_profit=True, min_periods=1)
    chip = chip[0] if chip else None

    if ev["veto"]:
        return {"code": code, "tier": "veto", "reasons": ev["reasons"],
                "hard_tags": ev["hard_tags"], "next_lift": ev["next_lift"]}

    reasons, matched = [], []
    left = fac.get("status") == "ok" and (
        fac.get("left_side") or fac.get("below_15") or fac.get("shrink"))
    no_recent_limit = fac.get("status") == "ok" and fac.get("limit_up_5d", 9) == 0

    # S1：龙虎榜净买入>0 + 左侧 + 近5日无涨停
    if seat and seat["net_wan"] > 0:
        reasons.append(f"席位净买+{seat['net_wan']}万(仅加分)")
        if left and no_recent_limit:
            matched.append("S1_龙虎榜左侧")
            reasons.append(f"左侧(距高{fac.get('dist_high_250_pct')}%/缩量{fac.get('vol_ratio_20')})")
    elif seat is None:
        reasons.append("席位数据缺→无法确认S1净买(不当通过)")

    # 筑底资金：筹码集中 ∩ 盈利（台账最强组合，资金项由席位佐证）
    if chip:
        matched.append("筑底资金")
        reasons.append(f"股东户数↓{chip['holder_chg_avg_pct']}%/EPS{chip['eps']}")

    # 融合F8：左侧筑底 + 资金/筹码并集
    if left and (seat and seat["net_wan"] > 0 or chip):
        if "融合F8" not in matched:
            matched.append("融合F8")

    tier = "buy" if matched else ("watch" if reasons else "idle")
    return {"code": code, "tier": tier, "matched": matched,
            "reasons": reasons, "factors": _slim(fac),
            "caution": ev["level"] == "caution", "lift_mv_wan": ev["lift_mv_wan"],
            "next_lift": ev["next_lift"]}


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
            watch.append({"code": code, "tier": "error",
                          "reasons": [f"{type(e).__name__}: {e}"]})
            continue
        if r["tier"] == "veto":
            veto.append(r)
        elif r["tier"] == "buy" and cap > 0:
            buy.append(r)
        else:
            watch.append(r)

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
        "tdx": tdx.availability(codes[0]) if codes else {},
        "note": "影子层：仅输出，不改 s1~s11 主链/权重/推送/回测。",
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
