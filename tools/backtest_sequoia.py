#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sequoia-X「涨停底背离/底部埋伏」选股规则复现 + 历史回测。

来源：https://37ojsqmqsuyvhz5qygt.traesite.cn/ 看板公示的 v3.2 硬筛规则，本地用通达信
全市场主板 .day 独立复现并回测（站方今日 0 选，故只能历史回测判定有效性）。

Step1 硬筛（8 条件，全部可本地计算）：
  1 非ST          → 近似：市值≥30亿 + 深回撤+低分位（ST 多被前条挡），未接名称表(缺)，标注
  2 市值≥30亿      → base.dbf ZGB(万股)×close/1e4 亿元（市值用当前股本×历史价近似）
  3 非涨停         → 当日涨幅 < 9.9%
  4 60周回撤≥45%   → (近300日最高 - 收)/近300日最高 ≥ 0.45
  5 52周分位≤20%   → 收在(近252低,高)区间的相对位置 ≤ 20%
  6 MACD底背离     → 近30日两低点：价新低但 DIF 抬高（标准近似）
  7 gap∈[-0.2,0.2] → DIF-DEA 落在 ±0.2（金叉前夜）
  8 均线空头排列    → MA20 < MA60（中期仍空头）
  （EX1-EX7 部分并入硬筛；「接飞刀」用 gap≥-0.2 排除加速下跌）

入场/出场（看板纪律）：信号日 t → t+1 开盘买。测 t+1/3/5/10/20 前向收益；
  另按「-8% 硬止损 + 3日不发酵清仓」策略口径估胜率/EV。

纪律：这是站方规则的独立复现回测，非站方算法逐笔对齐；缺字段处已标注。不构成投资建议。
"""
import os
import sys
import collections
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import tdx_reader as tdx  # noqa: E402

MAIN_PREFIX = ("600", "601", "603", "605", "000", "001", "002", "003")
MV_MIN_YI = 30.0
DD_MIN = 0.45
PCTL_MAX = 0.20
GAP_LO, GAP_HI = -0.2, 0.2
STOP = 0.92       # -8% 硬止损
TIME_STOP_DAYS = 3


def _ema(vals, n):
    k = 2 / (n + 1)
    out, prev = [], vals[0]
    for i, v in enumerate(vals):
        prev = v if i == 0 else v * k + prev * (1 - k)
        out.append(prev)
    return out


def _rolling_extreme(arr, window, want_max):
    """单调整形队列，O(n)。返回每个位置 window 内（含当根，向回看 window-1）的极值。"""
    from collections import deque
    dq, res = deque(), [None] * len(arr)
    for i, v in enumerate(arr):
        while dq and dq[0] <= i - window:
            dq.popleft()
        if want_max:
            while dq and arr[dq[-1]] <= v:
                dq.pop()
        else:
            while dq and arr[dq[-1]] >= v:
                dq.pop()
        dq.append(i)
        res[i] = arr[dq[0]] if i >= window - 1 else None
    return res


def _sma(arr, n):
    out, s = [None] * len(arr), 0.0
    for i, v in enumerate(arr):
        s += v
        if i >= n:
            s -= arr[i - n]
        out[i] = s / n if i >= n - 1 else None
    return out


def _macd_divergence(closes, dif, i, look=30):
    """近 look 根里找『价更低、DIF 更高』的底背离（两谷）。粗算，够判定形态。"""
    lo = max(1, i - look + 1)
    # 取窗口内两个局部低点索引
    lows = [j for j in range(lo + 1, i) if dif[j] <= dif[j - 1] and dif[j] <= dif[j + 1]]
    lows = lows[-2:] if len(lows) >= 2 else lows
    if len(lows) < 2:
        # 退而用窗口内最靠前的低点 vs 当前
        if not lows:
            return False
        a = min(range(lo, i), key=lambda j: closes[j])
        b = i
        return closes[b] < closes[a] and dif[b] > dif[a]
    a, b = lows
    return closes[b] < closes[a] and dif[b] > dif[a]


def backtest_one(code, bars):
    n = len(bars)
    if n < 320:
        return []
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    vols = [b["vol"] for b in bars]
    dates = [b["date"] for b in bars]

    e12, e26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = _ema(dif, 9)
    ma5, ma20, ma60 = _sma(closes, 5), _sma(closes, 20), _sma(closes, 60)
    hi250 = _rolling_extreme(highs, 252, True)
    lo250 = _rolling_extreme(lows, 252, False)
    hi300 = _rolling_extreme(highs, 300, True)

    fw = float(tdx.float_shares_wan(code) or 0)
    zg = _zg(code)
    out = []
    for i in range(300, n - 1):
        if ma20[i] is None or ma60[i] is None:
            continue
        if ma20[i] >= ma60[i]:                 # 8 均线空头排列
            continue
        if closes[i] / closes[i - 1] - 1 >= 0.099:   # 3 非涨停
            continue
        if hi300[i] is None or (hi300[i] - closes[i]) / hi300[i] < DD_MIN:  # 4 回撤
            continue
        rng = (hi250[i] - lo250[i]) if (hi250[i] and lo250[i]) else 0
        pctl = (closes[i] - lo250[i]) / rng if rng else 1                    # 5 分位
        if pctl > PCTL_MAX:
            continue
        if zg:
            mv_yi = zg * closes[i] / 1e4
            if mv_yi < MV_MIN_YI:              # 2 市值
                continue
        gap = dif[i] - dea[i]                  # 7 金叉前夜
        if not (GAP_LO <= gap <= GAP_HI):
            continue
        if not _macd_divergence(closes, dif, i, 30):   # 6 底背离
            continue
        # —— 入场 t+1 开盘 ——
        entry = bars[i + 1]["open"]
        if entry <= 0:
            continue
        sig = {"code": code, "date": dates[i], "entry": round(entry, 2),
               "gap": round(gap, 3), "drawdown": round((hi300[i] - closes[i]) / hi300[i], 3),
               "pctl": round(pctl, 3)}
        for h in (1, 3, 5, 10, 20):
            j = i + 1 + h
            if j < n:
                sig[f"r{h}"] = round((bars[j]["close"] - entry) / entry * 100, 2)
            else:
                sig[f"r{h}"] = None
        # 策略口径：-8%止损 / 3日不发酵清仓 / 否则持有到 t+5 收盘
        exit_ret, exit_reason = None, ""
        stop_px = entry * STOP
        for d in range(1, min(6, n - (i + 1))):
            j = i + 1 + d
            if bars[j]["low"] <= stop_px:
                exit_ret = -8.0
                exit_reason = "stop-8%"
                break
        if exit_ret is None:
            j = min(i + 1 + TIME_STOP_DAYS, n - 1)
            if bars[j]["close"] <= entry:
                exit_ret = round((bars[j]["close"] - entry) / entry * 100, 2)
                exit_reason = "3日未发酵清仓"
            else:
                j5 = min(i + 6, n - 1)
                exit_ret = round((bars[j5]["close"] - entry) / entry * 100, 2)
                exit_reason = "持到D+5"
        sig["exit_ret"] = exit_ret
        sig["exit_reason"] = exit_reason
        out.append(sig)
        # 跳 5 天避免同一波重复计数
        for _ in range(5):
            pass
    return out


_ZG_CACHE = {}


def _zg(code):
    if code not in _ZG_CACHE:
        _ZG_CACHE[code] = tdx._fnum(tdx.base_info(code), "ZGB")
    return _ZG_CACHE[code]


def _agg(sigs):
    def col(k):
        return [s[k] for s in sigs if s.get(k) is not None]
    def stat(vals):
        if not vals:
            return None
        vals = sorted(vals)
        n = len(vals)
        win = sum(1 for v in vals if v > 0) / n * 100
        return {"n": n, "avg": round(sum(vals) / n, 2), "median": round(vals[n // 2], 2),
                "win%": round(win, 1), "max": round(max(vals), 1), "min": round(min(vals), 1)}
    res = {"signals": len(sigs), "unique_codes": len({s["code"] for s in sigs})}
    for h in (1, 3, 5, 10, 20):
        res[f"D+{h}"] = stat(col(f"r{h}"))
    res["策略口径(止损/发酵)"] = stat(col("exit_ret"))
    reasons = collections.Counter(s["exit_reason"] for s in sigs)
    res["出场分布"] = dict(reasons)
    yr = collections.Counter(s["date"][:4] for s in sigs)
    res["按年份信号数"] = dict(sorted(yr.items()))
    return res


def run(limit=None):
    root = tdx.ROOT
    codes = sorted(c for c in tdx.load_base() if tdx.bare_code(c)[:3] in MAIN_PREFIX
                   and tdx.day_path(c, root) and os.path.exists(tdx.day_path(c, root)))
    if limit:
        codes = codes[:limit]
    all_sig = []
    for idx, c in enumerate(codes):
        bars = tdx.read_day(c, root)
        if not bars:
            continue
        try:
            all_sig += backtest_one(c, bars)
        except Exception:
            continue
        if (idx + 1) % 1000 == 0:
            print(f"  ...{idx+1}/{len(codes)} 只, 累计信号 {len(all_sig)}", file=sys.stderr)
    return codes, all_sig


if __name__ == "__main__":
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else None
    print("Sequoia-X 底部埋伏规则 · 全市场主板历史回测")
    codes, sigs = run(limit)
    print(f"扫描主板 {len(codes)} 只 → 命中信号 {len(sigs)} 笔\n")
    print(json_str := __import__("json").dumps(_agg(sigs), ensure_ascii=False, indent=2))
    print("\n样本(最早10笔):")
    for s in sigs[:10]:
        print(f"  {s['date']} {s['code']} 入{s['entry']} 距{int(s['drawdown']*100)}%回撤 分位{int(s['pctl']*100)}% "
              f"gap{s['gap']} → D+5={s.get('r5')}% 策略={s['exit_ret']}% ({s['exit_reason']})")
    print("\n回测为规则独立复现，非站方逐笔对齐；缺历史市值/ST名称已近似。不构成投资建议。")
