#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建 A 股主板 universe + orgId 映射 —— 供 data_dump.py --universe 全量落盘用。

数据源：巨潮官方全市场清单 szse_stock.json（本机实测 urllib 稳定，6275 只，含 orgId）。
比 push2 clist 可靠（push2 对 urllib 常 reset），且自带 orgId -> 公告落盘免逐票 topSearch。

口径：category=="A股" 且主板（60xxxx / 000-003xxxx），与 data_dump.is_mainboard 一致，
剔除创业(300)/科创(688)/北交(8/4/920)/B 股，符合 banban-system 边界（HANDOFF §1）。

用法：
  python3 tools/dump_universe.py                 # 写 universe.txt + orgid_map.json
  python3 tools/dump_universe.py --all-board     # 不筛主板（含创业/科创）
"""
import json
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from data_dump import is_mainboard  # noqa: E402

OUT_DIR = os.path.join(ROOT, ".cache", "datasets")
OUT = os.path.join(OUT_DIR, "universe.txt")
ORGID_MAP = os.path.join(OUT_DIR, "orgid_map.json")
CNINFO_LIST = "http://www.cninfo.com.cn/new/data/szse_stock.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "http://www.cninfo.com.cn/new/"}


def fetch_list():
    r = urllib.request.Request(CNINFO_LIST, headers=UA)
    with urllib.request.urlopen(r, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8")).get("stockList", [])


def main():
    all_board = "--all-board" in sys.argv
    lst = fetch_list()
    a = [x for x in lst if x.get("category") == "A股"]
    keep = a if all_board else [x for x in a if is_mainboard(x["code"])]
    keep.sort(key=lambda x: x["code"])
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("\n".join(x["code"] for x in keep) + "\n")
    with open(ORGID_MAP, "w", encoding="utf-8") as f:
        json.dump({x["code"]: x["orgId"] for x in keep}, f, ensure_ascii=False)
    print(f"universe: {len(keep)} 只主板A -> {OUT}（orgId 映射 -> {ORGID_MAP}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
