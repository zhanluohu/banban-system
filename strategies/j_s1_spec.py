#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""J_S1「龙虎榜左侧」v2 统一口径（唯一事实源）—— 2026-12-28 改造。

背景：2026-12-28 联合复核发现「文案 / registry / engine / 8620 样本」四套口径不一致，
且 8620 笔证据被仓库自己判为「不可引用、已证伪」。本次改造把口径收敛到本文件，
engine 在线判定、回测脚本、registry / 文档 / 观察台都引用这里（或按此逐字描述）。

状态：**观察 · 未验证**（ev_verified=False）。本口径尚未通过验收，任何 gate 未过都不得买入。

v2 口径（与 `tools/s1_backtest.py` 干净回测一致）：
  股票池     仅主板（sh 600/601/603/605，sz 000/001/002/003）；ST/退市风险另由 veto 否决。
  信号日 T   收盘后（PIT）：
    S1  T 日龙虎榜净买入 > 0（当日，不是 5 日/7 日累计）。
    S2  左侧三选一（OR）：收盘价 < 15 元；或 距 250 日最高价回撤 > 60%；
        或 量比(20) = T 日成交量 / 前 20 日均量 < 0.8。
    S3  近 5 个交易日无涨停（T 及前 4 个交易日，收盘涨幅 >= 9.9% 视为涨停）。
    S4  非停牌：T 日有成交（vol > 0），且行情数据日期 == 运行日（数据新鲜度闸门）。
  入场（执行/回测层）  D+1 开盘买；D+1 停牌不买；高开 > 1% 放弃；开盘即涨停买不进。
  出场（执行/回测层）  持 5 个交易日：D+5 收盘卖；自 D+2 起，收盘价 <= 入场价*(1-10%)
        当日收盘止损（T+1 合规；D+1 当天不卖）。
  成本（回测层）      双边 0.3%（基准）/ 0.75%（压力）。
  去重（回测层）      同股 10 个交易日内只取第一笔信号。
  验收（回测层）      n>=100；净均值>0；H1/H2 双正；日级 t>=2；0.75% 成本下净均值仍>0；
        全部满足才可把 ev_verified 改为 True。

注意：上面的「入场 / 出场 / 成本 / 去重」由执行层与回测层校验；engine 只做 T 日收盘后的
候选判定与观察输出，不模拟成交。因此 engine 的 sell_plan 只是「按 v2 口径的观察计划」，
不是已验证的卖出策略。
"""

VERSION = "J_S1-v2-20261228"

# ---- 股票池 ----
MAINBOARD_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003")

# ---- 信号日 T ----
LHB_NET_MIN = 0.0          # T 日龙虎榜净买 > 0
BELOW_PRICE = 15.0         # 左侧：价 < 15 元
DIST_HIGH_250_PCT = 60.0   # 左侧：距 250 日高 > 60%
VOL_RATIO_20_MAX = 0.8     # 左侧：量比(20) < 0.8
NO_LIMIT_UP_DAYS = 5       # 近 5 个交易日无涨停
LIMIT_UP_PCT = 9.9         # 主板涨停阈值（收盘涨幅 >= 9.9%）

# ---- 入场 / 出场 / 成本 / 去重（执行层 & 回测层）----
ENTRY_GAP_ABORT_PCT = 1.0  # D+1 高开 > 1% 放弃
HOLD_DAYS = 5              # D+1 入场，D+5 收盘卖出
STOP_LOSS_PCT = -10.0      # 自 D+2 起，-10% 止损（T+1 合规）
STOP_START_DAY = 2         # 相对入场日：第 2 个交易日才开始检查止损
COST_ROUNDTRIP = 0.003     # 双边 0.3%
COST_STRESS = 0.0075       # 双边 0.75%
DEDUP_TRADING_DAYS = 10    # 同股 10 个交易日内只取第一笔

# ---- 验收门槛（全部满足才可 ev_verified=True）----
ACCEPTANCE = {
    "min_n": 100,
    "mean_net_gt": 0.0,
    "h1_h2_both_positive": True,
    "daily_t_ge": 2.0,
    "stress_cost_mean_net_gt": 0.0,
}


def is_mainboard(code):
    """是否主板代码（6 位字符串）。"""
    c = str(code or "").strip()[-6:]
    return c.startswith(MAINBOARD_PREFIXES)


def left_side_ok(below_15, dist_high_250_pct, vol_ratio_20):
    """左侧三选一 OR：价<15 或 距250日高>60% 或 量比<0.8。缺值不通过。"""
    if below_15 is True:
        return True
    if dist_high_250_pct is not None and dist_high_250_pct > DIST_HIGH_250_PCT:
        return True
    if vol_ratio_20 is not None and vol_ratio_20 < VOL_RATIO_20_MAX:
        return True
    return False


def rule_text():
    """一句话口径（供 registry / 文档 / 页面引用）。"""
    return ("v2 统一口径：主板；T 日龙虎榜净买>0 ∩ 左侧(价<15 或 距250日高>60% 或 缩量<0.8 三选一) "
            "∩ 近5个交易日无涨停 ∩ 非停牌；D+1 开盘买、高开>1%放弃、停牌不买（执行/回测层）；"
            "持5个交易日（D+5 收盘）；自 D+2 起 -10% 止损（T+1 合规）")


def acceptance_text():
    return "n>=100、净均值>0、H1/H2 双正、日级 t>=2、0.75% 成本下净均值>0"


__all__ = ["VERSION", "MAINBOARD_PREFIXES", "LHB_NET_MIN", "BELOW_PRICE",
           "DIST_HIGH_250_PCT", "VOL_RATIO_20_MAX", "NO_LIMIT_UP_DAYS",
           "LIMIT_UP_PCT", "ENTRY_GAP_ABORT_PCT", "HOLD_DAYS", "STOP_LOSS_PCT",
           "STOP_START_DAY", "COST_ROUNDTRIP", "COST_STRESS", "DEDUP_TRADING_DAYS",
           "ACCEPTANCE", "is_mainboard", "left_side_ok", "rule_text", "acceptance_text"]
