#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指数成分落盘 —— 东财 RPT_INDEX_TS_COMPONENT（按指数 TYPE 分页）。

注意：该报表是「按指数」而非「按股票」，故独立成工具，不进 data_dump 的 per-code 循环。
TYPE 为指数类别编码（东财内部），常用值需业务确认；本工具按 --type 拉全成分并落盘，
成分行含 SECURITY_CODE / WEIGHT / INDUSTRY / PE / ROE 等，供指数增强与成分回看用。

中证官方 exportExcel 端点本机 404/500（见任务单 §6），故走东财镜像源。

用法：
  python3 tools/dump_index.py --type 2            # 落某指数成分快照
  python3 tools/dump_index.py --type 2 --sleep 0.5
输出：.cache/datasets/index_constituent/type_<TYPE>.json
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from data_dump import EM_BASE, UA, validate  # noqa: E402

OUT = os.path.join(ROOT, ".cache", "datasets", "index_constituent")
REQ = ["SECURITY_CODE", "SECUCODE"]


def http_json(url, retries=2):
    for a in range(retries + 1):
        try:
            r = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(r, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            if a < retries:
                time.sleep(1.5 * (a + 1))
            else:
                raise e


def fetch_type(idx_type, sleep, page_size=500):
    rows, page, pages = [], 1, 1
    filt = f'(TYPE="{idx_type}")'
    while page <= pages:
        q = urllib.parse.urlencode({"source": "WEB", "client": "WEB", "columns": "ALL",
                                    "reportName": "RPT_INDEX_TS_COMPONENT", "filter": filt,
                                    "pageSize": page_size, "pageNumber": page})
        data = http_json(f"{EM_BASE}?{q}")
        res = (data or {}).get("result")
        if not res:
            break
        rows.extend(res.get("data") or [])
        pages = int(res.get("pages") or 1)
        page += 1
        time.sleep(sleep)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", required=True, help="东财指数成分 TYPE 编码")
    ap.add_argument("--sleep", type=float, default=0.4)
    args = ap.parse_args()

    rows = fetch_type(args.type, args.sleep)
    ok, bad, years = validate(rows, REQ)
    rec = {"index_type": args.type, "status": "ok" if rows else "empty",
           "rows": len(rows), "ok": ok, "bad": bad,
           "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"), "data": rows}
    os.makedirs(OUT, exist_ok=True)
    dest = os.path.join(OUT, f"type_{args.type}.json")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    print(f"[指数成分] TYPE={args.type} 行数 {len(rows)} 合格 {ok} 脏 {bad} -> {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
