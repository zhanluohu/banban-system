#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""banban-system 公开数据落盘引擎 —— D-P2 backlog 全量实现

按 docs/任务单-数据落盘-20261222.md 的规划落地，覆盖：
  D-P2-7  股本结构          东财 RPT_F10_EH_EQUITY
  D-P2-8  股东户数 / 十大股东  东财 RPT_F10_EH_HOLDERNUM / RPT_F10_EH_FREEHOLDERS
  历史基本面 PIT  主要指标    东财 RPT_F10_FINANCE_MAINFINADATA
  大宗交易          东财 RPT_DATA_BLOCKTRADE
  限售解禁          东财 RPT_LIFT_STAGE
  D-P2-6  龙虎榜席位         东财 RPT_OPERATEDEPT_ACTIVE (按 BUY_STOCK 过滤)
  D-P2-10 公告排雷+披露时间戳  巨潮 hisAnnouncement (官方源) + risk_scan 词表分类
  D-P2-2* 概念成分快照        东财 push2 clist (仅当前, 历史成分仍为缺口)

纪律（沿用仓库）：
  探 schema -> 分页 -> 节流 -> 断点续跑 -> 每批回报 行数/覆盖/校验。
  接口失败记 status=error 当「未取到」，绝不当「没有」。东财宽表 pageSize 过大会
  返回 code 9701「服务器繁忙」，按数据集配页大小并对繁忙做退避重试。

输出：.cache/datasets/<dataset>/<code>.json   （.cache 已 gitignore，不入库）

用法：
  python3 tools/data_dump.py --codes 600519 000001
  python3 tools/data_dump.py --codes 600519 --datasets equity,mainind,announce
  python3 tools/data_dump.py --universe universe.txt --limit 300 --sleep 0.4
  python3 tools/data_dump.py --list
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    from risk_scan import classify_title  # 公告排雷唯一真源
except Exception:  # risk_scan 依赖缺失时降级为不分类，仍落原始公告
    def classify_title(title):
        return []

OUT = os.path.join(ROOT, ".cache", "datasets")
# 可选：dump_universe.py 产出的 code->orgId 映射，命中则公告落盘免逐票 topSearch
_MAP = os.path.join(OUT, "orgid_map.json")
_ORGID_MAP = {}
if os.path.exists(_MAP):
    try:
        with open(_MAP, encoding="utf-8") as _f:
            _ORGID_MAP = json.load(_f)
    except Exception:
        _ORGID_MAP = {}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://data.eastmoney.com/"}
CNINFO_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
             "Referer": "http://www.cninfo.com.cn/new/"}  # 巨潮拒绝东财 Referer
EM_BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
CNINFO_SEARCH = "http://www.cninfo.com.cn/new/information/topSearch/query"
CNINFO_ANN = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
PUSH2_CLIST = "https://push2.eastmoney.com/api/qt/clist/get"
PUSH2HIS_TRENDS = "https://push2his.eastmoney.com/api/qt/stock/trends2/get"

# ---- 东财 datacenter 数据集注册表 -------------------------------------------
# field: 过滤列; req: 最小校验必填列; ps: 页大小(宽表要小); suffix: 过滤值需带 .SH/.SZ
EASTMONEY = {
    "equity":    dict(report="RPT_F10_EH_EQUITY",            field="SECURITY_CODE", req=["END_DATE", "TOTAL_SHARES"], ps=500),
    "holdernum": dict(report="RPT_F10_EH_HOLDERNUM",         field="SECURITY_CODE", req=["END_DATE", "HOLDER_TOTAL_NUM"], ps=500),
    "top10":     dict(report="RPT_F10_EH_FREEHOLDERS",       field="SECURITY_CODE", req=["END_DATE", "HOLDER_NAME", "HOLD_NUM"], ps=500),
    "mainind":   dict(report="RPT_F10_FINANCE_MAINFINADATA", field="SECURITY_CODE", req=["REPORT_DATE"], ps=50),
    "blocktrade":dict(report="RPT_DATA_BLOCKTRADE",          field="SECURITY_CODE", req=["TRADE_DATE", "DEAL_PRICE", "DEAL_AMT"], ps=500),
    "lift":      dict(report="RPT_LIFT_STAGE",               field="SECURITY_CODE", req=["FREE_DATE", "CURRENT_FREE_SHARES"], ps=500),
    "seat":      dict(report="RPT_OPERATEDEPT_ACTIVE",       field="BUY_STOCK",     req=["OPERATEDEPT_NAME", "BUY_STOCK"], ps=500, suffix=True),
}
# 非东财 datacenter 数据集（单独后端）
SPECIAL = {"announce", "concept", "intraday"}


def market_of(code):
    """东财 secid 市场位：沪(60/68/5/9)=1，深(00/30/1xx)=0。"""
    return "1" if code[:2] in ("60", "68") or code[:1] in ("5", "9") else "0"


def secucode(code):
    """6 位代码 -> 东财带市场后缀 secucode（席位 BUY_STOCK 过滤需要）。"""
    if code[:2] in ("60", "68") or code[:1] in ("5", "9"):
        return code + ".SH"
    return code + ".SZ"


def is_mainboard(code):
    """仅沪深主板：60xxxx / 000-003xxxx；剔除创业/科创/北交/B 股。"""
    return code[:2] in ("60",) or code[:3] in ("000", "001", "002", "003")


# ---- HTTP -------------------------------------------------------------------
def _req(url, data=None, timeout=15, headers=None):
    body = urllib.parse.urlencode(data).encode() if data else None
    r = urllib.request.Request(url, data=body, headers=headers or UA)
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_json(url, data=None, retries=2, headers=None):
    last = None
    for a in range(retries + 1):
        try:
            return _req(url, data, headers=headers)
        except Exception as e:
            last = e
            if a < retries:
                time.sleep(1.5 * (a + 1))
    raise last


def _busy(data):
    return bool(data) and (data.get("code") == 9701 or "繁忙" in str(data.get("message", "")))


# ---- 东财分页抓取 ------------------------------------------------------------
def em_fetch(report, field, code, ps, sleep, suffix=False, busy_left=4):
    val = secucode(code) if suffix else code
    filt = f'({field}="{val}")'
    rows, page, pages = [], 1, 1
    while page <= pages:
        q = urllib.parse.urlencode({"source": "WEB", "client": "WEB", "columns": "ALL",
                                    "reportName": report, "filter": filt,
                                    "pageSize": ps, "pageNumber": page})
        try:
            data = http_json(f"{EM_BASE}?{q}")
        except Exception as e:
            return rows, f"{type(e).__name__}: {e}"
        res = (data or {}).get("result")
        if not res:
            msg = (data or {}).get("message", "success=false")
            if _busy(data):
                if page == 1 and busy_left > 0:
                    time.sleep(min(2.0 * busy_left, 12.0))
                    return em_fetch(report, field, code, ps, sleep, suffix, busy_left - 1)
                return rows, f"busy:{msg}"
            if (data or {}).get("code") in (9201, 9501):  # 空/无此报表
                return rows, None if data.get("code") == 9201 else f"no_report:{msg}"
            break
        rows.extend(res.get("data") or [])
        pages = int(res.get("pages") or 1)
        page += 1
        time.sleep(sleep)
    return rows, None


# ---- 巨潮公告（官方源 + 披露时间戳 + 排雷分类）--------------------------------
def top_search(code):
    try:
        arr = http_json(CNINFO_SEARCH, data={"keyWord": code, "maxNum": "10"}, headers=CNINFO_UA)
        for it in arr or []:
            if it.get("code") == code:
                return it.get("orgId")
    except Exception:
        pass
    return None


def cninfo_ann(code, orgid, start, end, sleep, page_size=30):
    """pageSize<=30（官方限频）；返回 rows + 分类标签。"""
    rows, page = [], 1
    while True:
        data = {"pageNum": str(page), "pageSize": str(page_size), "column": "szse",
                "tabName": "fulltext", "plate": "", "stock": f"{code},{orgid}",
                "searchkey": "", "secid": "", "category": "", "trade": "",
                "seDate": f"{start}~{end}", "sortName": "", "sortType": "", "isHLtitle": "true"}
        try:
            j = http_json(CNINFO_ANN, data=data, headers=CNINFO_UA)
        except Exception as e:
            return rows, f"{type(e).__name__}: {e}"
        anns = (j or {}).get("announcements") or []
        for a in anns:
            ts = a.get("announcementTime")
            iso = time.strftime("%Y-%m-%d", time.localtime(ts / 1000)) if ts else None
            title = a.get("announcementTitle", "")
            tags = classify_title(title)
            rows.append({"announcementId": a.get("announcementId"), "title": title,
                         "disclosure_date": iso, "pdf": a.get("adjunctUrl"),
                         "hard": [l for lv, l in tags if lv == "hard"],
                         "soft": [l for lv, l in tags if lv == "soft"]})
        if not (j or {}).get("hasMore"):
            break
        page += 1
        time.sleep(sleep)
    return rows, None


# ---- 概念成分快照（push2 clist，仅当前）--------------------------------------
def concept_members(bk_code, sleep):
    q = urllib.parse.urlencode({"pn": 1, "pz": 1000, "po": 1, "np": 1,
                                "fltt": 2, "invt": 2, "fid": "f3",
                                "fs": f"b:{bk_code}", "fields": "f12,f14,f3,f62"})
    try:
        j = http_json(f"{PUSH2_CLIST}?{q}")
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"
    diff = ((j or {}).get("data") or {}).get("diff") or []
    rows = list(diff.values()) if isinstance(diff, dict) else diff
    time.sleep(sleep)
    return rows, None


# ---- 分时 + 集合竞价（push2his trends2，iscr=1 含 9:15~9:25 竞价段）------------
def em_intraday(code, sleep, ndays=1):
    """返回当日（或近 ndays 日）分钟线，含集合竞价段；历史深度有限（东财仅留近若干日）。"""
    q = urllib.parse.urlencode({
        "secid": f"{market_of(code)}.{code}",
        "fields1": "f1,f2,f3,f7", "fields2": "f51,f53,f56,f58",
        "ndays": ndays, "iscr": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281",
    })
    try:
        j = http_json(f"{PUSH2HIS_TRENDS}?{q}")
    except Exception as e:
        return [], f"{type(e).__name__}: {e}"
    trends = ((j or {}).get("data") or {}).get("trends") or []
    rows = []
    for t in trends:
        p = str(t).split(",")
        if len(p) >= 4:
            rows.append({"datetime": p[0], "price": _num(p[1]),
                         "volume": _num(p[2]), "avg_price": _num(p[3])})
    time.sleep(sleep)
    return rows, None


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---- 校验 / 落盘 / 回报 -------------------------------------------------------
def validate(rows, req):
    ok, bad, years = 0, 0, set()
    for r in rows:
        if all(k in r and r[k] is not None for k in req):
            ok += 1
            d = str(r.get("END_DATE") or r.get("REPORT_DATE") or r.get("TRADE_DATE")
                    or r.get("FREE_DATE") or r.get("disclosure_date") or "")
            if len(d) >= 4 and d[:4].isdigit():
                years.add(d[:4])
        else:
            bad += 1
    return ok, bad, sorted(years)


def path_of(dataset, code):
    return os.path.join(OUT, dataset, f"{code}.json")


def dump_one(code, datasets, args):
    out = {}
    for name in datasets:
        dest = path_of(name, code)
        if os.path.exists(dest):
            with open(dest, encoding="utf-8") as f:
                prev = json.load(f)
            if prev.get("status") != "error":
                out[name] = prev
                continue
        if name in EASTMONEY:
            cfg = EASTMONEY[name]
            rows, err = em_fetch(cfg["report"], cfg["field"], code, cfg["ps"],
                                 args.sleep, cfg.get("suffix", False))
            req = cfg["req"]
        elif name == "announce":
            orgid = _ORGID_MAP.get(code) or top_search(code)  # 有 universe 映射则免 topSearch
            if not orgid:
                rows, err, req = [], "no_orgid", ["title", "disclosure_date"]
            else:
                rows, err = cninfo_ann(code, orgid, args.ann_start, args.ann_end, args.sleep)
                req = ["title", "disclosure_date"]
        elif name == "concept":
            rows, err = concept_members(args.concept, args.sleep)
            req = ["f12", "f14"]
        elif name == "intraday":
            rows, err = em_intraday(code, args.sleep, args.ndays)
            req = ["datetime", "price"]
        else:
            continue
        ok, bad, years = validate(rows, req)
        rec = {"code": code, "dataset": name, "status": "error" if err else "ok",
               "error": err, "rows": len(rows), "ok": ok, "bad": bad, "years": years,
               "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"), "data": rows}
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False)
        out[name] = rec
    return out


def load_codes(args):
    if args.codes:
        return args.codes
    if args.universe:
        with open(args.universe, encoding="utf-8") as f:
            cs = [ln.strip().split(",")[0].strip() for ln in f if ln.strip()]
        return cs[: args.limit] if args.limit else cs
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", nargs="*")
    ap.add_argument("--universe")
    ap.add_argument("--datasets", default="equity,holdernum,top10,mainind")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--sleep", type=float, default=0.4)
    ap.add_argument("--ann-start", default="2021-01-01")
    ap.add_argument("--ann-end", default=time.strftime("%Y-%m-%d"))
    ap.add_argument("--concept", default="BK0707", help="概念板块代码(concept 数据集用)")
    ap.add_argument("--ndays", type=int, default=1, help="intraday 近 N 日分钟线(东财仅留近若干日)")
    ap.add_argument("--mainboard-only", action="store_true")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    if args.list:
        print("东财:", ", ".join(EASTMONEY), "\n特殊:", ", ".join(SPECIAL))
        return 0

    datasets = [d.strip() for d in args.datasets.split(",")
                if d.strip() in EASTMONEY or d.strip() in SPECIAL]
    codes = load_codes(args)
    if args.mainboard_only:
        codes = [c for c in codes if is_mainboard(c)]
    if not codes:
        print("无 code：用 --codes 或 --universe 指定", file=sys.stderr)
        return 2

    print(f"[落盘] {len(codes)} 只 x {datasets} -> {OUT}")
    tot = {n: {"rows": 0, "ok": 0, "bad": 0, "err": 0, "codes": 0} for n in datasets}
    for i, code in enumerate(codes, 1):
        res = dump_one(code, datasets, args)
        line = [f"{i:>3} {code}"]
        for n in datasets:
            r = res[n]
            tot[n]["rows"] += r["rows"]; tot[n]["ok"] += r["ok"]; tot[n]["bad"] += r["bad"]
            tot[n]["err"] += 1 if r["status"] == "error" else 0
            tot[n]["codes"] += 1 if r["rows"] else 0
            line.append(f"{n}:{r['rows']}" + ("!err" if r["status"] == "error" else ""))
        print("  " + "  ".join(line))

    print("\n=== 回报（行数/覆盖/校验）===")
    for n in datasets:
        t = tot[n]
        yrs = sorted({y for c in codes if os.path.exists(path_of(n, c))
                      for y in json.load(open(path_of(n, c), encoding="utf-8")).get("years", [])}, key=int)
        span = f"{yrs[0]}~{yrs[-1]}" if yrs else "—"
        print(f"  [{n}] 覆盖 {t['codes']}/{len(codes)} | 行数 {t['rows']} | "
              f"合格 {t['ok']} 脏 {t['bad']} | 接口错误 {t['err']} | 年份 {span}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
