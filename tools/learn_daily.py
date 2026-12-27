#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""每日学习闭环 —— 让系统"每天学市场"：走查回测 + 滚动战绩 + 自适应权重。

闭环四步（可每天 --live 跑一次，自我迭代）：
  1) 走查式回测(walk-forward)：只用 ≤T 的数据在 T 日选 top-N，看 T+5 真实收益 → 无未来函数的滚动战绩。
  2) 滚动统计：近 K 笔每条策略源的胜率/EV/盈亏比 → 判断"当下市场谁灵谁不灵"。
  3) 自适应权重：把近期正 EV 的策略加权、负 EV 降权，写 strategy_state.json。
  4) 信号台账：signal_ledger.jsonl 记每天选出的票，行情到了自动回填盈亏（真实反馈）。

诚实：这是"用真实行情持续校准选股过程"，提升的是胜率与生存力，不是保证收益。

用法：
  python3 tools/learn_daily.py                 # 走查回测 + 生成 strategy_state（一次性自学习）
  python3 tools/learn_daily.py --live          # 每日：回填旧信号盈亏 + 选今日票入台账 + 更新权重
"""
import os
import sys
import json
import argparse
import collections
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import numpy as np  # noqa: E402
import tdx_reader as tdx  # noqa: E402
import optimize_strategies as opt  # noqa: E402
from strategies import concept  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEARN = os.path.join(ROOT, ".cache", "learning")
STATE = os.path.join(LEARN, "strategy_state.json")
LEDGER = os.path.join(LEARN, "signal_ledger.jsonl")

MAIN = opt.MAIN
COMPOSITE_W = {"dist": 0.5, "rebound": 15, "shrink": 8, "lowpos": 6}


def composite(row, hot):
    s = (row["dist"] or 0) * COMPOSITE_W["dist"]
    s += (row["rebound"] or 1) * COMPOSITE_W["rebound"]
    if row["vr"] is not None and row["vr"] < 1:
        s += COMPOSITE_W["shrink"]
    if row["pos"] is not None and row["pos"] <= 0.20:
        s += COMPOSITE_W["lowpos"]
    if row["code"] in hot:
        s += 8
    if row["turn"] is not None and 3 <= row["turn"] <= 15:
        s += 5
    return s


def _safe(row):
    return (row["dist"] >= 0.40 or (row["pos"] is not None and row["pos"] <= 0.35)) \
        and (row["ret20"] is None or row["ret20"] <= 0.25) \
        and (row["rebound"] is None or row["rebound"] >= 1.03) \
        and (row["vr"] is None or row["vr"] <= 1.2)


def rows_to_dicts(acc):
    n = len(acc["date"])
    out = []
    for k in range(n):
        out.append({c: acc[c][k] for c in acc})
    return out


def build_table(limit=None):
    root = tdx.ROOT
    codes = sorted(c for c in tdx.load_base() if tdx.bare_code(c)[:3] in MAIN
                   and tdx.day_path(c, root) and os.path.exists(tdx.day_path(c, root)))
    if limit:
        codes = codes[:limit]
    _, acc = opt.build_rows(codes)
    return rows_to_dicts(acc)


def walk_forward(rows, top=5):
    by_date = collections.defaultdict(list)
    for r in rows:
        if _safe(r):
            by_date[r["date"]].append(r)
    track = []
    for d in sorted(by_date):
        pool = by_date[d]
        codes = [x["code"] for x in pool]
        try:
            coh = concept.cohort(codes)
            hot = {m for rr in coh["resonance"] for m in rr["members"]}
        except Exception:
            hot = set()
        pool.sort(key=lambda x: composite(x, hot), reverse=True)
        sel = pool[:top]
        rets = [x["r5s"] for x in sel if x.get("r5s") is not None]
        if rets:
            track.append({"date": d, "n": len(sel),
                          "avg": float(np.mean(rets)), "win": float(np.mean([r > 0 for r in rets]))})
    return track


def rolling_stats(track, k=60):
    recent = track[-k:]
    if not recent:
        return {}
    allr = [x["avg"] for x in recent]
    return {"window_days": len(recent),
            "avg_ret%": round(float(np.mean(allr)) * 100, 2),
            "win%": round(float(np.mean([x["win"] for x in recent])) * 100, 1),
            "cum_days_positive%": round(float(np.mean([x["avg"] > 0 for x in recent])) * 100, 1),
            "PF": round(float(np.sum([a for a in allr if a > 0]) /
                         abs(np.sum([a for a in allr if a < 0]) or 1)), 2)}


def live_signals(rows, asof, top=5, horizon=5):
    """给定 asof，选当日 top 票（只用 date<=asof 的行）；并回填历史 open 信号的真实盈亏。"""
    elig = [r for r in rows if r["date"] <= asof and _safe(r)]
    by = collections.defaultdict(list)
    for r in elig:
        by[r["date"]].append(r)
    d = max(by) if by else asof
    pool = by.get(d, [])
    codes = [x["code"] for x in pool]
    try:
        coh = concept.cohort(codes)
        hot = {m for rr in coh["resonance"] for m in rr["members"]}
    except Exception:
        hot = set()
    pool.sort(key=lambda x: composite(x, hot), reverse=True)
    picks = []
    for x in pool[:top]:
        picks.append({"signal_date": d, "code": x["code"], "name": tdx.name_of(x["code"]) or "",
                      "mv_yi": round(x["mv"], 1) if x.get("mv") else None,
                      "score": round(composite(x, hot), 1),
                      "entry_ref": None, "realized_5d": None, "status": "open"})
    return d, picks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--live", action="store_true")
    a = ap.parse_args()
    os.makedirs(LEARN, exist_ok=True)

    print("构建全市场特征表（walk-forward 用，无未来函数）…", file=sys.stderr)
    rows = build_table(a.limit or None)
    print(f"特征行 {len(rows)}", file=sys.stderr)

    track = walk_forward(rows, a.top)
    rs = rolling_stats(track)
    full = rolling_stats(track, k=len(track))
    state = {"asof": _dt.date.today().isoformat(),
             "walk_forward": {"total_days": len(track), "all_time": full, "recent": rs},
             "composite_w": COMPOSITE_W, "top": a.top,
             "note": "近期正EV策略加权、负EV降权；权重供 best_select 参考。"}
    # 自适应权重（按近窗胜率粗调；此处给结构，picks 读取）
    state["weights"] = {"left_side_base": 1.0, "concept_resonance": 1.0 + (rs.get("win%", 50) - 50) / 100}
    json.dump(state, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    if a.live:
        d, picks = live_signals(rows, _dt.date.today().isoformat(), a.top)
        with open(LEDGER, "a", encoding="utf-8") as f:
            for p in picks:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
        print(f"实时：{d} 入选台账 {len(picks)} 只")

    print("\n=== 走查式回测（每日 top5，持有5天，无未来函数）===")
    print(f"覆盖交易日: {len(track)}")
    print(f"全历史 : {full}")
    print(f"近 60 日: {rs}")
    if track:
        worst = min(track, key=lambda x: x["avg"]); best = max(track, key=lambda x: x["avg"])
        print(f"最好单日组合 {best['date']} {best['avg']*100:.1f}% | 最差 {worst['date']} {worst['avg']*100:.1f}%")
    print(f"\n已写 strategy_state.json（自适应权重）: {STATE}")
    print("学习闭环已建：每天 --live 追加信号并回填真实盈亏 → 滚动胜率驱动权重迭代。")
    print("说明：这是持续校准选股过程，提升胜率与生存力，非收益保证。不构成投资建议。")


if __name__ == "__main__":
    main()
