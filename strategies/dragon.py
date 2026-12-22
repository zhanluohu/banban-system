#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙头战法 / 乌江望月（证据级，非买入级）—— 从通达信日线复现「板块最强辨识度」。

乌江望月公开心法（外部资料整理，2026-12）：
  - 只做板块最强、辨识度最高的那只（"审美"）；半路 / 突破 / 买新高；龙空龙（学会空仓）。
  - "你的刀不够快"→ 不及预期隔日竞价就割；"外人追逐席位、跟风持仓本就不可取"（其原话）。
台账裁定（2026-12-02 游资蒸馏）：T+1 跟单全负，亢奋期相对正 +1.45% 但需盘中排队优势 →
  **本模块只产「连板结构 + 板块龙头」证据，不产买入指令**（乌江望月自己都买过"7个隔日5个跌停"）。

可量化支（全部来自本地 .day + base.dbf 行业，零联网）：
  连板数（尾部连续涨停）、板块内龙头排名（同 HY 里连板最高 + 辨识度）、辨识度分位。
纪律：缺数据不当 0；主板口径；免责声明。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
import tdx_reader as tdx  # noqa: E402
from tools import screen_day  # noqa: E402   # 复用主板枚举 + quick_factors

MAIN_LIMIT = 0.099   # 主板涨停 ≈10%（留浮点容差）


def tail_lianban(bars, limit=MAIN_LIMIT):
    """尾部连续涨停天数（含当日）。不足或末根非涨停 → 0。"""
    if not bars or len(bars) < 2:
        return 0
    cnt = 0
    for i in range(len(bars) - 1, 0, -1):
        prev = bars[i - 1]["close"]
        if prev and bars[i]["close"] / prev - 1 >= limit:
            cnt += 1
        else:
            break
    return cnt


def _stats_from_day(code, target=None, root=None):
    bars = tdx.bars_until(code, target, root) if target else tdx.read_day(code, root, max_records=40)
    lb = tail_lianban(bars)
    if lb == 0 or not bars:
        return None
    closes = [b["close"] for b in bars]
    # 辨识度分：连板数主导 + 当日成交额（万元）+ 是否一字/封板强度（高低差小=强）
    last = bars[-1]
    amp = (last["high"] - last["low"]) / last["close"] * 100 if last["close"] else None
    return {"code": code, "date": last["date"], "close": round(last["close"], 2),
            "lianban": lb, "amount_wan": round(last["amount"] / 1e4, 1),
            "amplitude_pct": round(amp, 1) if amp is not None else None,
            "industry": tdx.industry_of(code, root), "region": tdx.region_of(code, root)}


def build(date=None, min_lianban=2, top_n=15, root=None):
    """扫全市场主板，产出连板梯队 + 每板块龙头（证据榜）。"""
    codes = screen_day.iter_mainboard_codes(root)
    rows = []
    for c in codes:
        try:
            st = _stats_from_day(c, date, root)
            if st and st["lianban"] >= min_lianban:
                if tdx.is_st_or_delist(c):            # 退市/ST 硬过滤
                    continue
                if st["close"] is not None and st["close"] < 2.0:   # 面值退市红线
                    continue
                st["name"] = tdx.name_of(c)
                rows.append(st)
        except Exception:
            continue

    # 板块内排名：同 HY 里连板数最高 → 该板块龙头（辨识度=连板优先，成交额次之）
    by_ind = {}
    for r in rows:
        by_ind.setdefault(r["industry"], []).append(r)
    for ind, lst in by_ind.items():
        lst.sort(key=lambda x: (-x["lianban"], -x["amount_wan"]))
        for rank, r in enumerate(lst):
            r["industry_rank"] = rank + 1
            r["is_sector_leader"] = (rank == 1)

    rows.sort(key=lambda x: (-x["lianban"], -x["amount_wan"]))
    return {"asof": date or "latest", "tiers": rows[:top_n],
            "max_lianban": rows[0]["lianban"] if rows else 0,
            "sector_leaders": [r for r in rows if r.get("is_sector_leader")][:top_n],
            "note": "证据级：连板结构 + 板块龙头。台账与乌江望月本人均判跟单不可取，非买入指令。",
            "disclaimer": "以上为纪律工具输出，不构成投资建议。"}


if __name__ == "__main__":
    import json
    date = sys.argv[1] if len(sys.argv) > 1 else None
    r = build(date)
    print(f"连板梯队（最高 {r['max_lianban']} 板）—— {r['asof']}")
    print(f"{'代码':<8}{'连板':>5}{'收盘':>9}{'成交额万':>12}{'振幅%':>8}{'行业':>5}{'板块龙头':>9}")
    for x in r["tiers"]:
        print(f"{x['code']:<8}{x['lianban']:>5}{x['close']:>9}{x['amount_wan']:>12}"
              f"{str(x['amplitude_pct']):>8}{str(x['industry']):>5}{'★' if x['is_sector_leader'] else '':>8}")
    print("\n", r["note"])
    print(r["disclaimer"])
