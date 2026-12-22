#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最优选择器 —— 把所有可得策略叠成一个综合分，出 Top 榜（已过硬安全闸）。

参与叠加的策略信号：
  ① 通达信量价左侧筑底（screen_day：距250高/位置分位/缩量/反弹企稳/换手）—— 全市场可用
  ② 概念板块共振（concept：同行业/同产业链候选扎堆 = 题材发酵因子）—— base.dbf 全市场
  ③ 落盘 F10 增强（chip_fund 筑底资金=户数↓∩EPS>0；seat 龙虎榜净买入加分）—— 仅已落盘票
  ④ 事件排雷（event_veto 硬雷/大额解禁）—— 仅已落盘票（其余标"排雷未校验"）
安全闸（screen_day + 本层）：ST/退市名、现价<2元、市值<20亿、低流动性、仍贴60日低 → 全剔。

诚实边界：这是"最优候选"排序，不是买入指令；钧哥台账今日=冰点/退潮→仓位上限0%→
   执行须等阶段转复苏/发酵或满足各票触发条件。未落盘票无法过资金/排雷闸，已标注。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))

import screen_day  # noqa: E402
import tdx_reader as tdx  # noqa: E402
from strategies import concept, chip_fund, event_veto, engine  # noqa: E402

LANDED = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      ".cache", "datasets", "holdernum")


def landed_codes():
    if not os.path.isdir(LANDED):
        return set()
    return {f[:-5] for f in os.listdir(LANDED) if f.endswith(".json")}


def rank(date=None, top=8, pool_n=60):
    date = date or "2026-12-21"
    land = landed_codes()
    obs, total = screen_day.screen(date, top_n=pool_n, landed_codes=land)
    codes = [f["code"] for f in obs]

    # 板块共振（在安全候选池内统计扎堆）
    coh = concept.cohort(codes)
    hot = set()
    ind_size, chain_size = {}, {}
    for r in coh["resonance"]:
        for m in r["members"]:
            hot.add(m)
        if r["type"] == "industry":
            ind_size[r["key"]] = r["count"]
        else:
            chain_size[r["key"]] = r["count"]

    # 落盘票的资金/排雷叠加
    chip_map = {c["code"]: c for c in chip_fund.scan(list(land), date, min_periods=1)}
    seat_map = {}
    veto_map = {}
    for c in land:
        s = engine._seat_net(c, date)
        if s:
            seat_map[c] = s
        v = event_veto.check(c, date)
        veto_map[c] = v

    scored = []
    for f in obs:
        c = f["code"]
        v = veto_map.get(c)
        if v and v["veto"]:
            continue  # 落盘且命中硬雷 → 直接剔除
        score = f["score"]
        tags, notes = [], []
        if c in hot:
            score += 8
            tags.append("板块共振")
        # 换手甜蜜区（有量能但不过热）
        to = f.get("turnover")
        if to is not None:
            if 3 <= to <= 15:
                score += 5
                tags.append("换手适中")
            elif to > 20:
                score -= 5
                notes.append("换手过热")
        if c in chip_map:
            score += 12
            tags.append("筑底资金(户数↓·EPS>0)")
        if c in seat_map and seat_map[c]["net_wan"] > 0:
            score += 6
            tags.append("席位净买+仅加分")
        if c not in land:
            notes.append("F10/席位未落盘·资金排雷未校验")
        scored.append({**f, "final_score": round(score, 1), "tags": tags, "notes": notes,
                       "veto_checked": c in land})

    scored.sort(key=lambda x: x["final_score"], reverse=True)
    return {"date": date, "safe_pool_total": total, "landed": sorted(land),
            "top": scored[:top], "resonance": coh["resonance"][:6]}


if __name__ == "__main__":
    r = rank(sys.argv[1] if len(sys.argv) > 1 else None)
    print(f"=== 全策略综合最优榜（{r['date']}·已剔ST/退市/面值/微市值/低流动性）===")
    print(f"安全筑底候选池 {r['safe_pool_total']} 只，取前 8：\n")
    print(f"{'代码':<8}{'名称':<10}{'综合分':>7}{'现价':>9}{'市值亿':>8}{'距250高%':>9}{'反弹':>7}{'换手%':>7}  标签")
    for x in r["top"]:
        print(f"{x['code']:<8}{str(x.get('name') or '')[:9]:<10}{x['final_score']:>7}"
              f"{x['close']:>9}{str(x.get('mv_yi')):>8}{str(x['dist_high_250']):>9}"
              f"{str(x.get('rebound60')):>7}{str(x.get('turnover')):>7}  {'/'.join(x['tags'])}"
              + (f"  [{'; '.join(x['notes'])}]" if x['notes'] else ""))
    print("\n已落盘可全量校验资金的票:", r["landed"])
    if r["resonance"]:
        print("板块共振热点:", [(x['type'], x['key'], x['count']) for x in r["resonance"]])
    print("\n⚠️ 最优候选≠买入指令。今日钧哥台账口径=冰点/退潮→仓位上限0%→空仓；"
          "以上为阶段转复苏/发酵或满足触发后的优先级排序。")
    print("未落盘票的资金确认与解禁/公告排雷未做，实盘前须补全量落盘。")
    print("以上为纪律工具输出，不构成投资建议。")
