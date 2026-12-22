#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""概念 / 板块层（步骤 E）—— 用通达信 base.dbf(行业/地域) + code2gp.dat(产业链板块)。

对齐规划 D-P2-2：把「个股 → 行业 / 地域 / 产业链板块」和「候选同板块共振」量化出来，
服务钧哥「题材发酵」逻辑（同一板块多只同时入选 = 板块效应，是发酵期主策略的关键因子）。

诚实边界：base.dbf 给的是**当前**行业/地域分类（GXRQ 为更新日期），非历史逐日成分；
真正的「概念历史成分」需按日快照落盘，本层先补上当前归属与共振，未假装能回溯历史。
缺库/缺票一律 None / []，绝不臆造。
"""
import os
import sys
import collections

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import tdx_reader as tdx  # noqa: E402


def profile(code):
    """个股概念画像：行业码/地域码/产业链板块/流通股本。数据缺 → 字段为 None/[]。"""
    rec = tdx.base_info(code) or {}
    return {
        "code": code,
        "industry": rec.get("HY") or None,        # 通达信行业码
        "region": rec.get("DY") or None,           # 通达信地域码
        "chain_blocks": tdx.blocks_of(code),       # code2gp 产业链板块 [CAT/BLOCK]
        "float_shares_wan": tdx._fnum(rec, "LTAG"),
        "total_shares_wan": tdx._fnum(rec, "ZGB"),
        "has_base": bool(rec),
    }


def cohort(codes, min_resonance=2):
    """把候选按 行业 / 产业链板块 分组，标出「共振板块」（同组候选数 ≥ min_resonance）。

    返回 {industry:{code:[codes]}, chain:{blk:[codes]}, resonance:[{type,key,members,count}]}。
    resonance 即板块效应热点：发酵期同板块扎堆 → 印证题材；退潮/亢奋期同样扎堆 → 拥挤风险。
    """
    by_ind = collections.defaultdict(list)
    by_chain = collections.defaultdict(list)
    for c in codes:
        pr = profile(c)
        if pr["industry"]:
            by_ind[pr["industry"]].append(c)
        for blk in pr["chain_blocks"]:
            by_chain[blk].append(c)

    resonance = []
    for key, mem in by_ind.items():
        if len(mem) >= min_resonance:
            resonance.append({"type": "industry", "key": key, "count": len(mem), "members": mem})
    for key, mem in by_chain.items():
        if len(mem) >= min_resonance:
            resonance.append({"type": "chain", "key": key, "count": len(mem), "members": mem})
    resonance.sort(key=lambda x: x["count"], reverse=True)

    return {
        "industry": {k: v for k, v in by_ind.items()},
        "chain": {k: v for k, v in by_chain.items()},
        "resonance": resonance,
    }


def attach(codes, factor_map):
    """给每个候选挂 profile + 所属共振板块标签（供 engine 输出用）。"""
    coh = cohort(codes)
    hot = set()
    for r in coh["resonance"]:
        for m in r["members"]:
            hot.add(m)
    for c in codes:
        f = factor_map.get(c)
        if f is None:
            continue
        f["concept"] = profile(c)
        f["in_hot_block"] = c in hot
    return coh


if __name__ == "__main__":
    import json
    codes = sys.argv[1:] or ["600519", "000001", "600022"]
    print(json.dumps(cohort(codes), ensure_ascii=False, indent=2))
    for c in codes:
        print(c, profile(c))
