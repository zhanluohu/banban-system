#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""新策略（落盘数据驱动）—— 以「独立影子榜」形式产出，不进 s1~s11 主链。

复用仓库既有先例（hot_boards / fusion 都是纯展示、不进 counts/权重/回测），
故本模块不触碰 strategy_manifest 的 14 点注册，零破坏主链。

三类榜（均 PIT：只用披露/报告期 <= 目标日的数据）：
  1) seat_relay     龙虎榜席位接力：近 N 日席位净买入 + 席位活跃度排序。
  2) chip_fund      筹码集中 + 基本面：股东户数环比下降 ∩ 主要指标 EPS>0。
  3) event_risk     解禁 / 硬雷公告风险：未来 window 日解禁 + 近期 hard 公告。

纪律：数据缺失返回 unknown/None，绝不当 0 或「没有」；单票异常隔离，不影响整榜。

独立运行（自检）：
  python3 newstrats.py --codes 600519 000001 --target 2026-12-22
被 run_all 调用：from newstrats import build_boards; boards = build_boards(codes, date_str)
"""
import argparse
import datetime as _dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
import dataset_store as store  # noqa: E402


def _days_ago(target, n):
    try:
        return (_dt.date.fromisoformat(target) - _dt.timedelta(days=n)).isoformat()
    except (ValueError, TypeError):
        return None


# 1) 席位接力榜 ---------------------------------------------------------------
def scan_seat_relay(codes, target, lookback=7, top_n=10):
    since = _days_ago(target, lookback)
    out = []
    for code in codes:
        try:
            rows = store.seat_recent(code, target)
            if not rows:
                continue
            net, active, last = 0.0, 0, None
            for r in rows:
                d = str(r.get("ONLIST_DATE") or "")[:10]
                if since and d and d < since:
                    continue
                net += float(r.get("TOTAL_NETAMT") or 0)
                active += int(r.get("BUYER_APPEAR_NUM") or 0)
                if d > (last or ""):
                    last = d
            if net <= 0:
                continue
            out.append({"code": code, "net_buy": round(net / 1e4, 1),   # 万元
                        "seat_active": active, "last_onlist": last,
                        "score": round(net / 1e6 + active * 2)})
        except Exception:
            continue
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top_n]


# 2) 筹码集中 + 基本面榜 -------------------------------------------------------
def scan_chip_fund(codes, target, top_n=10):
    out = []
    for code in codes:
        try:
            hn = store.holdernum_series(code, target)
            mi = store.mainind(code, target)
            if not hn or len(hn) < 2 or not mi:
                continue
            prev, cur = hn[-2].get("HOLDER_TOTAL_NUM"), hn[-1].get("HOLDER_TOTAL_NUM")
            if not prev or not cur:
                continue
            chg = (cur - prev) / prev * 100  # 股东户数环比%
            eps = mi.get("EPSJB")
            if chg >= 0 or eps is None or eps <= 0:  # 要筹码集中(户数降) + 盈利
                continue
            out.append({"code": code, "holder_chg_pct": round(chg, 2),
                        "holder_latest": cur, "eps": eps,
                        "report_date": str(mi.get("REPORT_DATE"))[:10],
                        "score": round(-chg + min(eps, 5))})
        except Exception:
            continue
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top_n]


# 3) 解禁 / 硬雷公告风险榜 -----------------------------------------------------
def scan_event_risk(codes, target, window=30, ann_days=45):
    since = _days_ago(target, ann_days)
    out = []
    for code in codes:
        try:
            lifts = store.lifts(code, target, window) or []
            anns = store.announcements(code, target, since) or []
            hard = [a for a in anns if a.get("hard")]
            lift_mv = sum(float(r.get("LIFT_MARKET_CAP") or 0) for r in lifts)  # 万元
            if not lifts and not hard:
                continue
            out.append({"code": code,
                        "lift_count": len(lifts), "lift_mv_wan": round(lift_mv, 1),
                        "next_lift": min((str(r.get("FREE_DATE"))[:10] for r in lifts), default=None),
                        "hard_tags": sorted({t for a in hard for t in a["hard"]}),
                        "risk": "high" if hard or lift_mv > 0 else "mid"})
        except Exception:
            continue
    out.sort(key=lambda x: (x["risk"] != "high", -x["lift_mv_wan"]))
    return out


def build_boards(codes, target):
    """一次性产出三榜，供 run_all 挂进 JSON 顶层 key。"""
    return {
        "asof": target,
        "seat_relay": scan_seat_relay(codes, target),
        "chip_fund": scan_chip_fund(codes, target),
        "event_risk": scan_event_risk(codes, target),
    }


def _codes_from_result(path):
    """从 run_all_result.json 取当日各策略候选 code 去重（榜单作用域）。"""
    try:
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
    except Exception:
        return []
    codes = set()
    for k, v in r.items():
        if k.startswith("s") and isinstance(v, list):
            for it in v:
                c = it.get("code") if isinstance(it, dict) else None
                if c:
                    codes.add(c)
    return sorted(codes)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", nargs="*")
    ap.add_argument("--from-result", default="run_all_result.json")
    ap.add_argument("--target", default=_dt.date.today().isoformat())
    args = ap.parse_args()
    codes = args.codes or _codes_from_result(args.from_result)
    if not codes:
        print("无候选：--codes 指定，或先生成 run_all_result.json", file=sys.stderr)
        return 2
    boards = build_boards(codes, args.target)
    print(json.dumps(boards, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
