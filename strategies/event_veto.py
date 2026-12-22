#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""解禁 / 硬雷公告 —— 一票否决过滤（步骤 B）。

给候选加一道「排雷闸门」：命中硬雷公告（立案/处罚/退市/违约…）直接否决；
未来 window 日有大额解禁记为 caution（可选按金额升级否决）。
数据来自 dataset_store（落盘 announce / lift，PIT）。

纪律：缺数据 → veto=False 且 data=False（「未取到」不等于「安全」，交调用方降级处理）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import dataset_store as store  # noqa: E402

# risk_scan 已把公告分为 hard/soft；命中任一 hard 标签即否决级风险。
VETO_ON_HARD = True
# 解禁金额（万元）达到该值升级为否决；None = 解禁只作 caution 不自动否决。
VETO_LIFT_MV_WAN = None


def check(code, target, window=30, ann_days=45):
    has_data = False
    reasons, hard_tags = [], []
    lift_mv = 0.0
    next_lift = None

    try:
        lifts = store.lifts(code, target, window)
        if lifts is not None:
            has_data = True
            for r in lifts:
                lift_mv += float(r.get("LIFT_MARKET_CAP") or 0)
                fd = str(r.get("FREE_DATE") or "")[:10]
                if fd and (next_lift is None or fd < next_lift):
                    next_lift = fd
            if lifts:
                reasons.append(f"{window}日内解禁{len(lifts)}笔/约{round(lift_mv,1)}万元")
    except Exception:
        pass

    try:
        since = _days_ago(target, ann_days)
        anns = store.announcements(code, target, since)
        if anns is not None:
            has_data = True
            hard_tags = sorted({t for a in anns if a.get("hard") for t in a["hard"]})
            if hard_tags:
                reasons.append("硬雷公告:" + "/".join(hard_tags))
    except Exception:
        pass

    veto = False
    level = "clear"
    if VETO_ON_HARD and hard_tags:
        veto, level = True, "high"
    elif VETO_LIFT_MV_WAN is not None and lift_mv >= VETO_LIFT_MV_WAN:
        veto, level = True, "high"
    elif lifts_present(reasons):
        level = "caution"

    return {"code": code, "veto": veto, "level": level,
            "has_data": has_data, "hard_tags": hard_tags,
            "lift_mv_wan": round(lift_mv, 1), "next_lift": next_lift,
            "reasons": reasons}


def _days_ago(target, n):
    import datetime as _dt
    try:
        return (_dt.date.fromisoformat(target) - _dt.timedelta(days=n)).isoformat()
    except (ValueError, TypeError):
        return None


def lifts_present(reasons):
    return any("解禁" in r for r in reasons)


def filter_candidates(codes, target, **kw):
    """批量：返回 (通过列表, 否决列表, caution列表)。缺数据票默认放行但标 data=False。"""
    passed, vetoed, caution = [], [], []
    for c in codes:
        r = check(c, target, **kw)
        if r["veto"]:
            vetoed.append(r)
        elif r["level"] == "caution":
            caution.append(r)
            passed.append(c)
        else:
            passed.append(c)
    return passed, vetoed, caution


if __name__ == "__main__":
    import json
    code = sys.argv[1] if len(sys.argv) > 1 else "600519"
    tgt = sys.argv[2] if len(sys.argv) > 2 else None
    print(json.dumps(check(code, tgt), ensure_ascii=False, indent=2))
