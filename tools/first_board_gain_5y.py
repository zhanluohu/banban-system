#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首板 + 20 日涨幅分档复核（本地通达信五年日线，只读离线，纯标准库）。

背景
----
docs/题材持续性验证-20261217.md §8（约 191-206 行）用同花顺涨停池 + 新浪日 K 得到
一个 68 个信号交易日（2026-09-03 ~ 2026-12-16；文档常被口头称作“250 日样本”，
实际样本区间只有约 3.5 个月）的发现：只看首板时，20 日涨幅 <0% 的格子
D+5 均值 +0.72%（n=858），是唯一正期望格；其余档 0~15% -2.33%、15~30% -4.18%、
30~50% -5.72%、>50% -4.45%。本脚本用本地通达信五年日线复核这个结论。

文档口径精确还原（逐项来自 docs/题材持续性验证-20261217.md §1 / §8）
------------------------------------------------------------------
* 样本池（文档）：同花顺涨停池 filter=HS,GEM2STAR，只取主板 60/00，剔除 ST。
* 信号日 D：当日收盘封涨停的个股（池内成员）。
* 首板：连板数 = 1。参考 docs/低位首板放量验证-20261218.md 的交叉校验定义：
  high_days == "首板"（连板数=1）且前一交易日不在涨停池内。
  -> 本脚本：D 日收盘封涨停，且 D-1 日收盘非涨停（同用主板 10% 涨停价判定）。
* 20 日涨幅：D 日收盘 / D-20 交易日收盘 - 1（≈“近 1 个月涨幅”）。
  -> 与 run_all.price_return 的 closes[today]/closes[today-20]-1 同口径；
     停牌日无 bar，按个股自身 K 线向前数第 20 根收盘。
* 买入价：D+1 开盘（文档明确“不按涨停价成交”）。
* 出场价：D+1 / D+3 / D+5 收盘（文档主表）；文档胜率定义为 D+1 收益 > 0。
* 跌 7%：D+1~D+5 期间最低价相对买入价 <= -7%（盘中口径）。
* 文档未设置：成交额、收盘价、上市天数硬门槛；未剔除 D 日一字板；
  未做 D+1 涨停开盘 no_fill（§13.3 明确“买入价假设 D+1 开盘可成交，
  绿盘与一字跌停开盘的极端情形未单独剔除”）；文档未提及成本，
  §8 的 D+1/D+3/D+5 均值按未扣费毛收益理解。

本脚本统一口径（任务单要求 + 仓库 AB 文档通用口径）
--------------------------------------------------
* 数据：D:\\new_tdx\\vipdoc 下 sh/lday、sz/lday 的主板股票（sh 600/601/603/605，
  sz 000/001/002/003），32 字节 .day 记录，**不复权**；交易日历取 sh000001.day。
* 收益：D+1 开盘入场；主口径 D+5 收盘出场（扣双边 0.3% 成本），同时输出
  D+2 收盘（合法 T+1）与 D+1/D+3/D+5 毛收益（便于和文档表逐列对照）。
* 可成交性：D+1 开盘 >= 涨停价（D 收盘 ×1.1 四舍五入到分，容差 0.005 元，
  与 backtest_ab_low 一致）或停牌 -> no_fill，不产生成交、不进分母。
* 除权：D-20 ~ D+5 窗口内出现单日收盘跌幅 <= -11% 的样本整笔剔除
  （与 backtest_ab_low._ex_div_in 同思路，且覆盖 20 日涨幅基准与持有窗口）。
* ST：纯离线无法获得历史 ST 状态，**ST 未剔除**并在输出中标注。
  注：主板 ST 涨停幅度为 5%，无法通过 10% 涨停价判定，因此不会成为本脚本的
  信号日；但历史更名/特殊涨跌幅等边界情形无法像名称过滤那样严格。
* 分档边界与文档文字一致（右闭）：<0% / [0,15%] / (15,30%] / (30,50%] / >50%。
  这样 “<=15%” 正好等于文档的 858 + 1155 = 2013 笔（文档 §8）。
* 文档未设成交额/股价/上市天数门槛，所以 --min-amount / --min-price /
  --min-list-days 默认 0（关闭），严格贴近题材文档；如需对齐
  docs/AB低位口径-20261219.md 的通用门槛，可显式传 1.0 / 3.0 / 120。
  （本地通达信历史起点为 2021-08-02，--min-list-days 只能按本地可见 bar 计数。）

用法
----
  py -3 tools/first_board_gain_5y.py --days 1200 --end 20261218
  py -3 tools/first_board_gain_5y.py --days 250  --end 20261218
  py -3 tools/first_board_gain_5y.py --min-amount 1 --min-price 3 --min-list-days 120
"""
import argparse
import os
import struct
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
TDX_DEFAULT = r'D:\new_tdx\vipdoc'
REC = struct.Struct('<IIIIIfII')  # date, open, high, low, close(分), amount(元), vol(股), res
MARKET_PREFIXES = {
    'sh': ('600', '601', '603', '605'),
    'sz': ('000', '001', '002', '003'),
}
COST_PCT = 0.3                    # 逐笔扣双边 0.3%
EX_DIV_DROP_CENTS = (100, 89)     # close_t * 100 <= close_{t-1} * 89  <=> 单日跌幅 <= -11%
ZT_MULT = 11                      # 主板 +10%：前收 * 11 / 10
ZT_ROUND = 5                      # 分位四舍五入：+5 // 10
BUCKET_LABELS = ('<0%', '0~15%', '15~30%', '30~50%', '>50%')
DOC_START = 20260903              # docs/题材持续性验证-20261217.md 样本区间
DOC_END = 20261216


# ============================================================
# 1. 通达信数据读取
# ============================================================
def read_day(path, end_int):
    """读 .day -> [(day, open, high, low, close, amount, vol), ...]，单位：价格=分。"""
    with open(path, 'rb') as f:
        buf = f.read()
    n = len(buf) // 32
    if n <= 0:
        return []
    out = []
    mv = memoryview(buf)
    for d, o, h, l, c, amt, vol, _ in REC.iter_unpack(mv[:n * 32]):
        if d < 19900101 or c <= 0:
            continue
        if d > end_int:
            break
        out.append((d, o, h, l, c, amt, vol))
    return out


def load_calendar(tdx, end_int):
    """交易日历取 sh000001.day（升序 YYYYMMDD 整数）。"""
    p = os.path.join(tdx, 'sh', 'lday', 'sh000001.day')
    bars = read_day(p, end_int)
    return [b[0] for b in bars if 19900101 <= b[0] <= end_int]


def list_mainboard(tdx):
    """主板代码 -> 文件路径（sh 只取 600/601/603/605，sz 只取 000/001/002/003）。"""
    out = []
    for mkt in ('sh', 'sz'):
        d = os.path.join(tdx, mkt, 'lday')
        if not os.path.isdir(d):
            continue
        prefixes = MARKET_PREFIXES[mkt]
        for fn in sorted(os.listdir(d)):
            if not fn.endswith('.day') or not fn.startswith(mkt):
                continue
            code = fn[2:8]
            if len(code) == 6 and code.isdigit() and code.startswith(prefixes):
                out.append((code, os.path.join(d, fn)))
    out.sort()
    return out


def limit_up_cents(prev_close_cents):
    """主板涨停价（分）：前收 * 1.1 四舍五入到分，等价于 backtest_ab_low 的 LIMIT_UP 容差思路。"""
    return (prev_close_cents * ZT_MULT + ZT_ROUND) // 10


def _ex_div_in(bars, lo, hi):
    """[lo, hi] 内是否出现单日收盘跌幅 <= -11%（除权/数据错误）。"""
    start = max(lo + 1, 1)
    mul_a, mul_b = EX_DIV_DROP_CENTS
    for j in range(start, hi + 1):
        prev = bars[j - 1][4]
        if prev > 0 and bars[j][4] * mul_a <= prev * mul_b:
            return True
    return False


# ============================================================
# 2. 扫描首板信号与收益
# ============================================================
def scan(args, cal, start_int, end_int):
    """遍历主板 .day，返回 (trades, counters, elapsed_scan)."""
    t0 = time.time()
    cal_set = set(cal)
    paths = list_mainboard(args.data_dir)
    cnt = defaultdict(int)
    cnt['files'] = len(paths)
    min_amt_yuan = args.min_amount * 1e8
    min_price_cents = int(round(args.min_price * 100))
    min_list_days = args.min_list_days
    trades = []

    for n_file, (code, path) in enumerate(paths, 1):
        try:
            bars = read_day(path, end_int)
        except OSError:
            continue
        if len(bars) < 22:
            continue
        cnt['scanned'] += 1
        n = len(bars)
        # 找到窗口起始 bar 的下标；需要至少 20 根历史算 20 日涨幅
        i = 2
        while i < n and bars[i][0] < start_int:
            i += 1
        for idx in range(i, n):
            bar = bars[idx]
            day = bar[0]
            if day > end_int:
                break
            if day not in cal_set:
                continue
            c = bar[4]
            prev_c = bars[idx - 1][4]
            if c <= 0 or prev_c <= 0 or bar[6] <= 0:
                continue
            # D 日收盘封涨停（主板 10%）
            if c < limit_up_cents(prev_c):
                continue
            # D-1 日不能是涨停（首板 = 连板数 1）
            prev2_c = bars[idx - 2][4]
            if prev2_c > 0 and bars[idx - 1][4] >= limit_up_cents(prev2_c):
                continue
            if idx < 20:
                cnt['skip_short20'] += 1
                continue
            cnt['first_board_raw'] += 1

            # 可选通用门槛（默认关闭，严格复现题材文档）
            if min_amt_yuan > 0 and bar[5] < min_amt_yuan:
                cnt['skip_amt'] += 1
                continue
            if min_price_cents > 0 and c < min_price_cents:
                cnt['skip_price'] += 1
                continue
            if min_list_days > 0 and idx + 1 < min_list_days:
                cnt['skip_list'] += 1
                continue

            # 除权剔除：覆盖 D-20（20 日涨幅基准）到 D+5（持有窗口）
            hi = min(idx + 5, n - 1)
            if _ex_div_in(bars, idx - 20, hi):
                cnt['skip_exdiv'] += 1
                continue

            # D+1 入场：缺 D+1 / 停牌 / 开盘封涨停 -> no_fill
            if idx + 1 >= n:
                cnt['skip_no_next_bar'] += 1
                continue
            d1 = bars[idx + 1]
            open_c = d1[1]
            if open_c <= 0 or d1[6] <= 0:
                cnt['no_fill_suspended'] += 1
                continue
            if open_c >= limit_up_cents(c):
                cnt['no_fill_limit_up_open'] += 1
                continue

            # 主口径需要 D+5 收盘
            if idx + 5 >= n:
                cnt['skip_d5_missing'] += 1
                continue
            base_c = bars[idx - 20][4]
            if base_c <= 0:
                cnt['skip_short20'] += 1
                continue

            # 20 日涨幅精确分档（整数比较避免浮点边界误差；右闭分档）
            if c < base_c:
                b = 0
            elif c * 100 <= base_c * 115:
                b = 1
            elif c * 100 <= base_c * 130:
                b = 2
            elif c * 100 <= base_c * 150:
                b = 3
            else:
                b = 4
            r20 = (c / base_c - 1.0) * 100.0

            d1c = bars[idx + 1][4]
            d2c = bars[idx + 2][4]
            d3c = bars[idx + 3][4]
            d5c = bars[idx + 5][4]
            d1_g = (d1c / open_c - 1.0) * 100.0
            d2_g = (d2c / open_c - 1.0) * 100.0
            d3_g = (d3c / open_c - 1.0) * 100.0
            d5_g = (d5c / open_c - 1.0) * 100.0
            low5 = min(bars[idx + 1][3], bars[idx + 2][3], bars[idx + 3][3],
                       bars[idx + 4][3], bars[idx + 5][3])
            low7 = (low5 * 100 <= open_c * 93)   # 最低价相对买入价 <= -7%

            trades.append({
                'day': day, 'b': b, 'r20': r20,
                'd1_g': d1_g, 'd2_n': d2_g - COST_PCT,
                'd3_g': d3_g, 'd5_n': d5_g - COST_PCT, 'd5_g': d5_g,
                'low7': low7,
            })
            cnt['trades'] += 1
        if n_file % 800 == 0:
            print(f'   ... 已扫描 {n_file}/{len(paths)} 个文件, 首板样本 {len(trades)}',
                  file=sys.stderr)
    elapsed = time.time() - t0
    return trades, dict(cnt), elapsed


# ============================================================
# 3. 统计与 Markdown 输出
# ============================================================
def _pctl(sorted_vals, q):
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _bucket_stats(rs):
    n = len(rs)
    if not n:
        return {'n': 0}
    d5n = [t['d5_n'] for t in rs]
    d2n = [t['d2_n'] for t in rs]
    d1g = [t['d1_g'] for t in rs]
    d3g = [t['d3_g'] for t in rs]
    d5g = [t['d5_g'] for t in rs]
    s = sorted(d5n)
    return {
        'n': n,
        'win': round(sum(1 for x in d5n if x > 0) / n * 100.0, 1),
        'mean': round(sum(d5n) / n, 2),
        'median': round(_pctl(s, 0.5), 2),
        'p10': round(_pctl(s, 0.10), 2),
        'lose7': round(sum(1 for t in rs if t['low7']) / n * 100.0, 1),
        'd2_mean': round(sum(d2n) / n, 2),
        'd2_win': round(sum(1 for x in d2n if x > 0) / n * 100.0, 1),
        'd1_g': round(sum(d1g) / n, 2),
        'd3_g': round(sum(d3g) / n, 2),
        'd5_g': round(sum(d5g) / n, 2),
    }


def summarize(rows):
    out = {b: _bucket_stats([t for t in rows if t['b'] == b]) for b in range(5)}
    out['all'] = _bucket_stats(rows)
    return out


def _table_net(summary):
    lines = ['| 20日涨幅 | n | 胜率 | 均值 | 中位 | P10 | 跌7% | D+2合法均值 | D+2胜率 |',
             '|---|---|---|---|---|---|---|---|---|']
    for key, label in list(enumerate(BUCKET_LABELS)) + [('all', '全部首板')]:
        d = summary[key]
        if not d.get('n'):
            lines.append(f'| {label} | 0 | - | - | - | - | - | - | - |')
            continue
        lines.append(
            f"| {label} | {d['n']} | {d['win']:.1f}% | {d['mean']:.2f}% | "
            f"{d['median']:.2f}% | {d['p10']:.2f}% | {d['lose7']:.1f}% | "
            f"{d['d2_mean']:.2f}% | {d['d2_win']:.1f}% |")
    return lines


def _table_gross(summary):
    lines = ['| 20日涨幅 | n | D+1 均 | D+3 均 | D+5 均 | 跌7% |',
             '|---|---|---|---|---|---|']
    for key, label in list(enumerate(BUCKET_LABELS)) + [('all', '全部首板')]:
        d = summary[key]
        if not d.get('n'):
            lines.append(f'| {label} | 0 | - | - | - | - |')
            continue
        lines.append(
            f"| {label} | {d['n']} | {d['d1_g']:.2f}% | {d['d3_g']:.2f}% | "
            f"{d['d5_g']:.2f}% | {d['lose7']:.1f}% |")
    return lines


def _yearly_lines(rows):
    by_year = defaultdict(list)
    for t in rows:
        by_year[t['day'] // 10000].append(t)
    lines = ['| 年份 | 全部 n | 全部净均 | 全部胜率 | <0% n | <0% 净均 | <0% 胜率 | '
             '0~15% 净均 | 15~30% 净均 | 30~50% 净均 | >50% 净均 |',
             '|---|---|---|---|---|---|---|---|---|---|---|']
    for y in sorted(by_year):
        rs = by_year[y]
        all_s = _bucket_stats(rs)
        low_rs = [t for t in rs if t['b'] == 0]
        low_s = _bucket_stats(low_rs)

        def _mean(b):
            xs = [t['d5_n'] for t in rs if t['b'] == b]
            return f'{sum(xs) / len(xs):.2f}%' if xs else '-'

        low_n = low_s.get('n', 0)
        low_mean = f"{low_s['mean']:.2f}%" if low_n else '-'
        low_win = f"{low_s['win']:.1f}%" if low_n else '-'
        lines.append(
            f"| {y} | {all_s['n']} | {all_s['mean']:.2f}% | {all_s['win']:.1f}% | "
            f"{low_n} | {low_mean} | {low_win} | {_mean(1)} | {_mean(2)} | "
            f"{_mean(3)} | {_mean(4)} |")
    return lines


def _monthly_low_lines(rows):
    low_rows = [t for t in rows if t['b'] == 0]
    by_month = defaultdict(list)
    for t in low_rows:
        by_month[str(t['day'])[:6]].append(t['d5_n'])
    lines = ['| 月份 | n | D+5 净均 | 胜率 |', '|---|---|---|---|']
    pos_months = 0
    for m in sorted(by_month):
        xs = by_month[m]
        mean = sum(xs) / len(xs)
        win = sum(1 for x in xs if x > 0) / len(xs) * 100.0
        if mean > 0:
            pos_months += 1
        lines.append(f'| {m} | {len(xs)} | {mean:.2f}% | {win:.1f}% |')
    total_months = len(by_month)
    return lines, pos_months, total_months


def build_report(args, cal, trades, cnt, elapsed, scan_elapsed):
    start_day, end_day = cal[0], cal[-1]
    full = summarize(trades)
    lines = []
    lines += [
        f'# 首板 20 日涨幅分档复核（{start_day} ~ {end_day}）', '',
        f'- 交易日 {len(cal)} 个：{start_day} ~ {end_day}；数据：本地通达信日线（不复权），'
        f'主板 600/601/603/605 + 000/001/002/003',
        f'- 扫描文件 {cnt.get("files", 0)} 个，有效股票 {cnt.get("scanned", 0)} 只；'
        f'数据目录 `{args.data_dir}`',
        '- 首板：D 日收盘封涨停（前收×1.1 四舍五入到分）且 D-1 日收盘非涨停；'
        '20 日涨幅 = D 收盘 / D-20 交易日收盘 - 1（个股自身 K 线倒数第 20 根）',
        '- 入场/出场：D+1 开盘买；D+1 开盘 >= 涨停价或停牌 -> no_fill 剔除；'
        'D+5 收盘卖为主口径，另附 D+2 合法 T+1 与 D+1/D+3/D+5 毛收益',
        '- 成本：逐笔扣双边 0.3%；跌 7%：D+1~D+5 期间最低价相对买入价 <= -7%（盘中口径）',
        '- 除权：D-20 ~ D+5 窗口内单日收盘跌幅 <= -11% 的样本整笔剔除',
        '- 分档边界（右闭）：<0% / [0,15%] / (15,30%] / (30,50%] / >50%',
        '- ST：**ST 未剔除**（离线无历史 ST 状态；主板 ST 5% 涨停无法通过 10% 涨停价判定，'
        '天然不会成为信号日，但非名称级严格过滤）',
        '- 题材文档未设成交额/股价/上市天数硬门槛（本脚本默认 0 关闭；'
        'AB 文档通用门槛 1 亿/3 元/120 日可用参数打开）',
        f'- 过滤开启情况：min_amount={args.min_amount} 亿, min_price={args.min_price} 元, '
        f'min_list_days={args.min_list_days}',
        f'- 漏斗：首板原始信号 {cnt.get("first_board_raw", 0)}；'
        f'20日历史不足 {cnt.get("skip_short20", 0)}；成交额剔除 {cnt.get("skip_amt", 0)}；'
        f'股价剔除 {cnt.get("skip_price", 0)}；上市天数剔除 {cnt.get("skip_list", 0)}；'
        f'除权剔除 {cnt.get("skip_exdiv", 0)}；缺D+1 {cnt.get("skip_no_next_bar", 0)}；'
        f'no_fill(涨停开盘) {cnt.get("no_fill_limit_up_open", 0)}；'
        f'no_fill(停牌) {cnt.get("no_fill_suspended", 0)}；'
        f'缺D+5 {cnt.get("skip_d5_missing", 0)}；有效样本 {cnt.get("trades", 0)}',
        f'- 扫描耗时 {scan_elapsed:.1f}s，总耗时 {elapsed:.1f}s', '',
        '## 1. D+5 净收益分档（扣 0.3% 成本，no_fill 剔除）', '',
    ]
    lines += _table_net(full)
    lines += ['', '## 2. 文档同口径毛收益对照（未扣成本，同一有效样本）', '']
    lines += _table_gross(full)
    lines += ['', '## 3. 年度稳定性（D+5 净收益）', '']
    lines += _yearly_lines(trades)

    # 最近 250 交易日切片
    recent_cal = cal[-250:] if len(cal) > 250 else cal
    recent_rows = [t for t in trades if t['day'] >= recent_cal[0]]
    recent_s = summarize(recent_rows)
    lines += ['', f'## 4. 最近 250 交易日对照（{recent_cal[0]} ~ {recent_cal[-1]}）', '']
    lines += _table_net(recent_s)

    # 文档同窗口切片（只有窗口与数据有交集时输出）
    doc_rows = [t for t in trades if DOC_START <= t['day'] <= DOC_END]
    if doc_rows:
        doc_s = summarize(doc_rows)
        lines += ['', f'## 5. 文档同窗口对照（{DOC_START} ~ {DOC_END}，'
                      '文档原样本 68 个信号交易日）', '']
        lines += _table_gross(doc_s)
        lines += ['']
        lines += _table_net(doc_s)

    monthly_lines, pos_months, total_months = _monthly_low_lines(trades)
    lines += ['', f'## 6. 月度稳定性（<0% 档 D+5 净收益；{pos_months}/{total_months} 个月均值为正）', '']
    lines += monthly_lines

    lines += [
        '', '## 7. 口径限制（引用前必读）', '',
        '- 数据源差异：文档用同花顺涨停池（池内成员）＋新浪日 K；本脚本用本地通达信日线'
        '按“收盘封涨停价”推算涨停，不能识别盘中触板后炸板（与文档的池成员口径可能有个别差异）。',
        '- 通达信日线**不复权**：仅能按单日跌幅 <= -11% 反向检测除权；小额分红（跌幅在 11% 内）'
        '无法识别，会带来 1~2% 级误差；除权日涨停价判定也可能有边界误差。',
        '- **ST 未剔除**（离线无历史名称/状态）；主板 ST 5% 涨停无法通过 10% 涨停判定，'
        '但无法像名称过滤那样严谨排除历史 ST/风险警示。',
        '- 文档原始收益为毛收益且未剔除 no_fill；本脚本主表扣 0.3% 成本并剔除 D+1 涨停开盘/停牌，'
        '因此主表均值天然比文档口径低约 0.3pp 左右（另见第 2 节毛收益表做同口径对照）。',
        '- 出场按个股自身 K 线 D+k 根（停牌日无 bar 自然顺延），与 backtest_ab_low 一致；'
        'D+5 缺失（窗口末尾或停牌）的样本已剔除并单独计数。',
        '- 胜率定义按任务要求为 D+5 扣费后收益 > 0 的占比；文档表头历史胜率为 D+1 收益 > 0，'
        '两者不可直接对比。',
    ]
    return '\n'.join(lines) + '\n', full, recent_s, doc_rows, monthly_lines, pos_months, total_months


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

    ap = argparse.ArgumentParser(description='首板 + 20 日涨幅分档五年复核（本地通达信日线）')
    ap.add_argument('--days', type=int, default=1200, help='最近 N 个交易日（默认 1200）')
    ap.add_argument('--start', type=int, help='起始日 YYYYMMDD（可选，与 --days 二选一）')
    ap.add_argument('--end', type=int, default=20261218, help='结束日 YYYYMMDD（默认 20261218）')
    ap.add_argument('--data-dir', default=TDX_DEFAULT, help='通达信 vipdoc 目录')
    ap.add_argument('--min-amount', type=float, default=0.0, help='最小成交额（亿；0=不启用，AB 口径为 1）')
    ap.add_argument('--min-price', type=float, default=0.0, help='最低收盘价（元；0=不启用，AB 口径为 3）')
    ap.add_argument('--min-list-days', type=int, default=0,
                    help='最少本地日线条数（0=不启用，AB 口径为 120；TDX 起点 2021-08-02）')
    ap.add_argument('--no-write', action='store_true', help='只打印终端，不写 Markdown 文件')
    ap.add_argument('--out-dir', default=os.path.join(_ROOT, 'backtest_out'),
                    help='Markdown 输出目录（默认 backtest_out）')
    args = ap.parse_args(argv)

    t0 = time.time()
    tdx = args.data_dir
    if not os.path.isdir(tdx):
        raise SystemExit(f'通达信目录不存在: {tdx}')
    end_int = int(args.end)
    cal_all = load_calendar(tdx, end_int)
    if not cal_all:
        raise SystemExit(f'日历为空，检查 --end / --data-dir: {end_int}')
    if args.start:
        cal = [d for d in cal_all if d >= int(args.start)]
    else:
        cal = cal_all[-args.days:]
    if not cal:
        raise SystemExit('交易日窗口为空，检查 --start/--end/--days')
    if len(cal) > args.days:
        cal = cal[-args.days:]
    start_int, end_day = cal[0], cal[-1]
    end_int = end_day
    print(f'窗口: {start_int} ~ {end_day}，共 {len(cal)} 个交易日', file=sys.stderr)

    trades, cnt, scan_elapsed = scan(args, cal, start_int, end_int)
    elapsed = time.time() - t0
    report, full, recent_s, doc_rows, _, _, _ = build_report(
        args, cal, trades, cnt, elapsed, scan_elapsed)

    # 终端打印 Markdown（去掉超长月度明细，只留摘要行）
    head, sep, _tail = report.partition('## 6. 月度稳定性')
    sys.stdout.write(head)
    if sep:
        summary_tail = report[report.index(sep):].splitlines()
        sys.stdout.write(summary_tail[0] + '\n')
        sys.stdout.write(f'- 月度明细见 Markdown 文件（共 {max(len(summary_tail) - 2, 0)} 行）\n')
    sys.stdout.write('\n')

    if not args.no_write:
        os.makedirs(args.out_dir, exist_ok=True)
        out_path = os.path.join(args.out_dir, f'first_board_gain_{start_int}_{end_day}.md')
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(report)
        print(f'报告已写出: {out_path}')

    low_all = full[0]
    print(f'\n[要点] 全样本 n={full["all"]["n"]}，D+5净均值={full["all"]["mean"]}%，'
          f'胜率={full["all"]["win"]}%；<0%档 n={low_all.get("n", 0)}，'
          f'D+5净均值={low_all.get("mean", "-")}%，胜率={low_all.get("win", "-")}%')
    if doc_rows:
        doc_low = summarize(doc_rows)[0]
        print(f'[文档窗口 {DOC_START}~{DOC_END}] <0%档 n={doc_low.get("n", 0)}，'
              f'D+5净均值={doc_low.get("mean", "-")}%，'
              f'毛均值={doc_low.get("d5_g", "-")}%，胜率={doc_low.get("win", "-")}%')
    print(f'总耗时 {elapsed:.1f}s')
    return 0


if __name__ == '__main__':
    sys.exit(main())
