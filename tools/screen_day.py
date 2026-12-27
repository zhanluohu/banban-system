#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全市场主板 · 通达信日线量价筛选器（补 run_all 空池的观察池）。

用途：当 banban 主链当日候选为 0（如冰点/退潮）时，从通达信 .day 全市场扫一遍，
按钧哥 S1「左侧筑底」口径给出一份**观察池**——注意是「等阶段重启优先盯」的名单，
不是买入指令。阶段仓位上限由 phase_strategy 决定，0% 时本表仅供盘前准备。

S1 左侧口径（台账 2026-12-02，可量化支）：距250日高≥40% 或 位置分位≤35% + 近5日无涨停 +
20日涨幅≤15%（挡追高）。有落盘 F10 的票再叠加「股东户数↓ + EPS>0」筑底资金标签。

纪律：缺数据不当 0；输出末尾免责声明；本工具只读不下单。
"""
import os
import sys
import datetime as _dt

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tdx_reader as tdx  # noqa: E402
from strategies import chip_fund  # noqa: E402

MAIN_PREFIX = ("600", "601", "603", "605", "000", "001", "002", "003")

# —— 退市/流动性安全闸（修复：不再把面值退市/ST垃圾当"筑底"）——
MIN_PRICE = 2.0        # 面值退市红线1元，取2元安全垫
MIN_MV_YI = 20.0       # 总市值下限(亿)
MIN_AMT_WAN = 3000.0   # 近20日日均成交额下限(万元)
MIN_REBOUND = 1.03     # 需已从60日最低反弹≥3%（筑底≠还在自由落体）
SECTOR_60D_FLOOR = -0.15   # 板块趋势闸：所处行业近60日跌幅超此值 → 判下跌中继，剔除

_SEC_CACHE = {}


def sector_60d_perf(root=None):
    """按 base.dbf 行业码(HY)聚合全市场主板 60 日涨跌幅中位数。缓存一次。
    返回 {HY: 中位数}；数据不足 → {}。"""
    root = root or tdx.ROOT
    key = ("sec60", root)
    if key in _SEC_CACHE:
        return _SEC_CACHE[key]
    import collections
    import statistics
    buckets = collections.defaultdict(list)
    for code in tdx.load_base(root):
        if not is_mainboard(code):
            continue
        hy = tdx.industry_of(code, root)
        if not hy:
            continue
        bars = tdx.read_day(code, root, max_records=61)
        if not bars or len(bars) < 40:
            continue
        c0, c1 = bars[0]["close"], bars[-1]["close"]
        if c0:
            buckets[hy].append(c1 / c0 - 1)
    out = {k: round(statistics.median(v), 4) for k, v in buckets.items() if len(v) >= 5}
    _SEC_CACHE[key] = out
    return out


def is_sector_downtrend(f, sec60):
    hy = f.get("industry")
    if not hy or not sec60:
        return False      # 无行业数据不武断剔除，但也不加分
    return sec60.get(hy, 0) < SECTOR_60D_FLOOR


def is_mainboard(code):
    c = tdx.bare_code(code)
    return c[:3] in MAIN_PREFIX


def iter_mainboard_codes(root=None):
    """从 base.dbf 取全市场，过滤主板 + 本地有 .day 的票。"""
    root = root or tdx.ROOT
    base = tdx.load_base(root)
    out = []
    for code in base:
        if not is_mainboard(code):
            continue
        if tdx.day_path(code, root) and os.path.exists(tdx.day_path(code, root)):
            out.append(code)
    return sorted(out)


def quick_factors(code, target=None, root=None):
    bars = tdx.bars_until(code, target, root) if target else tdx.read_day(code, root, max_records=260)
    if not bars or len(bars) < 120:
        return None
    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    vols = [b["vol"] for b in bars]
    close = closes[-1]
    w = bars[-250:]
    h250 = max(b["high"] for b in w)
    dist = (h250 - close) / h250 * 100 if h250 else None
    below = sum(1 for b in w if b["close"] <= close)
    pos = below / len(w) * 100
    v20 = sum(vols[-21:-1]) / 20 if len(vols) > 21 else None
    vr = vols[-1] / v20 if v20 else None
    lim5 = sum(1 for i in range(max(1, len(closes) - 5), len(closes))
               if closes[i - 1] and closes[i] / closes[i - 1] - 1 >= 0.099)
    ret20 = (close / closes[-21] - 1) * 100 if len(closes) >= 21 else None
    rec = w[-1]
    # 安全闸所需派生字段
    amt20_wan = round(sum(b["amount"] for b in bars[-20:]) / min(20, len(bars)) / 1e4, 1)
    low60 = min(b["low"] for b in bars[-60:])
    rebound60 = round(close / low60, 3) if low60 else None
    zg = tdx._fnum(tdx.base_info(code), "ZGB")
    mv_yi = round(zg * close / 1e4, 1) if zg else None
    return {"code": code, "date": rec["date"], "close": round(close, 2),
            "name": tdx.name_of(code), "mv_yi": mv_yi,
            "amt20_wan": amt20_wan, "rebound60": rebound60,
            "dist_high_250": round(dist, 1) if dist is not None else None,
            "pos_pct": round(pos, 1), "vol_ratio_20": round(vr, 2) if vr else None,
            "limit_up_5d": lim5, "ret_20d": round(ret20, 1) if ret20 is not None else None,
            "industry": tdx.industry_of(code, root), "region": tdx.region_of(code, root),
            "turnover": _turnover(code, vols[-1], root)}


def _turnover(code, vol, root=None):
    fw = tdx.float_shares_wan(code, root)
    return round(vol / (fw * 1e4) * 100, 2) if fw else None


def _safety_ok(f):
    """退市/面值/流动性硬过滤——先斩垃圾票，再谈筑底。"""
    if f.get("name") and tdx.is_st_or_delist(f["code"]):
        return False
    if f["close"] is not None and f["close"] < MIN_PRICE:
        return False
    if f.get("mv_yi") is not None and f["mv_yi"] < MIN_MV_YI:
        return False
    if f.get("amt20_wan") is not None and f["amt20_wan"] < MIN_AMT_WAN:
        return False
    if f.get("rebound60") is not None and f["rebound60"] < MIN_REBOUND:
        return False   # 仍贴着60日最低=下跌中继，不是筑底
    return True


def screen(target=None, top_n=25, landed_codes=None, sector_gate=True):
    target = target or _dt.date.today().isoformat()
    landed = set(landed_codes or [])
    sec60 = sector_60d_perf() if sector_gate else {}
    pool = []
    dropped_sector = 0
    for code in iter_mainboard_codes():
        f = quick_factors(code, target)
        if not f:
            continue
        if not _safety_ok(f):               # 退市/面值/流动性/仍崩 硬过滤
            continue
        if sector_gate and is_sector_downtrend(f, sec60):   # 板块下跌中继闸
            dropped_sector += 1
            continue
        # 左侧筑底条件（可量化支）
        left = (f["dist_high_250"] is not None and f["dist_high_250"] >= 40) or f["pos_pct"] <= 35
        if not (left and f["limit_up_5d"] == 0 and (f["ret_20d"] is None or f["ret_20d"] <= 15)):
            continue
        # 打分：深度回撤 + 已反弹企稳 + 缩量 + 盈利(筑底资金) —— 奖励"企稳"而非"跌最惨"
        score = (f["dist_high_250"] or 0) * 0.5 \
            + (f["rebound60"] or 1) * 15 \
            + (f["vol_ratio_20"] is not None and f["vol_ratio_20"] < 1) * 8 \
            + (f["pos_pct"] <= 20) * 6 \
            + (code in landed) * 10
        f["score"] = round(score, 1)
        f["chip_fund"] = code in landed
        pool.append(f)
    pool.sort(key=lambda x: x["score"], reverse=True)
    return pool[:top_n], len(pool)


if __name__ == "__main__":
    tgt = sys.argv[1] if len(sys.argv) > 1 else None
    landed = sys.argv[2:] if len(sys.argv) > 2 else []
    top, total = screen(tgt, landed_codes=landed)
    print(f"主板左侧筑底观察池（{tgt}）: 过安全闸后命中 {total} 只，列前 {len(top)}\n")
    print(f"{'代码':<8}{'名称':<10}{'收盘':>7}{'市值亿':>8}{'距250高%':>9}{'反弹60':>8}{'缩量比':>8}{'20涨幅%':>9}{'换手%':>8}  行业")
    for f in top:
        print(f"{f['code']:<8}{str(f.get('name') or '')[:9]:<10}{f['close']:>7}{str(f.get('mv_yi')):>8}"
              f"{str(f['dist_high_250']):>9}{str(f.get('rebound60')):>8}{str(f['vol_ratio_20']):>8}"
              f"{str(f['ret_20d']):>9}{str(f['turnover']):>8}  {str(f['industry']):>4}")
    print("\n⚠️ 本表为量价观察池，非买入指令；冰点/退潮阶段仓位上限 0%，只观察不下单。")
    print("以上为纪律工具输出，不构成投资建议。")
