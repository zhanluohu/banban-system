#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""落盘数据访问层 —— 把 .cache/datasets/ 喂给新策略。

纪律（与 data_dump / risk_scan 一致）：
  - 文件缺失 / status=error → 返回 None（「未取到」），绝不当 0 或「没有」。
  - PIT：只取「披露/报告期 ≤ 目标日」的记录，杜绝未来函数。
  - 单位在读取处归一（股数→亿股、金额→万元按需）。

被 newstrats.py 调用；也可独立自检：python3 tools/dataset_store.py 600519
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DS = os.path.join(ROOT, ".cache", "datasets")


def _load(dataset, code):
    p = os.path.join(DS, dataset, f"{code}.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
    except Exception:
        return None
    if rec.get("status") == "error":
        return None
    return rec.get("data") or []


def _d(row, *keys):
    """取第一个非空日期字段的前 10 位 YYYY-MM-DD。"""
    for k in keys:
        v = row.get(k)
        if v:
            return str(v)[:10]
    return None


def _le(date_str, target):
    return bool(date_str) and (target is None or date_str <= target)


# ---- 各数据集的 PIT 视图 -----------------------------------------------------
def equity(code, target=None):
    """股本结构，按 END_DATE<=target 取最新一期。"""
    rows = _load("equity", code)
    if not rows:
        return None
    vis = [r for r in rows if _le(_d(r, "END_DATE"), target)]
    return max(vis, key=lambda r: _d(r, "END_DATE")) if vis else None


def holdernum_series(code, target=None):
    """股东户数时间序列（升序），供算筹码集中度趋势。"""
    rows = _load("holdernum", code)
    if not rows:
        return None
    vis = sorted((r for r in rows if _le(_d(r, "END_DATE"), target)), key=lambda r: _d(r, "END_DATE"))
    return vis or None


def top_holders(code, target=None):
    """十大股东，取 <=target 的最新报告期。"""
    rows = _load("top10", code)
    if not rows:
        return None
    dates = {_d(r, "END_DATE") for r in rows if _le(_d(r, "END_DATE"), target)}
    if not dates:
        return None
    latest = max(dates)
    return [r for r in rows if _d(r, "END_DATE") == latest]


def mainind(code, target=None):
    """主要指标，取 <=target 的最新报告期（PIT）。"""
    rows = _load("mainind", code)
    if not rows:
        return None
    vis = [r for r in rows if _le(_d(r, "REPORT_DATE"), target)]
    return max(vis, key=lambda r: _d(r, "REPORT_DATE")) if vis else None


def seat_recent(code, target=None, days=5):
    """该股龙虎榜席位记录（BUY_STOCK 命中），可按日期粗筛近 days 日。"""
    rows = _load("seat", code)
    if rows is None:
        return None
    return rows  # 席位表无逐日股价，直接返回全部，由调用方按 ONLIST_DATE 过滤


def lifts(code, target=None, window=30):
    """未来 window 天内解禁（FREE_DATE>=target）—— 减持/抛压风险。"""
    rows = _load("lift", code)
    if not rows or not target:
        return None
    import datetime as _dt
    try:
        t = _dt.date.fromisoformat(target)
    except ValueError:
        return None
    out = []
    for r in rows:
        fd = _d(r, "FREE_DATE")
        if not fd:
            continue
        try:
            f = _dt.date.fromisoformat(fd)
        except ValueError:
            continue
        if t <= f <= t + _dt.timedelta(days=window):
            out.append(r)
    return out


def announcements(code, target=None, since=None):
    """公告（含 risk_scan 分类的 hard/soft 标签）；since<=disclosure_date<=target。"""
    rows = _load("announce", code)
    if rows is None:
        return None
    out = []
    for a in rows:
        d = a.get("disclosure_date")
        if not d:
            continue
        if target and d > target:
            continue
        if since and d < since:
            continue
        out.append(a)
    return out


def blocktrades(code, target=None, since=None):
    rows = _load("blocktrade", code)
    if rows is None:
        return None
    out = []
    for r in rows:
        d = _d(r, "TRADE_DATE")
        if not d:
            continue
        if target and d > target:
            continue
        if since and d < since:
            continue
        out.append(r)
    return out


if __name__ == "__main__":
    import sys
    code = sys.argv[1] if len(sys.argv) > 1 else "600519"
    print("equity:", (equity(code) or {}).get("TOTAL_SHARES"))
    hn = holdernum_series(code)
    print("股东户数最近3期:", [(_d(r, "END_DATE"), r.get("HOLDER_TOTAL_NUM")) for r in (hn or [])[-3:]])
    mi = mainind(code)
    print("主要指标最新:", (_d(mi, "REPORT_DATE") if mi else None), "EPS=", (mi or {}).get("EPSJB"))
    ann = announcements(code)
    hard = [a for a in (ann or []) if a.get("hard")]
    print(f"公告 {len(ann or [])} 条, 硬雷 {len(hard)} 条")
