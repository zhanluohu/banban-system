#!/usr/bin/env python3
"""净值 / 最大回撤 / 夏普 — 从逐笔收益算组合权益曲线（纯函数，不联网、不读文件）。

为什么单独成模块：回测报告原先把「胜率 / 均值 / 盈亏比」算齐了，但清单要求的
「最大回撤」只在 docs 里手算过（基准对照-20261217、口径与仓位裁决建议-20261220），
报告本身没有。这里把口径固化成唯一实现，`tools/backtest_synth.py` 直接调用。

口径（与 docs/口径与仓位裁决建议-20261220.md §定义 一致）：
  - 日收益 = 当日全部成交的**等权平均**（每笔 1 份；已扣成本，由调用方保证）
  - 权益曲线 = 按交易日复利累乘 (1 + r)，初始 1.0
  - 最大回撤 = 权益曲线峰谷最大跌幅（峰值只取当日之前的历史最高，不看未来）
  - 最坏单日 = 日收益最小值
  - 连亏 = 日收益 < 0 的连续交易日最长长度
  - 夏普 = mean(日收益)/std(日收益, 样本标准差) * sqrt(250)，无风险利率按 0
  - 卡玛 = 年化收益 / |最大回撤|（回撤为 0 时返回 None，不返回 inf）
  - 样本不足（交易日 < 2 或 std == 0）一律返回 None，不当 0 用

⚠️ 边界：这是「每天满仓等权、当日买入次日了结」的**理论曲线**，不叠加仓位 /
情绪闸门 / 单票上限，也不模拟停牌、跌停卖不出。它只用于同一口径下的横向比较，
不能当作实盘资金曲线。

用法（自检）:
  python3 tools/equity_stats.py --json backtest_out/hb_20251208_20261218.json
"""
import argparse
import json
import math
import os
import sys

TRADING_DAYS = 250


def _f(x):
    """安全转 float；非数值 / bool → None。"""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        v = float(x)
        return v if math.isfinite(v) else None
    return None


def daily_returns(pairs):
    """[(date, ret_pct), ...] → [(date, mean_pct, n), ...]，按日期升序。

    同一天多笔等权平均（每笔 1 份）。ret 为 None 的样本直接跳过（不按 0 计）。
    """
    bucket = {}
    for date, ret in pairs or []:
        d = str(date or '')
        v = _f(ret)
        if not d or v is None:
            continue
        bucket.setdefault(d, []).append(v)
    out = []
    for d in sorted(bucket):
        vals = bucket[d]
        out.append((d, round(sum(vals) / len(vals), 4), len(vals)))
    return out


def equity_series(daily):
    """[(date, mean_pct, n)] → [(date, equity)]，按日复利。"""
    eq, cur = [], 1.0
    for date, pct, _n in daily:
        cur *= (1.0 + pct / 100.0)
        eq.append((date, round(cur, 6)))
    return eq


def max_drawdown(series):
    """[(date, equity)] → dict(mdd_pct, peak_date, trough_date, days, recovered)。

    mdd_pct 为负数（例如 -71.5 表示从峰值跌 71.5%）。空序列返回全 None。
    """
    if not series:
        return {'mdd_pct': None, 'peak_date': None, 'trough_date': None,
                'days': 0, 'recovered': None}
    peak_val, peak_date = series[0][1], series[0][0]
    best = {'mdd_pct': 0.0, 'peak_date': peak_date, 'trough_date': series[0][0],
            'days': 0}
    span = 0
    for date, val in series:
        if val > peak_val:
            peak_val, peak_date, span = val, date, 0
            continue
        span += 1
        dd = (val / peak_val - 1.0) * 100.0 if peak_val else 0.0
        if dd < best['mdd_pct']:
            best = {'mdd_pct': round(dd, 2), 'peak_date': peak_date,
                    'trough_date': date, 'days': span}
    # 是否已收复前高（最后一个点是否回到峰值）
    last = series[-1][1]
    best['recovered'] = bool(last >= peak_val - 1e-12)
    return best


def sharpe(daily_pcts, periods=TRADING_DAYS):
    """日收益（%）序列 → 年化夏普。样本 <2 或 std==0 → None。"""
    vals = [v for v in (_f(x) for x in daily_pcts or []) if v is not None]
    n = len(vals)
    if n < 2:
        return None
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / (n - 1)
    std = math.sqrt(var)
    if std <= 0:
        return None
    return round(mean / std * math.sqrt(periods), 2)


def loss_streak(daily_pcts):
    """日收益 <0 的最长连续交易日数；全部为正返回 0。"""
    best = cur = 0
    for v in daily_pcts or []:
        v = _f(v)
        if v is None:
            continue
        if v < 0:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def equity_stats(pairs, periods=TRADING_DAYS):
    """逐笔 [(date, ret_pct)] → 组合曲线统计（一次算全）。

    返回 dict：
      daily_n / daily_days / equity_end / total_return_pct
      mdd_pct / mdd_peak_date / mdd_trough_date / mdd_days / mdd_recovered
      worst_day_pct / best_day_pct / loss_streak / sharpe / calmar / annual_return_pct
    样本为空时数值字段为 None（不当 0）。
    """
    daily = daily_returns(pairs)
    rets = [p for _d, p, _n in daily]
    series = equity_series(daily)
    mdd = max_drawdown(series)
    out = {
        'daily_n': sum(n for _d, _p, n in daily),
        'daily_days': len(daily),
        'equity_end': series[-1][1] if series else None,
        'total_return_pct': (round((series[-1][1] - 1) * 100, 2) if series else None),
        'mdd_pct': mdd['mdd_pct'],
        'mdd_peak_date': mdd['peak_date'],
        'mdd_trough_date': mdd['trough_date'],
        'mdd_days': mdd['days'],
        'mdd_recovered': mdd['recovered'],
        'worst_day_pct': round(min(rets), 2) if rets else None,
        'best_day_pct': round(max(rets), 2) if rets else None,
        'loss_streak': loss_streak(rets),
        'sharpe': sharpe(rets, periods),
        'calmar': None,
        'annual_return_pct': None,
    }
    # 年化收益：按交易日数折算复利（不足 250 天照样折年，仅作横向比较）
    if series and len(series) >= 2:
        days = len(series)
        growth = series[-1][1]
        if growth > 0 and days > 0:
            ann = growth ** (periods / days) - 1
            out['annual_return_pct'] = round(ann * 100, 2)
            if mdd['mdd_pct']:
                out['calmar'] = round(ann * 100 / abs(mdd['mdd_pct']), 2)
    return out


def pairs_from_report(payload, exit_key='legal'):
    """从 backtest_history 报告 JSON 取逐笔 [(date, ret_pct)]（不去重，调用方可先自行去重）。"""
    pairs = []
    for short, trades in (payload.get('trades') or {}).items():
        for tr in trades or []:
            leg = (tr.get('exits') or {}).get(exit_key) or {}
            if leg.get('status') != 'ok':
                continue
            ret = _f(leg.get('ret'))
            if ret is None:
                continue
            pairs.append((tr.get('date'), ret))
    return pairs


def main(argv=None):
    ap = argparse.ArgumentParser(description='组合权益曲线 / 最大回撤 / 夏普')
    ap.add_argument('--json', required=True, help='backtest_history 报告 JSON')
    ap.add_argument('--exit-key', default='legal')
    a = ap.parse_args(argv)
    with open(a.json, encoding='utf-8') as f:
        payload = json.load(f)
    st = equity_stats(pairs_from_report(payload, a.exit_key))
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
