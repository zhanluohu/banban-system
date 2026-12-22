#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""落盘总编排 —— 一条命令按依赖顺序跑完整 D-P2 backlog。

顺序：
  1) dump_universe   建主板 universe + orgId 映射（公告快路径依赖）
  2) data_dump       逐票落 F10 / 大宗 / 解禁 / 席位 / 公告 / 分时竞价
  3) dump_index      指数成分（按 TYPE）
  4) concept         概念成分快照（按 --concept）

全部可断点续跑：已成功的票/数据集自动跳过，error 自动重取。

用法：
  python3 tools/dump_all.py --limit 50 --sleep 0.4
  python3 tools/dump_all.py --full --sleep 0.5 --index-types 1,2 --concept BK0707
  python3 tools/dump_all.py --only equity,mainind --limit 20
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
OUT = os.path.join(ROOT, ".cache", "datasets")
UNIVERSE = os.path.join(OUT, "universe.txt")
PY = sys.executable


def run(mod, *a):
    print(f"\n$ python {mod} {' '.join(a)}", flush=True)
    return subprocess.call([PY, os.path.join(TOOLS, mod), *a])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=50)
    ap.add_argument("--full", action="store_true", help="跑整个 universe（不设 limit）")
    ap.add_argument("--sleep", type=float, default=0.4)
    ap.add_argument("--only", help="仅跑这些 per-code 数据集，逗号分隔")
    ap.add_argument("--datasets", default="equity,holdernum,top10,mainind,blocktrade,lift,seat,intraday")
    ap.add_argument("--ann-start", default="2021-01-01")
    ap.add_argument("--index-types", default="1", help="逗号分隔 TYPE 列表")
    ap.add_argument("--concept", default="BK0707")
    args = ap.parse_args()

    # 1) universe
    if run("dump_universe.py") != 0:
        print("universe 失败，终止", file=sys.stderr)
        return 1

    # 2) per-code 落盘（含公告，靠 orgId 映射免 topSearch）
    per_code = args.only or (args.datasets + ",announce")
    codes = [] if args.full else ["--limit", str(args.limit)]
    rc = run("data_dump.py", "--universe", UNIVERSE, "--datasets", per_code,
             "--sleep", str(args.sleep), "--ann-start", args.ann_start, *codes)

    # 3) 指数成分
    for t in args.index_types.split(","):
        if t.strip():
            run("dump_index.py", "--type", t.strip(), "--sleep", str(args.sleep))

    # 4) 概念快照
    run("data_dump.py", "--codes", "000001", "--datasets", "concept",
        "--concept", args.concept, "--sleep", str(args.sleep))

    print("\n=== 编排结束 ===", "rc=", rc)
    print("产物目录:", OUT)
    return rc


if __name__ == "__main__":
    sys.exit(main())
