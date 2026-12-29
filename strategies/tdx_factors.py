#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通达信量价因子 —— 把 J_S1 v2「左侧」条件落到原始日线。

v2 左侧口径（2026-12-28 统一，见 strategies/j_s1_spec.py）：
  价<15 元 OR 距250日高>60% OR 缩量(量比<0.8)，三选一即算左侧。
  `pos_pct_250` 仅作位置展示/风险标记，不再计入左侧（旧版把它算进 left_side 导致口径不一致）。
本模块从 .day 复现可量化的三支，另附位置分位、涨停形态、均线趋势。

纪律：数据不足一律返回 None / status=insufficient，绝不当 0；单位与 tdx_reader 一致。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import tdx_reader as tdx  # noqa: E402

MAINBOARD_LIMIT = 0.10   # 主板涨停 ≈10%（科创/北交所不同，仅主链候选用）


def _ma(vals, n):
    if len(vals) < n:
        return None
    return sum(vals[-n:]) / n


def _pct_rank(vals, x):
    """x 在 vals 中的百分位（0~100），空返回 None。"""
    if not vals:
        return None
    below = sum(1 for v in vals if v <= x)
    return round(below / len(vals) * 100, 1)


def compute_factors(code, target=None, root=None):
    bars = tdx.bars_until(code, target, root) if target else tdx.read_day(code, root)
    if not bars or len(bars) < 20:
        return {"code": code, "status": "insufficient",
                "records": len(bars) if bars else 0}
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    vols = [b["vol"] for b in bars]
    close = closes[-1]

    w250 = bars[-250:]
    high_250 = max(b["high"] for b in w250)
    dist_high_250 = round((high_250 - close) / high_250 * 100, 1) if high_250 else None
    pos_pct_250 = _pct_rank([b["close"] for b in w250], close)

    vol_20avg = _ma(vols[:-1], 20) if len(vols) > 20 else None   # 不含今日
    vol_ratio = round(vols[-1] / vol_20avg, 2) if vol_20avg else None

    # 近5日涨停次数（收盘较昨收 ≥ 9.9%）
    limit_up_5d = 0
    for i in range(max(1, len(closes) - 5), len(closes)):
        prev = closes[i - 1]
        if prev and closes[i] / prev - 1 >= MAINBOARD_LIMIT * 0.99:
            limit_up_5d += 1

    ret_20d = round((close / closes[-21] - 1) * 100, 1) if len(closes) >= 21 else None

    below_15 = bool(close < 15)
    shrink = bool(vol_ratio is not None and vol_ratio < 0.8)
    # J_S1 v2 左侧：价<15 OR 距250日高>60% OR 缩量<0.8（三选一）
    left_side = bool(below_15
                     or (dist_high_250 is not None and dist_high_250 > 60)
                     or shrink)

    # 换手率（用 base.dbf 流通A股，万股→股）：缺股本 → None（不当 0）
    float_wan = tdx.float_shares_wan(code)
    turnover = round(bars[-1]["vol"] / (float_wan * 1e4) * 100, 2) if float_wan else None

    return {
        "code": code, "status": "ok", "date": bars[-1]["date"],
        "close": round(close, 2),
        "ma5": _round(_ma(closes, 5)), "ma20": _round(_ma(closes, 20)),
        "ma60": _round(_ma(closes, 60)),
        "high_250": _round(high_250), "dist_high_250_pct": dist_high_250,
        "pos_pct_250": pos_pct_250,
        "vol_ratio_20": vol_ratio, "ret_20d": ret_20d,
        "limit_up_5d": limit_up_5d,
        "left_side": left_side, "shrink": shrink,
        "below_15": below_15,
        "turnover_pct": turnover,
        "industry": tdx.industry_of(code), "region": tdx.region_of(code),
    }


def _round(x):
    return round(x, 2) if isinstance(x, (int, float)) else None


if __name__ == "__main__":
    import json
    code = sys.argv[1] if len(sys.argv) > 1 else "600519"
    print(json.dumps(compute_factors(code), ensure_ascii=False, indent=2))
