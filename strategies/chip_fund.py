#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""筹码集中选股（步骤 A）—— 股东户数连续下降 ∩ 盈利。

台账依据（2026-12-02 走势阶段回测）：「筑底+资金」是各阶段最强组合；
股东户数环比下降=筹码集中，叠加 EPS>0 过滤亏损雷。数据来自 dataset_store（PIT）。

纪律：缺数据 / 期数不足 / 户数字段为空 → 不入选，绝不臆造 0。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import dataset_store as store  # noqa: E402


def scan(codes, target, top_n=20, require_profit=True, min_periods=2):
    """返回按筹码集中强度排序的榜单。

    每期户数环比下降幅度取最近 min_periods 期的平均降幅（越负越集中）。
    """
    out = []
    for code in codes:
        try:
            hn = store.holdernum_series(code, target)
            mi = store.mainind(code, target)
            if not hn or len(hn) < min_periods + 1 or not mi:
                continue
            nums = [r.get("HOLDER_TOTAL_NUM") for r in hn[-(min_periods + 1):]]
            if any(not v for v in nums):
                continue
            # 相邻期环比降幅%（正=户数减少=集中）
            declines = []
            for a, b in zip(nums[:-1], nums[1:]):
                declines.append((a - b) / a * 100)
            avg_decline = sum(declines) / len(declines)
            consecutive = all(d > 0 for d in declines)   # 严格连续下降
            eps = mi.get("EPSJB")
            if eps is None:
                continue
            if require_profit and eps <= 0:
                continue
            if avg_decline <= 0:            # 至少要整体集中
                continue
            out.append({
                "code": code,
                "holder_chg_avg_pct": round(avg_decline, 2),   # 正值=户数减少
                "consecutive_decline": consecutive,
                "holder_latest": nums[-1],
                "eps": eps,
                "report_date": str(mi.get("REPORT_DATE"))[:10],
                "score": round(avg_decline * (2 if consecutive else 1) + min(eps, 5), 2),
            })
        except Exception:
            continue
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top_n]


if __name__ == "__main__":
    import json
    codes = sys.argv[1:] or ["600519", "000001"]
    print(json.dumps(scan(codes, None), ensure_ascii=False, indent=2))
