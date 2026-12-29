#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙虎榜净买缓存读取层（J_S1 v2 的「T 日净买」数据源）。

纪律：缺数据返回 None（缺 ≠ 0）；只读目标日当天记录（PIT），不做跨日累计。

缓存目录（按顺序搜索）：
  1) 环境变量 BANBAN_LHB_DIR（多个目录用 os.pathsep 分隔）
  2) <repo>/.cache/lhb/

支持的文件格式（按文件名扫描；同日按优先级覆盖：日文件 > 月文件 > 聚合文件）：
  a) 月文件  lhb_YYYYMM01_YYYYMM30.json : { "YYYYMMDD": { "000004": {"name": "...", "net": -3474891.0}, ... } }
  b) 日文件  lhb_YYYYMMDD.json          : { "date": "YYYYMMDD", "items": { "code": {"name": "...", "net": ...} } }
             或 { "YYYYMMDD": { "code": {...} } } 或 { "date":..., "total":..., "items":... }
  c) 聚合文件 factors.json              : { "lhb": { "YYYY-MM-DD": { "code": net, ... }, ... }, ... }
  d) 东财原始响应 lhb_YYYYMMDD.json      : { "result": { "data": [ {"SECURITY_CODE":..., "BILLBOARD_NET_AMT":...} ] } }

对外 API：
  day_map(target)            -> {code: {"net": float, "name": str}} | None（该日无数据）
  net_on(code, target)       -> float | None
  names_on(target)           -> {code: name} | None
  positive_codes(target, mainboard_only=False) -> [code] | None（None=当日无数据；[]=有数据但无净买>0）
  clear_cache()              -> 清空内存缓存（测试用）
"""
import glob
import json
import os
import re

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DEFAULT_DIR = os.path.join(_ROOT, ".cache", "lhb")

_CACHE = {}   # dirs_tuple -> {date: {code: {"net": float, "name": str}}}

_MAINBOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")


def _dirs():
    out = []
    env = os.environ.get("BANBAN_LHB_DIR", "")
    if env:
        out.extend(p for p in env.split(os.pathsep) if p)
    out.append(_DEFAULT_DIR)
    seen, res = set(), []
    for d in out:
        if d not in seen:
            seen.add(d)
            res.append(d)
    return tuple(res)


def _norm_date(target):
    s = str(target or "").strip()
    if not s:
        return ""
    digits = re.sub(r"\D", "", s)
    return digits if len(digits) == 8 else ""


def _norm_record(v):
    """把一条记录归一为 {"net": float, "name": str}；失败返回 None。"""
    if isinstance(v, dict):
        net = v.get("net", v.get("BILLBOARD_NET_AMT"))
        if net is None:
            return None
        try:
            net = float(net)
        except (TypeError, ValueError):
            return None
        name = v.get("name") or v.get("SECURITY_NAME_ABBR") or ""
        return {"net": net, "name": str(name)}
    if isinstance(v, (int, float)):
        return {"net": float(v), "name": ""}
    return None


def _ingest_file(store, prio, path, pr):
    fn = os.path.basename(path)
    try:
        with open(path, encoding="utf-8") as f:
            j = json.load(f)
    except Exception:
        return
    if not isinstance(j, dict):
        return

    def add(date, items):
        if not date or not isinstance(items, dict) or not items:
            return
        old = prio.get(date, -1)
        if old > pr:
            return
        recs = {}
        for code, v in items.items():
            r = _norm_record(v)
            if r is None:
                continue
            recs[str(code).strip()[-6:]] = r
        if not recs:
            return
        if old == pr and date in store:
            for c, r in recs.items():
                store[date].setdefault(c, r)
        else:
            store[date] = recs
            prio[date] = pr

    # c) 聚合文件 {"lhb": {"YYYY-MM-DD": {code: net}}}
    if isinstance(j.get("lhb"), dict):
        for d, items in j["lhb"].items():
            add(_norm_date(d), items)
        return
    # b2) {"YYYYMMDD": {code: {...}}}
    if j and all(_norm_date(k) for k in j.keys()):
        for d, items in j.items():
            add(_norm_date(d), items)
        return
    # a/b/d) 带 date + items 或 result.data 的日文件
    date = _norm_date(j.get("date"))
    if not date:
        m = re.search(r"lhb_(\d{8})", fn)
        date = m.group(1) if m else _norm_date(fn)
    items = j.get("items")
    if isinstance(items, dict) and date:
        add(date, items)
        return
    res = j.get("result")
    if isinstance(res, dict) and isinstance(res.get("data"), list) and date:
        rows = {}
        for row in res["data"]:
            if not isinstance(row, dict):
                continue
            code = str(row.get("SECURITY_CODE") or "")[-6:]
            net = row.get("BILLBOARD_NET_AMT", row.get("net"))
            if not code or net is None:
                continue
            rows[code] = {"net": net, "name": row.get("SECURITY_NAME_ABBR", "")}
        add(date, rows)


def _prio_for(fn):
    """优先级：月文件 2；日文件 3；聚合 factors.json 1。"""
    if fn == "factors.json":
        return 1
    if re.match(r"lhb_\d{8}_\d{8}\.json$", fn):
        return 2
    return 3


def _load_all():
    key = _dirs()
    if key in _CACHE:
        return _CACHE[key]
    store, prio = {}, {}
    for d in key:
        if not os.path.isdir(d):
            continue
        for p in sorted(glob.glob(os.path.join(d, "*.json"))):
            fn = os.path.basename(p)
            if fn == "factors.json" or re.match(r"lhb_\d{8}(_\d{8})?\.json$", fn):
                _ingest_file(store, prio, p, _prio_for(fn))
    _CACHE[key] = store
    return store


def clear_cache():
    _CACHE.clear()


# ---- 对外 API ---------------------------------------------------------------
def day_map(target):
    date = _norm_date(target)
    if not date:
        return None
    recs = _load_all().get(date)
    return {c: dict(r) for c, r in recs.items()} if recs else None


def net_on(code, target):
    recs = day_map(target)
    if not recs:
        return None
    r = recs.get(str(code or "").strip()[-6:])
    return None if r is None else r["net"]


def names_on(target):
    recs = day_map(target)
    if not recs:
        return None
    return {c: r.get("name", "") for c, r in recs.items() if r.get("name")}


def positive_codes(target, mainboard_only=False):
    recs = day_map(target)
    if recs is None:
        return None
    out = sorted(c for c, r in recs.items() if r["net"] > 0)
    if mainboard_only:
        out = [c for c in out if c.startswith(_MAINBOARD_PREFIXES)]
    return out


if __name__ == "__main__":
    import sys
    t = sys.argv[1] if len(sys.argv) > 1 else ""
    print("dirs:", _dirs())
    print("day:", t, "records=", len(day_map(t) or {}))
    print("positive:", (positive_codes(t) or [])[:20])
