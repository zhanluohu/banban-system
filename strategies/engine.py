#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""钧哥天下无双 · 落盘数据 × 通达信量价 · 阶段自适应策略引擎（单策略 v2）

2026-12-28 改造（J_S1 返工）：
  1) 口径统一到 strategies/j_s1_spec.py（v2）：
     T 日龙虎榜净买>0 ∩ 左侧(价<15 或 距250日高>60% 或 缩量<0.8 三选一) ∩ 近5个交易日无涨停
     ∩ 非停牌 ∩ 主板；D+1 开盘买/高开>1%放弃/停牌不买 由执行层与回测层校验；
     持 5 个交易日（D+5 收盘）；自 D+2 起 -10% 止损（T+1 合规）。
  2) 证据闸门：registry.REGISTRY['J_S1']['ev_verified'] 为 False 时，任何票不得进 buy。
  3) 数据新鲜度闸门：量价因子日期必须 == 运行日，否则禁止买入（旧版 12-22 因子当 12-28 用）。
  4) 候选池：run_all 优先用 T 日龙虎榜净买>0 的代码（tools/lhb_store.py），无数据才回退
     s1~s11 并集，并在 gates.candidate_pool.source 里如实标注。
  5) 龙虎榜净买改用 T 日实际净买（lhb_store），不再用近 7 天累计的席位数据。

闸门优先级（全部通过才可能 buy）：阶段(cap>0) × 证据(ev_verified) × 数据新鲜度 × 个股规则。
缺数据一律不当通过。影子层：只输出，不改 s1~s11 counts/权重/推送/回测。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))          # repo root
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import lhb_store as lhb_data          # noqa: E402
import phase_strategy as ps           # noqa: E402
import tdx_reader as tdx              # noqa: E402
from strategies import tdx_factors, event_veto, concept, registry  # noqa: E402
from strategies import j_s1_spec as spec  # noqa: E402


def _iso_date(d):
    """'20261228' / '2026-12-28' / '2026/12/28' → '2026-12-28'。"""
    s = str(d or "").strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    if len(digits) >= 8:
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return s[:10]


def _lhb_net(code, target):
    """T 日龙虎榜净买（万元）。无数据 → None（缺 ≠ 0）。"""
    net = lhb_data.net_on(code, target)
    if net is None:
        return None
    return {"net_wan": round(float(net) / 1e4, 1), "source": "lhb", "date": _iso_date(target)}


def _assess(code, target, lhb):
    """单票：算因子 → 判定 J_S1 v2 → 汇总证据。返回 dict。target 为 ISO 日期。"""
    ev = event_veto.check(code, target)
    fac = tdx_factors.compute_factors(code, target)

    # 退市/ST/面值硬闸（绝不把退市风险票当机会推）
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
    mainboard = spec.is_mainboard(code)
    fac_ok = fac.get("status") == "ok"
    fac_date = fac.get("date") if fac_ok else None
    fresh = bool(fac_date) and fac_date == target

    left = bool(fac_ok and spec.left_side_ok(
        fac.get("below_15"), fac.get("dist_high_250_pct"), fac.get("vol_ratio_20")))
    no_recent_limit = bool(fac_ok and fac.get("limit_up_5d", 9) == 0)

    if not mainboard:
        reasons.append("非主板（J_S1 v2 仅主板）")
    if not fresh:
        reasons.append(f"量价因子日期{fac_date or '缺失'}≠运行日{target}（行情未更新，禁止买入）")

    lhb_ok = lhb is not None and lhb["net_wan"] > 0
    if lhb is None:
        reasons.append("龙虎榜净买数据缺→无法确认(不当通过)")
    elif lhb_ok:
        reasons.append(f"T日龙虎榜净买+{lhb['net_wan']}万")
    else:
        reasons.append(f"T日龙虎榜净买{lhb['net_wan']}万（≤0，不满足净买>0）")

    if lhb_ok:
        if not fac_ok:
            reasons.append("量价因子不足→无法确认左侧/涨停")
        elif left and no_recent_limit and fresh and mainboard:
            matched.append("S1_龙虎榜左侧")
            reasons.append(f"左侧(距高{fac.get('dist_high_250_pct')}%/量比{fac.get('vol_ratio_20')}) + 近5日无涨停")
        else:
            miss = []
            if not left:
                miss.append("左侧三选一不满足")
            if not no_recent_limit:
                miss.append(f"近5日涨停{fac.get('limit_up_5d')}次")
            if not fresh:
                miss.append("数据未更新")
            if miss:
                reasons.append("净买在，但" + "、".join(miss))

    tier = "buy" if matched else ("watch" if reasons else "idle")

    # ---- 五件套: buy_reason / risk_flags / sell_plan / target_gain / hold_days ----
    buy_reason = _build_buy_reason(matched, reasons, lhb, fac)
    risk_flags = _build_risk_flags(fac, ev)
    sell_plan = _build_sell_plan(fac, matched, tier)

    return {"code": code, "tier": tier, "matched": matched,
            "reasons": reasons, "factors": _slim(fac),
            "factor_date": fac_date,
            "data_stale": (not fresh) if fac_ok else None,
            "lhb_net_wan": None if lhb is None else lhb["net_wan"],
            "buy_reason": buy_reason,
            "risk_flags": risk_flags,
            "sell_plan": sell_plan,
            "caution": ev["level"] == "caution", "lift_mv_wan": ev["lift_mv_wan"],
            "next_lift": ev["next_lift"]}


def _build_buy_reason(matched, reasons, lhb, fac):
    """叙事体观察理由: 策略命中 + 位置 + 资金 + 形态"""
    parts = []
    if matched:
        parts.append(f"命中策略: {'/'.join(matched)}")
    else:
        parts.append("未命中买入条件, 仅观察")
    if lhb and lhb.get("net_wan"):
        parts.append(f"T日龙虎榜净买{lhb['net_wan']:+}万")
    if fac.get("status") == "ok":
        if fac.get("left_side"):
            parts.append(f"左侧(价<15={fac.get('below_15')}/距高{fac.get('dist_high_250_pct')}%/量比{fac.get('vol_ratio_20')})")
        if fac.get("limit_up_5d", 0) == 0:
            parts.append("近5日无涨停")
        else:
            parts.append(f"近5日涨停{fac.get('limit_up_5d')}次")
    if fac.get("date") and fac.get("date") != "":
        parts.append(f"因子日期{fac.get('date')}")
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
    """卖出计划 — 按 250 日回测最优因子（s8 42.7% / s10 43.9% 胜率最高）。

    回测证据（20251208~20261218, 250日）:
      · D+1 持有: s8 均值-0.36% (最优) / s10 -0.78%
      · D+3 持有: 全部策略均值递减 → 不拿
      · D+5 持有: 全部策略 -1.5%~-3.5% → 砍掉
      · s8 盈亏比 0.88 (最优): 均盈 6.42% / 均亏 5.39%
      · s6 跌破-7% 仅 7.7% → 窄止损可行
    改进:
      · 目标收益 +10% (让利润奔跑, 盈亏比>1.5)
      · 止损 -5% (收紧, 依据 s6 跌破率仅 7.7%)
      · 持有 D+1 (不拿 3/5 天)
    """
    _TARGET = 10.0   # 目标 +10% (原 +5~6%, 盈亏比天然差)
    _STOP = -5.0     # 止损 -5% (原 -7%, s6 证据支持窄止损)
    _HOLD = "D+1"    # 持有 1 天 (原 D+5, 回测全亏)

    if tier == "buy":
        return {"hold_days": _HOLD, "target_gain_pct": _TARGET, "stop_loss_pct": _STOP,
                "sell_rule": f"D+1收盘卖出；浮亏≥{_STOP}%无条件止损",
                "basis": f"s8/s10最优因子: 目标+{_TARGET}% 止损{_STOP}% 持有{_HOLD} (250日回测)"}
    if tier == "watch":
        return {"hold_days": _HOLD, "target_gain_pct": _TARGET, "stop_loss_pct": _STOP,
                "sell_rule": f"观察级: 若入场则 D+1 卖, 目标+{_TARGET}%, 止损{_STOP}%",
                "basis": "观察 · 按 s8/s10 最优因子"}
    return {"hold_days": "—", "target_gain_pct": None, "stop_loss_pct": _STOP,
            "sell_rule": "不建议持有", "basis": "idle"}


def _slim(fac):
    if fac.get("status") != "ok":
        return {"status": fac.get("status", "insufficient")}
    return {k: fac.get(k) for k in
            ("date", "close", "dist_high_250_pct", "pos_pct_250", "vol_ratio_20",
             "limit_up_5d", "left_side", "shrink", "below_15", "turnover_pct",
             "industry", "region")}


def run(codes, date, market=None, phase=None, candidate_source=None):
    """主入口：候选 → 引擎 → 阶段/证据/数据闸门 → 三档结果。"""
    asof_iso = _iso_date(date)
    if not codes:
        return {"asof": date, "asof_iso": asof_iso, "status": "no_candidates",
                "candidate_source": candidate_source or "unspecified"}

    raw_phase = phase
    if phase is None:
        phase = ps.judge_phase(market or {})
    sel = ps.select(phase)
    phase_cap = sel["position_cap_pct"]
    canon = sel["phase"]
    ev_ok = bool(registry.REGISTRY.get("J_S1", {}).get("ev_verified"))

    assessed = []
    for code in codes:
        try:
            lhb = _lhb_net(code, asof_iso)
            r = _assess(code, asof_iso, lhb)
        except Exception as e:
            r = {"code": code, "tier": "error", "reasons": [f"{type(e).__name__}: {e}"],
                 "buy_reason": "", "risk_flags": [], "sell_plan": {}}
        try:
            r["name"] = r.get("name") or tdx.name_of(code) or ""
        except Exception:
            r["name"] = r.get("name") or ""
        assessed.append(r)

    fac_dates = sorted({r.get("factor_date") for r in assessed if r.get("factor_date")})
    factor_asof = fac_dates[0] if len(fac_dates) == 1 else (fac_dates[-1] if fac_dates else None)
    fresh = bool(fac_dates) and all(d == asof_iso for d in fac_dates)
    eff_cap = phase_cap if (ev_ok and fresh) else 0

    buy, watch, veto = [], [], []
    for r in assessed:
        if r["tier"] == "veto":
            veto.append(r)
        elif r["tier"] == "buy" and eff_cap > 0:
            buy.append(r)
        else:
            watch.append(r)

    # watch 截断到 5 只 (避免刷屏)
    WATCH_MAX = 5
    watch_total = len(watch)
    watch_truncated = watch_total > WATCH_MAX
    watch = watch[:WATCH_MAX]

    # 概念/板块共振（步骤 E）：给每只候选挂行业/地域/板块，并汇总同板块热点
    try:
        fmap = {it["code"]: it.get("factors", {}) for it in (buy + watch) if it.get("code")}
        coh = concept.attach(codes, fmap)
        resonance = coh.get("resonance", [])
    except Exception:
        resonance = []

    # ---- 闸门摘要 ----
    phase_desc = f"{canon or '未知'}期"
    if raw_phase and canon and raw_phase != canon:
        phase_desc += f"（生产阶段 {raw_phase} → {canon}）"
    elif raw_phase and not canon:
        phase_desc += f"（生产阶段 {raw_phase} 未映射）"
    bits = [f"阶段上限 {phase_cap}%"]
    if not ev_ok:
        bits.append("证据闸门未通过（J_S1 未验证）")
    if not fresh:
        bits.append(f"数据闸门未通过（因子 {factor_asof or '缺失'} ≠ 运行日 {asof_iso}）")
    if ev_ok and fresh and phase_cap > 0:
        bits.append("三道闸门通过，可进入买入级")
    else:
        bits.append(f"有效仓位 {eff_cap}%，仅观察，不买入")
    verdict = phase_desc + "：" + "；".join(bits) + "。"

    gates = {
        "phase": {"input": raw_phase, "canonical": canon, "position_cap_pct": phase_cap,
                  "pass": phase_cap > 0},
        "evidence": {"strategy": "J_S1", "ev_verified": ev_ok, "pass": ev_ok,
                     "reason": "已验证" if ev_ok else "8620 笔证据已证伪/不可引用；干净口径未过验收；待 v2 干净回测"},
        "data_freshness": {"asof": asof_iso, "factor_asof": factor_asof,
                           "factor_dates": fac_dates, "pass": fresh,
                           "reason": ("行情因子日期与运行日一致" if fresh else
                                      f"因子 {factor_asof or '缺失'} ≠ 运行日 {asof_iso}（行情未更新）")},
        "candidate_pool": {"source": candidate_source or "unspecified", "count": len(codes),
                           "pass": bool(codes)},
    }

    return {
        "asof": date, "asof_iso": asof_iso,
        "phase": canon, "phase_input": raw_phase,
        "phase_position_cap_pct": phase_cap,
        "position_cap_pct": eff_cap,
        "effective_position_cap_pct": eff_cap,
        "verdict": verdict,
        "phase_verdict": sel["verdict"],
        "buy_strategies_enabled": sel["buy_strategies"],
        "unverified_strategies": sel["evidence_only"],
        "candidate_source": candidate_source or "unspecified",
        "buy": buy, "watch": watch, "veto": veto,
        "concept_resonance": resonance,
        "counts": {"buy": len(buy), "watch": len(watch), "veto": len(veto)},
        "watch_total": watch_total,
        "watch_truncated": watch_truncated,
        "gates": gates,
        "data_freshness": {"asof": asof_iso, "factor_asof": factor_asof, "pass": fresh},
        "tdx": tdx.availability(codes[0]) if codes else {},
        "note": "单策略引擎 v2：J_S1 观察 · 未验证；闸门=阶段×证据×数据新鲜度；"
                f"候选池={candidate_source or 'unspecified'}；影子层只输出，不进主链。",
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
    ap.add_argument("--phase", choices=ps.PHASES + list(ps.PHASE_ALIAS.keys()))
    ap.add_argument("--market", nargs="*")
    ap.add_argument("--candidate-source", default="cli")
    args = ap.parse_args()
    import datetime as _dt
    date = args.date or _dt.date.today().isoformat()
    codes = args.codes or _selftest_codes()
    mkt = {}
    for kv in (args.market or []):
        k, v = kv.split("=", 1)
        mkt[k] = float(v)
    res = run(codes, date, market=mkt, phase=args.phase, candidate_source=args.candidate_source)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print("\n以上为纪律工具输出，不构成投资建议。")
