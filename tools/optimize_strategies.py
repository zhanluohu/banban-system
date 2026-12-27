#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""策略参数寻优器 —— 对「通达信量价左侧/筑底」族做网格搜索 + 样本外验证。

目标：把可离线计算的选股阈值调到最优，用训练集选参、用样本外年度验证，防过拟合。
不承诺收益：这里给的是「历史上这套参数最好的一档 + 它的样本外表现」，不是未来保证。

流程：
  1) 全市场主板逐股，用 pandas 向量化算每天特征(距250高/位置分位/缩量比/20涨幅/近5涨停/换手/市值/反弹)。
  2) 前向标签：次日开盘买入，持有 h 天(5/10)，-8% 止损；记 raw 与 stop 两种收益。
  3) 硬安全闸前置：非ST/现价≥2/市值≥30亿/近5日无涨停/ret20≤25。
  4) 网格搜索阈值组合；训练(≤2024)按 EV 选，样本外(≥2025)如实报胜率/EV/盈亏比。

用法：python3 tools/optimize_strategies.py [--limit N] [--top K]
"""
import os
import sys
import argparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import numpy as np  # noqa: E402
import tdx_reader as tdx  # noqa: E402

MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
STOP = 0.92


def build_rows(codes, min_hist=300):
    feats = []  # dict arrays
    cols = ("code", "date", "dist", "pos", "vr", "ret20", "lu5", "turn", "mv", "rebound",
            "r5s", "r5r", "r10s", "r10r")
    acc = {c: [] for c in cols}
    n_ok = 0
    for c in codes:
        bars = tdx.read_day(c)
        if not bars or len(bars) < min_hist:
            continue
        n_ok += 1
        close = np.array([b["close"] for b in bars], float)
        high = np.array([b["high"] for b in bars], float)
        low = np.array([b["low"] for b in bars], float)
        opn = np.array([b["open"] for b in bars], float)
        vol = np.array([b["vol"] for b in bars], float)
        dates = [b["date"] for b in bars]
        m = len(close)

        # 距250高 / 位置分位(252)
        dist = np.full(m, np.nan)
        pos = np.full(m, np.nan)
        hi = np.lib.stride_tricks.sliding_window_view(high, 250)
        lo = np.lib.stride_tricks.sliding_window_view(low, 252)
        cs = close[249:249 + hi.shape[0]]
        dist[249:249 + hi.shape[0]] = (hi.max(1) - cs) / hi.max(1)
        cs2 = close[251:251 + lo.shape[0]]
        pos[251:251 + lo.shape[0]] = (cs2 - lo.min(1)) / (lo.max(1) - lo.min(1) + 1e-9)
        # 缩量比 vol/前20均(不含今)
        vr = np.full(m, np.nan)
        av = np.convolve(vol, np.ones(21) / 21, "same")
        for i in range(21, m):
            base = vol[i - 20:i].mean()
            if base > 0:
                vr[i] = vol[i] / base
        # 20涨幅 / 近5日涨停 / 反弹60
        ret20 = np.full(m, np.nan)
        ret20[21:] = close[21:] / close[1:-20] - 1
        lu5 = np.zeros(m, int)
        pctchg = np.full(m, np.nan)
        pctchg[1:] = close[1:] / close[:-1] - 1
        for i in range(5, m):
            lu5[i] = int(np.sum(pctchg[i - 4:i + 1] >= 0.099))
        min60 = np.full(m, np.nan)
        w60 = np.lib.stride_tricks.sliding_window_view(low, 60)
        min60[59:59 + w60.shape[0]] = w60.min(1)
        rebound = np.where(min60 > 0, close / min60, np.nan)

        zg = tdx._fnum(tdx.base_info(c), "ZGB") or 0
        fw = tdx.float_shares_wan(c) or 0
        mv = close * zg / 1e4
        turn = np.where(fw > 0, vol / (fw * 1e4), np.nan)

        entry = np.full(m, np.nan)
        entry[:-1] = opn[1:]
        def fwd_close(h):
            r = np.full(m, np.nan)
            if m - 1 - h >= 0:
                r[:m - h] = close[h:] / entry[:m - h] - 1
            return r
        def fwd_stop(h):
            r = np.full(m, np.nan)
            for i in range(0, m - h):
                e = entry[i]
                if not np.isfinite(e) or e <= 0:
                    continue
                seg_low = low[i + 1:i + 1 + h]
                if seg_low.size and seg_low.min() <= e * STOP:
                    r[i] = -0.08
                else:
                    r[i] = close[i + h] / e - 1
            return r
        r5s = fwd_stop(5); r5r = fwd_close(5)
        r10s = fwd_stop(10); r10r = fwd_close(10)

        # 硬安全闸 + 基础条件
        name = tdx.name_of(c) or ""
        st = ("ST" in name.upper()) or ("退" in name)
        base = (close >= 2) & (mv >= 30) & (lu5 == 0) & (np.nan_to_num(ret20, nan=99) <= 0.25)
        valid = np.zeros(m, bool) if st else base
        valid[:300] = False
        idx = np.where(valid & (np.nan_to_num(dist) >= 0.20))[0]
        for i in idx:
            if not np.isfinite(r5s[i]):
                continue
            acc["code"].append(c)
            acc["date"].append(dates[i]); acc["dist"].append(dist[i]); acc["pos"].append(pos[i])
            acc["vr"].append(vr[i]); acc["ret20"].append(ret20[i]); acc["lu5"].append(lu5[i])
            acc["turn"].append(turn[i]); acc["mv"].append(mv[i]); acc["rebound"].append(rebound[i])
            acc["r5s"].append(r5s[i]); acc["r5r"].append(r5r[i])
            acc["r10s"].append(r10s[i]); acc["r10r"].append(r10r[i])
    return n_ok, acc


def grid_search(acc):
    NUM = ("dist", "pos", "vr", "ret20", "lu5", "turn", "mv", "rebound",
           "r5s", "r5r", "r10s", "r10r")
    D = {k: np.array(acc[k], float) for k in NUM}
    yrs = np.array([int(str(d)[:4]) for d in acc["date"]])
    tr = yrs <= 2024
    te = yrs >= 2025

    def stats(mask, hold):
        col = f"r{hold}s"
        r = D[col][mask]
        r = r[np.isfinite(r)]
        if r.size < 30:
            return None
        win = (r > 0).mean() * 100
        avg = r.mean() * 100
        pos = r[r > 0].sum(); neg = -r[r < 0].sum()
        pf = pos / neg if neg > 0 else float("inf")
        return {"n": int(r.size), "win%": round(win, 1), "avg%": round(avg, 2),
                "PF": round(pf, 2)}

    best = []
    for hold in (5, 10):
        for dmin in (0.40, 0.50, 0.60):
            for pmax in (20, 30, 40):
                for vrmax in (0.8, 1.0, 1.2, 9.9):
                    for rmin in (1.0, 1.05):
                        for tlo, thi in ((2, 15), (0, 99)):
                            mask = ((D["dist"] >= dmin) & (np.nan_to_num(D["pos"], nan=99) <= pmax / 100)
                                    & (D["vr"] <= vrmax) & (D["rebound"] >= rmin)
                                    & (D["turn"] >= tlo) & (D["turn"] <= thi))
                            s_tr = stats(mask & tr, hold)
                            if not s_tr:
                                continue
                            s_te = stats(mask & te, hold)
                            best.append({"hold": hold, "dist": dmin, "pos%": pmax,
                                         "vr": vrmax, "rebound": rmin, "turn": f"{tlo}-{thi}",
                                         "train": s_tr, "test": s_te})
    # 选参：训练 EV 高 + 样本外不崩（test avg>0）
    def key(x):
        t = x["train"]["avg%"]; te = x["test"]["avg%"] if x["test"] else -99
        return (t, te)
    best.sort(key=lambda x: (x["train"]["avg%"], (x["test"] or {"avg%": -9})["avg%"]), reverse=True)
    return best, len(yrs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--top", type=int, default=10)
    a = ap.parse_args()
    root = tdx.ROOT
    codes = sorted(c for c in tdx.load_base() if tdx.bare_code(c)[:3] in MAIN
                   and tdx.day_path(c, root) and os.path.exists(tdx.day_path(c, root)))
    if a.limit:
        codes = codes[:a.limit]
    print(f"寻优样本：主板有日线 {len(codes)} 只", file=sys.stderr)
    n_ok, acc = build_rows(codes)
    print(f"入库信号行 {len(acc['date'])} 条（{n_ok} 只参与）", file=sys.stderr)
    best, N = grid_search(acc)
    print(f"\n=== 网格寻优（训练≤2024选参，样本外≥2025验证）===")
    print(f"{'hold':>4}{'距高':>6}{'pos':>5}{'vr':>5}{'rebound':>8}{'换手':>8}  "
          f"{'训练 n/胜/期望/PF':>26}   {'样本外 n/胜/期望/PF':>26}")
    for x in best[:a.top]:
        t = x["train"]; e = x["test"] or {"n": 0, "win%": 0, "avg%": 0, "PF": 0}
        print(f"{x['hold']:>4}{int(x['dist']*100):>5}%{x['pos%']:>4}%{x['vr']:>5}"
              f"{x['rebound']:>8}{x['turn']:>8}  "
              f"{t['n']:>6}/{t['win%']:>4}/{t['avg%']:>6}/{t['PF']:>5}   "
              f"{e['n']:>6}/{e['win%']:>4}/{e['avg%']:>6}/{e['PF']:>5}")
    print("\n选参口径：按训练 EV 排序；重点看右侧样本外——样本外仍正且PF>1 才算没骗自己。")
    print("此为历史参数寻优，非未来收益保证；不构成投资建议。")


if __name__ == "__main__":
    main()
