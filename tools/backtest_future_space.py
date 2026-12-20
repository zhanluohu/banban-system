#!/usr/bin/env python3
"""未来空间验证 — 只读回测 (2022~2026, 主板, 1~2 连板)

只做统计验证: 不改 RULES、不改生产代码、不上线。

待验证的用户理论: 「低位 + 1~2 个涨停 + 未来空间」→ 空间越大, 后续收益越高。
分档口径 (D0 = 第 1 或第 2 个连续涨停日):
    空间 = 250 日前高 / D0 收盘 - 1
    0~20% / 20~40% / 40~100% / >100%  (空间越大 = 离 250 日前高越远 = 越"低位")

对外口径 (与仓库一致):
    买入 = D+1 开盘 (可执行价); 卖出 = D+N 收盘 (N=1 违反 T+1, 仅诊断, 不作对外口径)
    成本 = 逐笔双边 0.3%; 一字板 = 入场价封涨停 → no_fill, 不进分母
    复权 = 不复权原始价 + 自建乘性前复权 (消除 |单日|>11% 的除权跳空) = "剔除权"

数据: 腾讯 ifzq 原始日线 (仓库既有数据源之一); 宇宙 = 新浪 hs_a 全市场当前名单, 只留主板。
注意: 当前名单 → 有幸存者偏差 (退市股不在池内), 报告里必须标注。

用法:
    python3 tools/backtest_future_space.py --fetch            # 取数 (缓存到 .cache/future_space/)
    python3 tools/backtest_future_space.py --run              # 统计 + 出表
    python3 tools/backtest_future_space.py --run --limit 50   # 冒烟 (只跑前 50 只)
"""
import argparse
import gzip
import json
import os
import re
import sys
import time
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
CACHE = os.path.join(_ROOT, '.cache', 'future_space')
KL_DIR = os.path.join(CACHE, 'klines')
UNIV = os.path.join(CACHE, 'universe.json')
CAL_PATH = os.path.join(CACHE, 'calendar.json')

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0 Safari/537.36')
# 不复权原始日线 (腾讯 fqkline 的 qfq 是"加法复权", 会在每次分红处扭曲单日涨幅, 不能用)
TENCENT_KLINE = ('https://ifzq.gtimg.cn/appstock/app/kline/kline'
                 '?param={sym},day,{beg},{end},640')
SINA_LIST = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
             'Market_Center.getHQNodeData?page={p}&num=100&sort=symbol&asc=1&node=hs_a')

MAINBOARD = ('sh600', 'sh601', 'sh603', 'sh605', 'sz000', 'sz001', 'sz002', 'sz003')

# 取数窗口: 每段 <= 640 根 (腾讯单次上限), 覆盖 2020-01 ~ 2026-12
WINDOWS = [('2019-01-01', '2022-06-30'),
           ('2022-07-01', '2024-12-31'),
           ('2025-01-01', '2026-12-31')]

COST_PCT = 0.3          # 双边合计, 单位 %
ZT_TOL = 0.011          # 收盘=最高 的一分钱容差
LU_OPEN_TOL = 0.005     # 次日开盘价 >= 涨停价 - 0.005 元 → 买不进
EX_ADJ = 0.11           # 单日 |涨跌幅| > 11% = 除权送转跳空 (主板制度上不可能)
SPACE_EDGES = [0.0, 0.20, 0.40, 1.00]
SPACE_LABELS = ['0~20%', '20~40%', '40~100%', '>100%']
HORIZONS = [1, 2, 3, 5]     # 卖出 = D+N 收盘; N=1 违反 T+1, 只作诊断
MIN_N = 30


# ============================================================
# 0. 工具
# ============================================================
def http_json(url, referer='https://gu.qq.com/', timeout=15, retry=3):
    last = None
    for k in range(retry):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA, 'Referer': referer,
                'Accept': 'application/json, text/plain, */*'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8', 'ignore'))
        except Exception as e:                      # noqa: BLE001
            last = e
            time.sleep(0.6 * (k + 1))
    raise RuntimeError(f'{url[:90]} → {last}')


# ============================================================
# 1. 取数
# ============================================================
def fetch_universe():
    out, p = {}, 1
    while p <= 70:
        rows = http_json(SINA_LIST.format(p=p), referer='https://finance.sina.com.cn',
                         retry=4)
        if not rows:
            break
        for x in rows:
            sym = str(x.get('symbol') or '')
            if not sym.startswith(MAINBOARD):
                continue
            out[sym] = {'code': sym[2:], 'name': x.get('name') or '',
                        'mcap': x.get('mktcap')}
        p += 1
    if not out:
        raise RuntimeError('新浪全市场列表为空')
    os.makedirs(CACHE, exist_ok=True)
    with open(UNIV, 'w', encoding='utf-8') as f:
        json.dump({'ts': time.time(), 'data': out}, f, ensure_ascii=False)
    return out


def _parse_bar(raw):
    """腾讯 [date, open, close, high, low, volume, ...] → (date, o, c, h, l, v)."""
    if len(raw) < 6:
        return None
    try:
        return (raw[0], float(raw[1]), float(raw[2]), float(raw[3]),
                float(raw[4]), float(raw[5]))
    except (TypeError, ValueError):
        return None


def fetch_one(sym, force=False):
    path = os.path.join(KL_DIR, f'{sym}.json.gz')
    if not force and os.path.exists(path):
        with gzip.open(path, 'rt', encoding='utf-8') as f:
            return json.load(f)
    merged = {}
    for beg, end in WINDOWS:
        url = TENCENT_KLINE.format(sym=sym, beg=beg, end=end)
        d = http_json(url)
        node = ((d.get('data') or {}).get(sym) or {})
        rows = node.get('day') or node.get('qfqday') or []
        for raw in rows:
            b = _parse_bar(raw)
            if b and b[0] >= '2020-01-01' and b[2] > 0:
                merged[b[0]] = list(b)
    bars = [merged[k] for k in sorted(merged)]
    out = {'symbol': sym, 'bars': bars, 'ts': time.time(),
           'source': 'tencent raw (unadjusted)'}
    os.makedirs(KL_DIR, exist_ok=True)
    with gzip.open(path, 'wt', encoding='utf-8') as f:
        json.dump(out, f)
    return out


def fetch_calendar():
    """上证指数日线日期序列 (交易日历)."""
    days = set()
    for beg, end in WINDOWS:
        d = http_json(TENCENT_KLINE.format(sym='sh000001', beg=beg, end=end))
        node = ((d.get('data') or {}).get('sh000001') or {})
        rows = node.get('qfqday') or node.get('day') or []
        for raw in rows:
            days.add(raw[0])
    cal = sorted(days)
    with open(CAL_PATH, 'w', encoding='utf-8') as f:
        json.dump(cal, f)
    return cal


def do_fetch(limit=None, workers=6, force=False):
    uni = fetch_universe()
    syms = sorted(uni)
    if limit:
        syms = syms[:limit]
    print(f'📋 主板名单 {len(uni)} 只, 本次取 {len(syms)} 只')
    cal = fetch_calendar()
    print(f'📅 交易日历 {len(cal)} 天: {cal[0]} ~ {cal[-1]}')
    ok, bad, empty, t0 = 0, [], 0, time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_one, s, force): s for s in syms}
        for n, fut in enumerate(as_completed(futs), 1):
            sym = futs[fut]
            try:
                r = fut.result()
                if len(r['bars']) < 60:
                    empty += 1
                ok += 1
            except Exception as e:                  # noqa: BLE001
                bad.append((sym, str(e)[:80]))
            if n % 200 == 0:
                print(f'   ... {n}/{len(syms)}  失败 {len(bad)}  用时 {round(time.time()-t0)}s')
    print(f'✅ 取数完成: 成功 {ok} / 失败 {len(bad)} / K线<60根 {empty}, '
          f'耗时 {round(time.time()-t0, 1)}s')
    if bad:
        with open(os.path.join(CACHE, 'fetch_fail.json'), 'w', encoding='utf-8') as f:
            json.dump(bad, f, ensure_ascii=False, indent=1)
        print(f'⚠️ 失败清单 {os.path.join(CACHE, "fetch_fail.json")}')


# ============================================================
# 2. 事件扫描
# ============================================================
def load_calendar():
    with open(CAL_PATH, encoding='utf-8') as f:
        return json.load(f)


def load_universe():
    with open(UNIV, encoding='utf-8') as f:
        return json.load(f)['data']


def _sliding_max(vals, win):
    """out[i] = max(vals[i-win:i]) (不含 i), 长度不足返回 None."""
    out, dq = [None] * len(vals), deque()
    for i in range(len(vals)):
        if dq and dq[0] < i - win:
            dq.popleft()
        out[i] = vals[dq[0]] if dq else None
        while dq and vals[dq[-1]] <= vals[i]:
            dq.pop()
        dq.append(i)
    return out


def adjust_series(bars):
    """不复权 → 前复权, 消除 |单日涨幅| > 11% 的除权送转跳空 (该日按 0 收益).

    腾讯 fqkline 的 qfq/hfq 是加法复权, 每次分红都会扭曲单日涨幅
    (实测 sh600021 2021-03-02 原始 +9.87%, 腾讯 qfq 显示 +11.56%), 不能用于涨停识别,
    所以这里用原始价 + 自建乘性前复权 (与 docs/低位首板放量验证-20261218.md 同法)。
    返回 (open, high, low, close) 四个调整后序列; 因子逐日分段常数。
    """
    n = len(bars)
    f = [1.0] * n
    jumps = []
    for i in range(n - 1, 0, -1):
        c0, c1 = bars[i - 1][2], bars[i][2]
        if c0 > 0 and c1 > 0 and abs(c1 / c0 - 1) > EX_ADJ:
            f[i - 1] = f[i] * c1 / c0
            jumps.append(i)
        else:
            f[i - 1] = f[i]
    op = [bars[i][1] * f[i] for i in range(n)]
    hi = [bars[i][3] * f[i] for i in range(n)]
    lo = [bars[i][4] * f[i] for i in range(n)]
    cl = [bars[i][2] * f[i] for i in range(n)]
    return op, hi, lo, cl, jumps


def scan_stock(rec, cal, cal_idx, stats):
    """单只股票 → 事件列表."""
    bars = rec['bars']
    n = len(bars)
    if n < 260:
        stats['short_history_stock'] += 1
        return []
    days = [b[0] for b in bars]
    pos = {d: i for i, d in enumerate(days)}
    raw_o = [b[1] for b in bars]
    raw_c = [b[2] for b in bars]
    raw_h = [b[3] for b in bars]
    raw_l = [b[4] for b in bars]
    vol = [b[5] for b in bars]
    openp, high, low, close, jumps = adjust_series(bars)
    stats['ex_div_jumps'] = stats.get('ex_div_jumps', 0) + len(jumps)
    # 涨停: 收盘 >= 涨停价 (原始价 round(昨收×1.1,2)) 且 收盘=最高
    is_lu = [False] * n
    for i in range(1, n):
        if raw_c[i - 1] > 0:
            lu = round(raw_c[i - 1] * 1.1, 2)
            if raw_c[i] >= lu - LU_OPEN_TOL and raw_c[i] >= raw_h[i] - ZT_TOL:
                is_lu[i] = True
    streak = [0] * n
    for i in range(1, n):
        if is_lu[i]:
            streak[i] = (streak[i - 1] + 1) if is_lu[i - 1] else 1
    hmax = _sliding_max(high, 250)          # hmax[i] = max(high[i-250:i])

    out = []
    last = len(cal) - 1
    for ci, day in enumerate(cal):
        i = pos.get(day)
        if i is None or i < 250 or ci + 5 > last or streak[i] not in (1, 2):
            continue
        if vol[i] <= 0:
            stats['suspend_d0'] += 1
            continue
        # D0 一字板 (开=高=低=收) → 剔除
        if raw_o[i] >= raw_h[i] - ZT_TOL and raw_h[i] - raw_l[i] <= ZT_TOL:
            stats['yizi_d0'] += 1
            continue
        space = hmax[i] / close[i] - 1
        b = 0
        while b < 3 and space >= SPACE_EDGES[b + 1]:
            b += 1
        # 入场: D+1 开盘 (可成交判定用原始价, 涨停价按原始收盘 ×1.1 计算)
        e_idx = pos.get(cal[ci + 1]) if ci + 1 < len(cal) else None
        if e_idx is None or vol[e_idx] <= 0:
            stats['no_fill_suspend'] += 1
            continue
        entry = openp[e_idx]
        lu_price = round(raw_c[i] * 1.1, 2)
        if raw_o[e_idx] <= 0 or raw_o[e_idx] >= lu_price - LU_OPEN_TOL:
            stats['no_fill_limit_open'] += 1
            continue
        # 持有窗口内除权送转 (D+1~D+6) → 整笔剔除, 不进分母
        if any(i < j <= i + 6 for j in jumps):
            stats['ex_div_hold_skip'] += 1
            continue
        ev = {'code': rec['symbol'][2:], 'day': day, 'year': day[:4],
              'streak': streak[i], 'space': round(space * 100, 2), 'bucket': b,
              'entry': entry, 'r': {}, 'path': {}}
        good = True
        for N in HORIZONS:
            x_idx = pos.get(cal[ci + N])
            if x_idx is None:
                ev['r'][N] = None
                continue
            ev['r'][N] = round((close[x_idx] / entry - 1) * 100 - COST_PCT, 4)
        # 风险指标 (路径口径): D+1..D+N 最低收盘 / 最大单日跌幅
        for N in (2, 5):
            lows, lim = None, 0
            for k in range(1, N + 1):
                if ci + k > last:
                    good = False
                    break
                x_idx = pos.get(cal[ci + k])
                if x_idx is None:
                    continue
                c = close[x_idx]
                lows = c if lows is None else min(lows, c)
                if k >= 2 and close[x_idx - 1] > 0 and c / close[x_idx - 1] - 1 <= -0.098:
                    lim = 1
            ev['path'][N] = {'mdd': round((lows / entry - 1) * 100, 3)
                             if lows is not None else None,
                             'lose7': 1 if (lows is not None and lows / entry - 1 <= -0.07) else 0,
                             'limit_down': lim}
        if not good:
            stats['short_exit'] += 1
            continue
        out.append(ev)
    return out


# ============================================================
# 3. 统计
# ============================================================
def pctl(sorted_vals, q):
    n = len(sorted_vals)
    if not n:
        return None
    p = (n - 1) * q
    lo = int(p)
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (p - lo)


def agg(events, N, risk=False):
    rets = [e['r'].get(N) for e in events if e['r'].get(N) is not None]
    n = len(rets)
    if not n:
        return {'n': 0}
    s = sorted(rets)
    mean = sum(rets) / n
    var = sum((x - mean) ** 2 for x in rets) / (n - 1) if n > 1 else 0.0
    d = {'n': n,
         'win': round(sum(1 for x in rets if x > 0) / n * 100, 1),
         'mean': round(mean, 2),
         'median': round(pctl(s, 0.5), 2),
         'p10': round(pctl(s, 0.10), 2),
         'p25': round(pctl(s, 0.25), 2),
         'p75': round(pctl(s, 0.75), 2),
         'p90': round(pctl(s, 0.90), 2),
         'min': round(s[0], 2),
         'max': round(s[-1], 2),
         'se': round((var / n) ** 0.5, 3) if n > 1 else None,
         'small': n < MIN_N}
    if risk:
        paths = [e['path'].get(N) for e in events if e['path'].get(N) and e['r'].get(N) is not None]
        if paths:
            mdds = sorted(p['mdd'] for p in paths if p['mdd'] is not None)
            d['lose7'] = round(sum(p['lose7'] for p in paths) / len(paths) * 100, 1)
            d['limit_down'] = round(sum(p['limit_down'] for p in paths) / len(paths) * 100, 1)
            d['mdd_med'] = round(pctl(mdds, 0.5), 2) if mdds else None
            d['mdd_p10'] = round(pctl(mdds, 0.10), 2) if mdds else None
    return d


def fmt_cell(d, key='mean', suffix='%'):
    if not d.get('n'):
        return '—'
    if d.get('small'):
        return '样本不足'
    v = d.get(key)
    return f'{v}{suffix}' if v is not None else '—'


# ============================================================
# 4. 报告
# ============================================================
def build(limit=None):
    t0 = time.time()
    uni = load_universe()
    cal = load_calendar()
    sig_days = [d for d in cal if '2022-01-04' <= d <= '2026-12-11']
    sig_set = set(sig_days)
    cal_sig = sig_days
    bound = cal_sig[len(cal_sig) // 2]
    cal_idx = {d: i for i, d in enumerate(cal)}
    stats = {'short_history_stock': 0, 'suspend_d0': 0, 'ex_div_jumps': 0,
             'yizi_d0': 0, 'no_fill_suspend': 0, 'no_fill_limit_open': 0,
             'ex_div_hold_skip': 0, 'short_exit': 0, 'stocks': 0}
    syms = sorted(uni)
    if limit:
        syms = syms[:limit]
    events, failed = [], 0
    for n, sym in enumerate(syms, 1):
        path = os.path.join(KL_DIR, f'{sym}.json.gz')
        if not os.path.exists(path):
            failed += 1
            continue
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as f:
                rec = json.load(f)
        except Exception:                           # noqa: BLE001
            failed += 1
            continue
        stats['stocks'] += 1
        for e in scan_stock(rec, cal_sig, cal_idx, stats):
            e['half'] = '前半段' if e['day'] <= bound else '后半段'
            if e['space'] < 0:
                stats['space_neg'] = stats.get('space_neg', 0) + 1
            events.append(e)
        if n % 400 == 0:
            print(f'   ... 扫描 {n}/{len(syms)}, 事件 {len(events)}')
    print(f'✅ 扫描完成: 股票 {stats["stocks"]} 只, 读缓存失败 {failed}, '
          f'事件 {len(events)} 笔, 耗时 {round(time.time()-t0, 1)}s')

    out = {'meta': {'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'signal_range': [cal_sig[0], cal_sig[-1]],
                    'trading_days': len(cal_sig), 'half_boundary': bound,
                    'cost_pct': COST_PCT, 'entry': 'D+1 开盘', 'exit': 'D+N 收盘',
                    'adjust': '不复权 + 自建乘性前复权 (消除 |单日|>11% 跳空)',
                    'universe': '主板 600/601/603/605/000/001/002/003',
                    'data_source': '腾讯 ifzq 原始日线 + 新浪 hs_a 名单',
                    'survivorship': '当前名单, 退市股不在池内',
                    'stocks_scanned': stats['stocks'], 'read_fail': failed,
                    'events': len(events), 'funnel': stats,
                    'space_rule': 'space = 250日前高 / D0收盘 - 1, 前高不含 D0'},
           'events': events}
    return out


def write_md(path, o):
    m, ev = o['meta'], o['events']
    by_b = {b: [e for e in ev if e['bucket'] == b] for b in range(4)}
    L = []
    A = L.append
    A(f"# 未来空间验证 — 2022~2026 五年回测 (生成 {m['generated_at']})")
    A('')
    A('## 0. 口径块（引用本文任何数字必须连同本块一起引）')
    A('')
    A('| 项 | 值 |')
    A('|---|---|')
    A(f"| 样本区间 | {m['signal_range'][0]} ~ {m['signal_range'][1]}，{m['trading_days']} 个交易日 |")
    A(f"| 股票池 | {m['universe']}（{m['stocks_scanned']} 只读到日线） |")
    A(f"| 信号 | D0 = 第 1 或第 2 个连续涨停（连板数 ∈ 1,2），主板涨停判定 = 收盘=最高 且 涨幅 ≥ 9.8% |")
    A(f"| 分档 | {m['space_rule']}；0~20% / 20~40% / 40~100% / >100% |")
    A(f"| 买入价 | {m['entry']}（可执行价，不用涨停价） |")
    A(f"| 卖出价 | {m['exit']}（N=1 违反 T+1，仅诊断列；对外结论只用 N≥2） |")
    A(f"| 成本 | 逐笔双边 {m['cost_pct']}%，全部为扣成本后净收益 |")
    A(f"| 一字板 | 已剔除：D0 一字板剔除、D+1 开盘封涨停记 no_fill 不进分母 |")
    A(f"| 复权 | {m['adjust']}（= 剔除权） |")
    A(f"| 数据源 | {m['data_source']} |")
    A(f"| 幸存者偏差 | {m['survivorship']} |")
    A(f"| 前后半段 | 以 {m['half_boundary']} 为界（按交易日对半切） |")
    A(f"| 样本不足 | 单组 n<{MIN_N} 一律标「样本不足」，不给结论 |")
    A('')
    f = m['funnel']
    A(f"事件漏斗：原始事件 {m['events']} 笔；剔除 D0 一字板 {f['yizi_d0']}、"
      f"入场停牌 {f['no_fill_suspend']}、D+1 开盘封涨停 {f['no_fill_limit_open']}；"
      f"历史不足股票 {f['short_history_stock']} 只；"
      f"识别除权送转跳空 {f['ex_div_jumps']} 处（已按 0 收益并入前复权）。")
    A('')
    A('## 1. 主表：四档空间 × 1/2/3/5 日（含 n / 胜率 / 期望 / P10）')
    A('')
    A('| 空间档 | n | D+1 胜率 | D+1 期望 | D+1 P10 | D+2 胜率 | D+2 期望 | D+2 P10 | '
      'D+3 胜率 | D+3 期望 | D+3 P10 | D+5 胜率 | D+5 期望 | D+5 P10 |')
    A('|---|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for b in range(4):
        cells = [SPACE_LABELS[b], str(len(by_b[b]))]
        for N in HORIZONS:
            d = agg(by_b[b], N)
            cells += [f"{d.get('win')}%" if d.get('n') and not d.get('small') else '样本不足',
                      fmt_cell(d), fmt_cell(d, 'p10')]
        A('| ' + ' | '.join(cells) + ' |')
    cells = ['合计', str(len(ev))]
    for N in HORIZONS:
        d = agg(ev, N)
        cells += [f"{d.get('win')}%", fmt_cell(d), fmt_cell(d, 'p10')]
    A('| ' + ' | '.join(cells) + ' |')
    A('')
    A('> D+1 = D+1 开盘买 → D+1 收盘卖，**违反 T+1，不可执行**，仅作分布诊断；'
      '「持有 1 个交易日」的合法口径是 D+2 列（最早可卖点）。')
    A('')
    A('## 2. 尾部风险（D+2 / D+5 路径口径）')
    A('')
    A('| 空间档 | n | D+2 跌7% | D+2 跌停 | D+2 回撤中位 | D+5 跌7% | D+5 跌停 | D+5 回撤中位 | D+5 P10 回撤 |')
    A('|---|---|---|---|---|---|---|---|---|')
    for b in range(4):
        d2, d5 = agg(by_b[b], 2, risk=True), agg(by_b[b], 5, risk=True)
        if not d5.get('n'):
            continue
        sm = '样本不足' if d5.get('small') else ''
        A(f"| {SPACE_LABELS[b]} | {d5['n']} | {d2.get('lose7')}% | {d2.get('limit_down')}% | "
          f"{d2.get('mdd_med')}% | {d5.get('lose7')}% | {d5.get('limit_down')}% | "
          f"{d5.get('mdd_med')}% | {d5.get('mdd_p10')}% {sm} |")
    A('')
    A('## 3. 分年（每格 n / D+N 期望 / D+N 胜率）')
    A('')
    for N in HORIZONS:
        tag = {1: 'D+1（违规仅诊断）', 2: 'D+2（合法 T+1）', 3: 'D+3', 5: 'D+5'}[N]
        A(f'### 3.{N} 卖出日 {tag}')
        A('')
        A('| 空间档 | 2022 | 2023 | 2024 | 2025 | 2026 |')
        A('|---|---|---|---|---|---|')
        for b in range(4):
            cells = [SPACE_LABELS[b]]
            for y in ('2022', '2023', '2024', '2025', '2026'):
                sub = [e for e in by_b[b] if e['year'] == y]
                d = agg(sub, N)
                if not d.get('n'):
                    cells.append('—')
                elif d.get('small'):
                    cells.append(f"n={d['n']} 样本不足")
                else:
                    cells.append(f"n={d['n']} / {d['mean']}% / {d['win']}%")
            A('| ' + ' | '.join(cells) + ' |')
        A('')
    A('## 4. 前后半段（每格 n / 胜率 / 期望 / P10）')
    A('')
    for N in HORIZONS:
        tag = {1: 'D+1（违规仅诊断）', 2: 'D+2（合法 T+1）', 3: 'D+3', 5: 'D+5'}[N]
        A(f'### 4.{N} 卖出日 {tag}')
        A('')
        A('| 空间档 | 前半段 n | 前半胜率 | 前半期望 | 前半 P10 | 后半 n | 后半胜率 | 后半期望 | 后半 P10 |')
        A('|---|---|---|---|---|---|---|---|---|')
        for b in range(4):
            cells = [SPACE_LABELS[b]]
            for half in ('前半段', '后半段'):
                d = agg([e for e in by_b[b] if e['half'] == half], N)
                if not d.get('n'):
                    cells += ['0', '—', '—', '—']
                elif d.get('small'):
                    cells += [str(d['n']), '样本不足', '样本不足', '样本不足']
                else:
                    cells += [str(d['n']), f"{d['win']}%", f"{d['mean']}%", f"{d['p10']}%"]
            A('| ' + ' | '.join(cells) + ' |')
        A('')
    A('## 5. 一板 / 二板拆分（D+2 / D+5）')
    A('')
    A('| 连板数 | 空间档 | n | D+2 期望 | D+2 胜率 | D+5 期望 | D+5 胜率 | D+5 P10 |')
    A('|---|---|---|---|---|---|---|---|')
    for st in (1, 2):
        for b in range(4):
            sub = [e for e in by_b[b] if e['streak'] == st]
            d2, d5 = agg(sub, 2), agg(sub, 5)
            if not d5.get('n'):
                continue
            A(f"| {st} 板 | {SPACE_LABELS[b]} | {d5['n']} | "
              f"{d2.get('mean') if not d2.get('small') else '样本不足'}% | "
              f"{d2.get('win') if not d2.get('small') else '样本不足'}% | "
              f"{d5['mean'] if not d5.get('small') else '样本不足'}% | "
              f"{d5['win'] if not d5.get('small') else '样本不足'}% | "
              f"{d5.get('p10') if not d5.get('small') else '样本不足'}% |")
    A('')
    A('## 6. 单调性检验（问 1：空间越大收益越高？）')
    A('')
    A('| 卖出日 | 0~20% 均值 | 20~40% 均值 | 40~100% 均值 | >100% 均值 | 最大−最小 | 差值 t | 单调 |')
    A('|---|---|---|---|---|---|---|---|')
    for N in HORIZONS:
        rows = [agg(by_b[b], N) for b in range(4)]
        means = [r['mean'] if r.get('n') else None for r in rows]
        if any(x is None for x in means):
            continue
        diff = means[3] - means[0]
        se = ((rows[3]['se'] or 0) ** 2 + (rows[0]['se'] or 0) ** 2) ** 0.5
        t = round(diff / se, 2) if se else None
        mono = all(means[i] <= means[i + 1] for i in range(3))
        tag = {1: 'D+1', 2: 'D+2', 3: 'D+3', 5: 'D+5'}[N]
        A(f"| {tag} | {means[0]}% | {means[1]}% | {means[2]}% | {means[3]}% | "
          f"{round(diff, 2)}pp | {t} | {'是' if mono else '否'} |")
    A('')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(L) + '\n')
    print(f'📄 {path}')


def main(argv=None):
    ap = argparse.ArgumentParser(description='未来空间验证 (只读回测)')
    ap.add_argument('--fetch', action='store_true', help='取数')
    ap.add_argument('--run', action='store_true', help='统计 + 出表')
    ap.add_argument('--limit', type=int, help='冒烟: 只处理前 N 只')
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--force', action='store_true', help='忽略缓存重新取数')
    ap.add_argument('--out', default=os.path.join(_ROOT, 'backtest_out'))
    args = ap.parse_args(argv)
    if args.fetch:
        do_fetch(limit=args.limit, workers=args.workers, force=args.force)
    if args.run:
        o = build(limit=args.limit)
        os.makedirs(args.out, exist_ok=True)
        base = f"future_space_{o['meta']['signal_range'][0]}_{o['meta']['signal_range'][1]}"
        with open(os.path.join(args.out, f'{base}.json'), 'w', encoding='utf-8') as f:
            json.dump(o, f, ensure_ascii=False)
        write_md(os.path.join(args.out, f'{base}.md'), o)
    if not (args.fetch or args.run):
        ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
