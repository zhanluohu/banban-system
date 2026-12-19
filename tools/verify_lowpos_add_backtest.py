#!/usr/bin/env python3
"""低位 1-2 板 + 敢加仓 打法验证（一次性研究脚本，不接生产、不改 RULES）。

用法:
  python3 tools/verify_lowpos_add_backtest.py fetch   # 取数（日历/涨停池/日K，全部落 .cache/lowpos_add）
  python3 tools/verify_lowpos_add_backtest.py run     # 建事件 + 全部组模拟 + 统计 -> results.json / tables.md

口径（与 docs 正文一致）:
  D0 = 信号日（涨停日）；D+1 = 买入日（开盘价买）；最早 D+2 收盘/盘中卖（合法 T+1）。
  买入费 0.03%、卖出费 0.27%，合计双边 0.30%。
  一字跌停 / 停牌 = 无法卖出，顺延；顺延到 D+20 仍无法卖出则剔除并单独计数。
  资金口径：每笔 1.0 单位本金。加仓版 = 开盘投 0.5，收盘跌破成本 7% 再投 0.5（只加一次）。
"""
import os
import sys
import json
import time
import math
import argparse
from concurrent.futures import ThreadPoolExecutor

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
sys.path.insert(0, _ROOT)

from run_all import http_get, is_mainboard  # noqa: E402

CACHE = os.path.join(_ROOT, '.cache', 'lowpos_add')
POOL_DIR = os.path.join(CACHE, 'pools')
KLINE_DIR = os.path.join(CACHE, 'klines')
BUY_FEE = 0.0003
SELL_FEE = 0.0027
SIGNAL_DAYS = 250
KLINE_BARS = 620
THS_FIELDS = ('199112,10,9001,330323,330324,330325,9002,330329,133971,133970,'
              '1968584,3475914,9003,9004')


def _ensure_dirs():
    for d in (CACHE, POOL_DIR, KLINE_DIR):
        os.makedirs(d, exist_ok=True)


def _read_json(path, default=None):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


# ============================================================
# 1. 交易日历（新浪 sh000001）
# ============================================================
def fetch_calendar(datalen=760):
    path = os.path.join(CACHE, 'calendar.json')
    cached = _read_json(path)
    if cached and cached.get('days'):
        return cached['days']
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           'CN_MarketData.getKLineData?symbol=sh000001&scale=240&ma=no&datalen=%d' % datalen)
    raw = http_get(url, timeout=20, max_retries=3)
    rows = json.loads(raw)
    days = [r['day'] for r in rows]
    _write_json(path, {'days': days, 'ts': int(time.time())})
    return days


# ============================================================
# 2. 同花顺涨停池（逐日翻页，校验 len == total）
# ============================================================
def fetch_pool_day(date_compact):
    path = os.path.join(POOL_DIR, '%s.json' % date_compact)
    cached = _read_json(path)
    if cached is not None:
        return cached
    rows, total, page = [], None, 1
    while page <= 12:
        url = ('https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page=%d&limit=100'
               '&field=%s&filter=HS,GEM2STAR&order_field=330324&order_type=0&date=%s'
               % (page, THS_FIELDS, date_compact))
        raw = http_get(url, headers={'Referer': 'https://data.10jqka.com.cn/'},
                       timeout=20, max_retries=3)
        if not raw:
            raise RuntimeError('pool %s page %d empty' % (date_compact, page))
        obj = json.loads(raw)
        data = obj.get('data') or {}
        info = data.get('info') or []
        total = (data.get('page') or {}).get('total', 0)
        rows.extend(info)
        if len(rows) >= total or not info:
            break
        page += 1
        time.sleep(0.12)
    if total is None or len(rows) != total:
        raise RuntimeError('pool %s incomplete: %d/%s' % (date_compact, len(rows), total))
    out = {'date': date_compact, 'total': total, 'info': rows}
    _write_json(path, out)
    time.sleep(0.12)
    return out


def fetch_index(symbol='sh000300', datalen=760):
    path = os.path.join(CACHE, 'index_%s.json' % symbol)
    cached = _read_json(path)
    if cached and cached.get('data'):
        return cached['data']
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           'CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d'
           % (symbol, datalen))
    raw = http_get(url, timeout=20, max_retries=3)
    rows = json.loads(raw)
    data = [{'day': r['day'], 'o': float(r['open']), 'c': float(r['close'])} for r in rows]
    _write_json(path, {'ts': int(time.time()), 'data': data})
    return data


# ============================================================
# 3. 个股日 K（新浪，不复权）
# ============================================================
def _sina_symbol(code):
    return ('sh' if code.startswith(('60', '68', '9')) else 'sz') + code


def fetch_kline(code, datalen=KLINE_BARS):
    path = os.path.join(KLINE_DIR, '%s.json' % code)
    cached = _read_json(path)
    if cached and cached.get('data'):
        return cached['data']
    url = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
           'CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=%d'
           % (_sina_symbol(code), datalen))
    raw = http_get(url, timeout=20, max_retries=3)
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except Exception:
        return []
    bars = []
    for r in rows:
        try:
            bars.append({'day': r['day'], 'o': float(r['open']), 'h': float(r['high']),
                         'l': float(r['low']), 'c': float(r['close']),
                         'v': float(r['volume'])})
        except (KeyError, TypeError, ValueError):
            continue
    if bars:
        _write_json(path, {'ts': int(time.time()), 'data': bars})
    return bars


def cmd_fetch(args):
    _ensure_dirs()
    cal = fetch_calendar()
    sig_days = cal[-SIGNAL_DAYS:]
    start_i = cal.index(sig_days[0]) - 2
    pool_days = cal[start_i:]
    print('日历: %d 日, 信号窗口 %s ~ %s (%d 日), 涨停池 %d 日'
          % (len(cal), sig_days[0], sig_days[-1], len(sig_days), len(pool_days)))

    pools = {}
    for i, d in enumerate(pool_days):
        try:
            pools[d] = fetch_pool_day(d.replace('-', ''))
        except Exception as e:
            print('  ❌ %s: %s' % (d, e))
            raise
        if (i + 1) % 20 == 0:
            print('  涨停池 %d/%d' % (i + 1, len(pool_days)))
    print('涨停池完成: %d 日, 合计 %d 条涨停记录'
          % (len(pools), sum(p['total'] for p in pools.values())))

    codes = sorted({r['code'] for p in pools.values() for r in p['info']
                    if is_mainboard(r['code'])})
    print('主板涨停代码(去重): %d' % len(codes))
    done = [0]

    def work(c):
        data = fetch_kline(c)
        done[0] += 1
        if done[0] % 200 == 0:
            print('  日K %d/%d' % (done[0], len(codes)))
        return c, data

    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(work, codes))
    ok = sum(1 for c in codes if _read_json(os.path.join(KLINE_DIR, '%s.json' % c)))
    print('日K完成: %d/%d 有数据' % (ok, len(codes)))


# ============================================================
# 4. 事件构建
# ============================================================
def adj_factor(bars):
    """不复权 -> 连续序列（最新一根 = 1.0）。单日跌幅 < -11% 视为除权送转，
    该日按 0 收益接续：折算因子只作用于更早的 bar。"""
    n = len(bars)
    f = [1.0] * n
    for i in range(n - 2, -1, -1):
        r = bars[i + 1]['c'] / bars[i]['c'] if bars[i]['c'] else 1.0
        f[i] = f[i + 1] * (r if r < 0.885 else 1.0)
    return f


def is_yizi_limit_down(bar, prev_c):
    return prev_c is not None and bar['h'] == bar['l'] and bar['c'] < prev_c * 0.985


def build_events(cal, pools, zt_days, klines):
    """事件 = 通过 主板/非ST/上市60日/近3日1-2板且连板≤2/可买 的 (code, D)。
    低位阈值作为事件字段（drop），由调用方过滤，便于敏感性分析。"""
    sig_days = cal[-SIGNAL_DAYS:]
    ci = {d: i for i, d in enumerate(cal)}
    events = []
    funnel = {'pool_rows': 0, 'board': 0, 'st': 0, 'no_bar_d': 0, 'new_listing': 0,
              'limit_pattern': 0, 'no_bar_d1': 0, 'gap': 0, 'yizi_d1': 0,
              'exdiv': 0, 'ok': 0}
    for d in sig_days:
        pool = pools.get(d)
        if not pool:
            continue
        for row in pool['info']:
            code, name = str(row.get('code')), str(row.get('name') or '')
            funnel['pool_rows'] += 1
            if not is_mainboard(code):
                funnel['board'] += 1
                continue
            if 'ST' in name.upper() or '退' in name:
                funnel['st'] += 1
                continue
            bars = klines.get(code) or []
            bidx = {b['day']: i for i, b in enumerate(bars)}
            if d not in bidx:
                funnel['no_bar_d'] += 1
                continue
            i = bidx[d]
            if i + 1 < 60:
                funnel['new_listing'] += 1
                continue
            di = ci[d]
            ztd = zt_days.get(code, set())
            cnt3 = sum(1 for k in range(3) if cal[di - k] in ztd)
            consec = 0
            k = 0
            while di - k >= 0 and cal[di - k] in ztd:
                consec += 1
                k += 1
            if cnt3 not in (1, 2) or consec >= 3:
                funnel['limit_pattern'] += 1
                continue
            if i + 1 >= len(bars) or bars[i + 1]['day'] != cal[di + 1]:
                funnel['no_bar_d1'] += 1
                continue
            b1 = bars[i + 1]
            c0 = bars[i]['c']
            if c0 <= 0 or b1['o'] <= 0:
                funnel['no_bar_d1'] += 1
                continue
            gap = b1['o'] / c0 - 1
            if gap > 0.07:
                funnel['gap'] += 1
                continue
            if b1['h'] == b1['l'] and gap > 0.095:
                funnel['yizi_d1'] += 1
                continue
            f = adj_factor(bars)
            if any(f[j] != f[j - 1] for j in range(i + 1, min(len(bars), i + 21))):
                funnel['exdiv'] += 1
                continue
            lo = max(0, i - 249)
            hi250 = max(bars[j]['h'] * f[j] for j in range(lo, i + 1))
            drop = bars[i]['c'] * f[i] / hi250 - 1 if hi250 else 0.0
            funnel['ok'] += 1
            events.append({'code': code, 'name': name, 'D': d, 'i': di, 'i_bar': i,
                           'drop': drop, 'gap': gap, 'cnt3': cnt3, 'consec': consec,
                           'high_days': row.get('high_days')})
    return events, funnel


# ============================================================
# 5. 单笔模拟（现金/手续费/仓位真算）
# ============================================================
def simulate(cal, bars, i_sig, target, mode, add, stop_loss=None,
             max_hold=10, max_carry=20):
    """返回交易记录；无法平仓返回 None。每笔 1.0 单位本金。

    stop_loss=None  -> 原始规则「收盘/盘中亏 10% 减仓一半」
    stop_loss=0.05/0.07/0.10 -> 硬止损全清（与三档止盈交叉）
    add=True         -> 开盘 0.5，收盘跌破成本 7%（且未触发止损）再投 0.5，只加一次
    """
    bidx = {b['day']: b for b in bars}
    i_buy = i_sig + 1
    b0 = bidx.get(cal[i_buy])
    if not b0:
        return None
    entry = b0['o']
    init_cash = 0.5 if add else 1.0
    shares = init_cash * (1 - BUY_FEE) / entry
    invested = init_cash
    avg = invested / shares
    cash_out = 0.0
    added = reduced = False
    exit_i = exit_px = None
    reason = None
    daily = []
    min_close = None
    hit_limit_down = False

    def mark(day, bar):
        daily.append((day, cash_out + shares * bar['c'] - invested))

    for off in range(0, max_carry + 1):
        i = i_buy + off
        if i >= len(cal):
            break
        day = cal[i]
        bar = bidx.get(day)
        if bar is None:
            continue
        prev_c = bidx[cal[i - 1]]['c'] if cal[i - 1] in bidx else None
        untradeable = is_yizi_limit_down(bar, prev_c)
        if min_close is None or bar['c'] < min_close:
            min_close = bar['c']
        if prev_c and bar['c'] / prev_c - 1 <= -0.098:
            hit_limit_down = True

        if off == 0:
            if add and not added and bar['c'] < avg * 0.93 and (
                    not stop_loss or bar['c'] > avg * (1 - stop_loss)):
                shares += 0.5 * (1 - BUY_FEE) / bar['c']
                invested += 0.5
                avg = invested / shares
                added = True
            mark(day, bar)
            continue

        if off <= max_hold:
            if mode == 'intraday' and not untradeable:
                if stop_loss:
                    thr = avg * (1 - stop_loss)
                    if bar['l'] <= thr:
                        px = bar['o'] if bar['o'] <= thr else thr
                        cash_out += shares * px * (1 - SELL_FEE)
                        shares = 0.0
                        exit_i, exit_px, reason = i, px, 'stop_intraday'
                elif not reduced and bar['l'] <= avg * 0.90:
                    px = bar['o'] if bar['o'] <= avg * 0.90 else avg * 0.90
                    qty = shares * 0.5
                    cash_out += qty * px * (1 - SELL_FEE)
                    shares -= qty
                    reduced = True
                if shares > 1e-12 and bar['h'] >= avg * (1 + target):
                    px = bar['o'] if bar['o'] >= avg * (1 + target) else avg * (1 + target)
                    cash_out += shares * px * (1 - SELL_FEE)
                    shares = 0.0
                    exit_i, exit_px, reason = i, px, 'target_intraday'
                if (shares > 1e-12 and add and not added and not reduced
                        and bar['c'] < avg * 0.93
                        and (not stop_loss or bar['c'] > avg * (1 - stop_loss))):
                    shares += 0.5 * (1 - BUY_FEE) / bar['c']
                    invested += 0.5
                    avg = invested / shares
                    added = True
            elif mode == 'close' and not untradeable:
                c = bar['c']
                if stop_loss and c <= avg * (1 - stop_loss):
                    cash_out += shares * c * (1 - SELL_FEE)
                    shares = 0.0
                    exit_i, exit_px, reason = i, c, 'stop_close'
                elif not stop_loss and not reduced and c <= avg * 0.90:
                    qty = shares * 0.5
                    cash_out += qty * c * (1 - SELL_FEE)
                    shares -= qty
                    reduced = True
                elif shares > 1e-12 and c >= avg * (1 + target):
                    cash_out += shares * c * (1 - SELL_FEE)
                    shares = 0.0
                    exit_i, exit_px, reason = i, c, 'target_close'
                elif add and not added and not reduced and c < avg * 0.93:
                    shares += 0.5 * (1 - BUY_FEE) / c
                    invested += 0.5
                    avg = invested / shares
                    added = True
            if off == max_hold and shares > 1e-12 and not untradeable:
                cash_out += shares * bar['c'] * (1 - SELL_FEE)
                shares = 0.0
                exit_i, exit_px, reason = i, bar['c'], 'timeout'
        else:
            if not untradeable and shares > 1e-12:
                cash_out += shares * bar['c'] * (1 - SELL_FEE)
                shares = 0.0
                exit_i, exit_px, reason = i, bar['c'], 'timeout_carry'
        mark(day, bar)
        if shares <= 1e-12:
            break

    if shares > 1e-12:
        return None
    if exit_i is None:
        return None
    return {
        'net': cash_out - invested,
        'net_deployed': (cash_out - invested) / invested if invested else 0.0,
        'hold': exit_i - i_buy,
        'exit': cal[exit_i],
        'entry': entry, 'avg': avg,
        'invested': invested, 'added': added, 'reduced': reduced,
        'reason': reason,
        'min_close_vs_entry': (min_close / entry - 1) if min_close else 0.0,
        'limit_down': hit_limit_down,
        'daily': daily,
        'exit_px': exit_px,
    }


# ============================================================
# 6. 统计
# ============================================================
def pct(x, nd=2):
    return round(x * 100, nd)


def pctl(xs, q):
    if not xs:
        return 0.0
    s = sorted(xs)
    k = (len(s) - 1) * q
    f = int(math.floor(k))
    c = min(f + 1, len(s) - 1)
    return s[f] + (s[c] - s[f]) * (k - f)


def stats(trades, cal):
    n = len(trades)
    if n == 0:
        return {'n': 0, 'payoff': None, 'avg_win': None, 'avg_loss': None,
                'breakeven_win': None}
    nets = [t['net'] for t in trades]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    mean = sum(nets) / n
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    payoff = (avg_win / abs(avg_loss)) if losses and avg_loss else None
    breakeven = (1.0 / (1.0 + payoff)) if payoff else None

    # 逐日盯市：每笔取其最近一次已知 P&L，未开仓为 0，平仓后保持最终值
    idx = {d: k for k, d in enumerate(cal)}
    series = []
    for t in trades:
        m = {idx[d]: v for d, v in t['daily']}
        series.append(m)
    lo = min((min(m) for m in series if m), default=0)
    hi = max((max(m) for m in series if m), default=0)
    active = [0.0] * len(trades)
    eq, peak, mdd = 1.0, 1.0, 0.0
    conc = {}
    for t in trades:
        for d, _ in t['daily']:
            conc[d] = conc.get(d, 0) + 1
    max_conc = max(conc.values()) if conc else 1
    for k in range(lo, hi + 1):
        for j, m in enumerate(series):
            if k in m:
                active[j] = m[k]
        eq = 1.0 + sum(active)
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)

    return {
        'n': n, 'mean': mean, 'win': len(wins) / n, 'median': pctl(nets, 0.5),
        'p10': pctl(nets, 0.1), 'p25': pctl(nets, 0.25), 'p75': pctl(nets, 0.75),
        'std': (sum((x - mean) ** 2 for x in nets) / max(n - 1, 1)) ** 0.5,
        'hold': sum(t['hold'] for t in trades) / n,
        'worst': min(nets), 'best': max(nets),
        'avg_win': avg_win, 'avg_loss': avg_loss,
        'payoff': payoff, 'breakeven_win': breakeven,
        'mdd_units': mdd,
        'max_conc': max_conc,
        'mdd_pct': mdd / max_conc if max_conc else 0.0,
        'acct_ret': sum(nets) / max_conc if max_conc else 0.0,
        'd7': sum(1 for t in trades if t['min_close_vs_entry'] <= -0.07) / n,
        'ld': sum(1 for t in trades if t['limit_down']) / n,
        'add_rate': sum(1 for t in trades if t['added']) / n,
        'reduce_rate': sum(1 for t in trades if t['reduced']) / n,
        'mean_deployed': sum(t['net_deployed'] for t in trades) / n,
        'timeout_rate': sum(1 for t in trades if (t['reason'] or '').startswith('timeout')) / n,
        'reasons': {r: sum(1 for t in trades if t['reason'] == r)
                    for r in sorted({t['reason'] for t in trades})},
    }


def diff_test(a, b):
    n = len(a)
    if n < 2:
        return 0.0, 0.0, n
    d = [x - y for x, y in zip(a, b)]
    m = sum(d) / n
    sd = (sum((x - m) ** 2 for x in d) / (n - 1)) ** 0.5
    se = sd / math.sqrt(n) if sd else 0.0
    return m, (m / se if se else 0.0), n


def two_sample(a, b):
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return 0.0, 0.0
    m1, m2 = sum(a) / n1, sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    return m1 - m2, ((m1 - m2) / se if se else 0.0)


HDR = ('| 止盈 | 止损 | n | 代码数 | 净期望 | 超额 | 胜率 | 平均盈利 | 平均亏损 | 盈亏比 | '
       '打平胜率 | 平均持有 | MDD | 单笔最大亏 | 跌7% | 跌停 | P10 | 加仓率 |')
SEP = ('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')


def fmt_row(label_tp, label_sl, s):
    if not s or not s.get('n'):
        return ('| %s | %s | 0 | — | — | — | — | — | — | — | — | — | — | — | — | — | — | — |'
                % (label_tp, label_sl))
    payoff = '%.2f' % s['payoff'] if s.get('payoff') else '∞'
    be = '%.1f%%' % (s['breakeven_win'] * 100) if s.get('breakeven_win') else '—'
    ex = '%+.2f%%' % (s['mean_excess'] * 100) if s.get('mean_excess') is not None else '—'
    return ('| %s | %s | %d | %d | %+.2f%% | %s | %.1f%% | %+.2f%% | %+.2f%% | %s | %s | %.1f | '
            '%.1f%% | %.2f%% | %.1f%% | %.1f%% | %+.2f%% | %.1f%% |'
            % (label_tp, label_sl, s['n'], s.get('codes', 0), pct(s['mean']), ex,
               s['win'] * 100, pct(s['avg_win']), pct(s['avg_loss']), payoff, be, s['hold'],
               (s.get('mdd_pct') or 0) * 100, pct(s['worst']), s['d7'] * 100,
               s['ld'] * 100, pct(s['p10']), s['add_rate'] * 100))


IDX_O = {}
IDX_C = {}


def day_cluster(trades, field='net'):
    """按信号日聚类：同一天的多笔信号高度相关，不能当独立样本。"""
    by = {}
    for t in trades:
        if field in t:
            by.setdefault(t['D'], []).append(t[field])
    dm = [sum(v) / len(v) for v in by.values()]
    n = len(dm)
    if n < 2:
        return {'n_days': n, 'mean': dm[0] if dm else 0.0, 't': 0.0}
    m = sum(dm) / n
    sd = (sum((x - m) ** 2 for x in dm) / (n - 1)) ** 0.5
    return {'n_days': n, 'mean': m, 't': (m / (sd / math.sqrt(n))) if sd else 0.0}


def run_group(cal, klines, events, tp, mode, add, stop_loss, bench_o=None, bench_c=None):
    bench_o = bench_o if bench_o is not None else IDX_O
    bench_c = bench_c if bench_c is not None else IDX_C
    trs, skipped = [], 0
    for e in events:
        r = simulate(cal, klines[e['code']], e['i'], tp, mode, add, stop_loss=stop_loss)
        if r is None:
            skipped += 1
            continue
        r.update({'code': e['code'], 'D': e['D'], 'drop': e['drop']})
        if bench_o and cal[e['i'] + 1] in bench_o and r['exit'] in bench_c:
            b = bench_c[r['exit']] / bench_o[cal[e['i'] + 1]] - 1
            r['bench'] = b
            r['excess'] = r['net'] - b
        trs.append(r)
    s = stats(trs, cal)
    s['skipped'] = skipped
    s['codes'] = len({t['code'] for t in trs})
    if trs and 'excess' in trs[0]:
        xs = [t['excess'] for t in trs if 'excess' in t]
        m = sum(xs) / len(xs)
        sd = (sum((x - m) ** 2 for x in xs) / max(len(xs) - 1, 1)) ** 0.5
        s['mean_excess'] = m
        s['win_excess'] = sum(1 for x in xs if x > 0) / len(xs)
        s['t_excess'] = m / (sd / math.sqrt(len(xs))) if sd and xs else 0.0
    else:
        s['mean_excess'] = None
        s['win_excess'] = None
        s['t_excess'] = None
    s['trades'] = [{k: v for k, v in t.items() if k != 'daily'} for t in trs]
    s['cluster_net'] = day_cluster(s['trades'], 'net')
    s['cluster_excess'] = day_cluster(s['trades'], 'excess')
    return s


def cmd_run(args):
    _ensure_dirs()
    cal = fetch_calendar()
    sig_days = cal[-SIGNAL_DAYS:]
    start_i = cal.index(sig_days[0]) - 2
    pool_days = cal[start_i:]
    pools, missing = {}, []
    for d in pool_days:
        p = _read_json(os.path.join(POOL_DIR, d.replace('-', '') + '.json'))
        (pools.__setitem__(d, p) if p is not None else missing.append(d))
    if missing:
        print('缺涨停池: %d 日 %s' % (len(missing), missing[:5]))
        raise SystemExit(1)

    zt_days = {}
    for d, p in pools.items():
        for r in p['info']:
            if is_mainboard(r['code']):
                zt_days.setdefault(r['code'], set()).add(d)

    codes = sorted(zt_days)
    klines = {}
    for c in codes:
        k = _read_json(os.path.join(KLINE_DIR, '%s.json' % c))
        if k and k.get('data'):
            klines[c] = k['data']
    print('日K覆盖: %d/%d' % (len(klines), len(codes)))

    # 校验：涨停池 latest vs 新浪收盘
    diffs = []
    for d in sig_days:
        for r in pools[d]['info']:
            bars = klines.get(str(r['code']))
            if not bars or not r.get('latest'):
                continue
            m = {b['day']: b['c'] for b in bars}
            if d in m:
                diffs.append(abs(m[d] / float(r['latest']) - 1))
    diffs.sort()
    print('涨停价 vs 新浪收盘: n=%d 中位偏差=%.6f 超1%%占比=%.4f'
          % (len(diffs), diffs[len(diffs) // 2] if diffs else -1,
             sum(1 for x in diffs if x > 0.01) / len(diffs) if diffs else -1))

    base_events, funnel = build_events(cal, pools, zt_days, klines)
    print('漏斗:', funnel)

    global IDX_O, IDX_C
    idx = fetch_index('sh000300')
    IDX_O = {b['day']: b['o'] for b in idx}
    IDX_C = {b['day']: b['c'] for b in idx}
    print('沪深300: %d 根, %s ~ %s' % (len(idx), idx[0]['day'], idx[-1]['day']))

    results = {'funnel': funnel, 'pool_days': len(pool_days),
               'sig_days': [sig_days[0], sig_days[-1]],
               'price_check': {'n': len(diffs),
                               'median': diffs[len(diffs) // 2] if diffs else None,
                               'over1pct': (sum(1 for x in diffs if x > 0.01) / len(diffs))
                               if diffs else None}}

    # 主表 12 组：原始规则（−10% 减仓一半）
    evs50 = [e for e in base_events if e['drop'] <= -0.50]
    mid = sig_days[len(sig_days) // 2]
    print('低位≥50%% 事件: %d' % len(evs50))
    main = {}
    for tp in (0.03, 0.05, 0.08):
        for mode in ('close', 'intraday'):
            for add in (False, True):
                key = 'tp%d_%s_%s' % (int(tp * 100), mode, 'add' if add else 'noadd')
                main[key] = run_group(cal, klines, evs50, tp, mode, add, None)
    results['main'] = main
    results['n_low50'] = len(evs50)

    # 止损三档 × 止盈三档 × 触发 × 加仓 = 36 组
    grid = {}
    for sl in (0.05, 0.07, 0.10):
        for tp in (0.03, 0.05, 0.08):
            for mode in ('close', 'intraday'):
                for add in (False, True):
                    key = 'sl%d_tp%d_%s_%s' % (int(sl * 100), int(tp * 100), mode,
                                               'add' if add else 'noadd')
                    grid[key] = run_group(cal, klines, evs50, tp, mode, add, sl)
    results['grid'] = grid

    # 止损网格 · 前后半段（只为盈亏比 ≥1.2 的格子渲染）
    grid_h = {}
    for sl in (0.05, 0.07, 0.10):
        for tp in (0.03, 0.05, 0.08):
            for mode in ('close', 'intraday'):
                for add in (False, True):
                    for half, cond in (('first', lambda d: d < mid),
                                       ('second', lambda d: d >= mid)):
                        grid_h['sl%d_tp%d_%s_%s_%s' % (
                            int(sl * 100), int(tp * 100), mode,
                            'add' if add else 'noadd', half)] = run_group(
                            cal, klines, [e for e in evs50 if cond(e['D'])], tp, mode, add, sl)
    results['grid_halves'] = grid_h

    # 前后半段（主表 + 原始规则）
    mid = sig_days[len(sig_days) // 2]
    results['split_day'] = mid
    halves = {}
    for tp in (0.03, 0.05, 0.08):
        for mode in ('close', 'intraday'):
            for add in (False, True):
                for half, cond in (('first', lambda d: d < mid), ('second', lambda d: d >= mid)):
                    evs = [e for e in evs50 if cond(e['D'])]
                    halves['tp%d_%s_%s_%s' % (int(tp * 100), mode,
                                              'add' if add else 'noadd', half)] = \
                        run_group(cal, klines, evs, tp, mode, add, None)
    results['halves'] = halves

    # 加仓 vs 不加仓 配对检验
    paired = {}
    for tp in (0.03, 0.05, 0.08):
        for mode in ('close', 'intraday'):
            a, b, pd = [], [], {}
            for e in evs50:
                ra = simulate(cal, klines[e['code']], e['i'], tp, mode, True)
                rb = simulate(cal, klines[e['code']], e['i'], tp, mode, False)
                if ra and rb:
                    d = ra['net'] - rb['net']
                    a.append(ra['net'])
                    b.append(rb['net'])
                    pd.setdefault(e['D'], []).append(d)
            m, t, n = diff_test(a, b)
            dm = [sum(v) / len(v) for v in pd.values()]
            nd = len(dm)
            cm = sum(dm) / nd if nd else 0.0
            csd = ((sum((x - cm) ** 2 for x in dm) / (nd - 1)) ** 0.5) if nd > 1 else 0.0
            paired['tp%d_%s' % (int(tp * 100), mode)] = {
                'diff': m, 't': t, 'n': n, 'mean_add': sum(a) / n if n else 0,
                'mean_noadd': sum(b) / n if n else 0,
                'n_days': nd, 'diff_day': cm,
                't_day': (cm / (csd / math.sqrt(nd))) if csd and nd else 0.0}
    results['paired'] = paired

    # 低位阈值敏感性（0 / 30 / 50 / 70）
    sens = {}
    for th in (0.0, 0.30, 0.50, 0.70):
        evs = [e for e in base_events if th == 0 or e['drop'] <= -th]
        sens['%.2f' % th] = {'n_events': len(evs)}
        for add in (False, True):
            for mode in ('close', 'intraday'):
                sens['%.2f' % th]['%s_%s' % (mode, 'add' if add else 'noadd')] = \
                    run_group(cal, klines, evs, 0.05, mode, add, None)
    results['sens'] = sens

    # 低位阈值敏感性 · 前后半段（5% 收盘）
    sens_h = {}
    for th in (0.0, 0.30, 0.50, 0.70):
        evs = [e for e in base_events if th == 0 or e['drop'] <= -th]
        for add in (False, True):
            for half, cond in (('first', lambda d: d < mid), ('second', lambda d: d >= mid)):
                sens_h['%.2f_%s_%s' % (th, 'add' if add else 'noadd', half)] = \
                    run_group(cal, klines, [e for e in evs if cond(e['D'])], 0.05, 'close',
                              add, None)
    results['sens_halves'] = sens_h

    # 低位 vs 非低位（同配置 tp5% 收盘）
    lowtest = {}
    for add in (False, True):
        for th in (0.30, 0.50, 0.70):
            lo = run_group(cal, klines, [e for e in base_events if e['drop'] <= -th],
                           0.05, 'close', add, None)
            hi = run_group(cal, klines, [e for e in base_events if e['drop'] > -th],
                           0.05, 'close', add, None)
            m, t = two_sample([x['net'] for x in lo['trades']],
                              [x['net'] for x in hi['trades']])
            lowtest['%.2f_%s' % (th, 'add' if add else 'noadd')] = {
                'n_low': lo['n'], 'n_high': hi['n'],
                'mean_low': lo['mean'], 'mean_high': hi['mean'],
                'diff': m, 't': t,
                'low_day': lo['cluster_net'], 'high_day': hi['cluster_net']}
    results['lowtest'] = lowtest

    _write_json(os.path.join(CACHE, 'results.json'), results)
    render(results)
    print('结果写入', os.path.join(CACHE, 'results.json'))


# ============================================================
# 7. 渲染 markdown 表格（供文档引用，数字全部程序生成）
# ============================================================
def render(r):
    L = []
    add = L.append
    add('## 主表（原始规则：−10% 减仓一半）\n')
    add(HDR)
    add(SEP)
    for tp in (3, 5, 8):
        for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
            for an, alabel in ((False, '不加仓'), (True, '加仓')):
                k = 'tp%d_%s_%s' % (tp, mode, 'add' if an else 'noadd')
                add(fmt_row('%d%% / %s' % (tp, mname), '−10%% 减半(%s)' % alabel, r['main'][k]))
    add('')
    add('## 止损三档 × 止盈三档（止损=全清）\n')
    for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
        for an, alabel in ((False, '不加仓'), (True, '加仓')):
            add('### %s / %s\n' % (mname, alabel))
            add(HDR)
            add(SEP)
            for sl in (5, 7, 10):
                for tp in (3, 5, 8):
                    k = 'sl%d_tp%d_%s_%s' % (sl, tp, mode, 'add' if an else 'noadd')
                    add(fmt_row('%d%%' % tp, '−%d%%' % sl, r['grid'][k]))
            add('')
    add('## 止损网格 · 盈亏比 ≥1.2 的格子（前后半段）\n')
    add('| 组 | 段 | n | 净期望 | 胜率 | 盈亏比 | 打平胜率 | 日均净收益 | t(日) |')
    add('|---|---|---:|---:|---:|---:|---:|---:|---:|')
    for sl in (5, 7, 10):
        for tp in (3, 5, 8):
            for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
                for an, alabel in ((False, '不加仓'), (True, '加仓')):
                    k = 'sl%d_tp%d_%s_%s' % (sl, tp, mode, 'add' if an else 'noadd')
                    s0 = r['grid'][k]
                    if not s0.get('payoff') or s0['payoff'] < 1.2:
                        continue
                    for half, hname in (('first', '前半'), ('second', '后半')):
                        s = r['grid_halves']['%s_%s' % (k, half)]
                        if not s.get('n'):
                            add('| %d%%/−%d%% %s %s | %s | 0 | — | — | — | — | — | — |'
                                % (tp, sl, mname, alabel, hname))
                            continue
                        add('| %d%%/−%d%% %s %s | %s | %d | %+.2f%% | %.1f%% | %.2f | %.1f%% | %+.2f%% | %+.2f |'
                            % (tp, sl, mname, alabel, hname, s['n'], pct(s['mean']),
                               s['win'] * 100, s['payoff'] or 0,
                               (s['breakeven_win'] or 0) * 100,
                               pct(s['cluster_net']['mean']), s['cluster_net']['t']))
    add('')
    add('## 前后半段（主表 12 组）\n')
    add(HDR)
    add(SEP)
    for tp in (3, 5, 8):
        for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
            for an, alabel in ((False, '不加仓'), (True, '加仓')):
                for half, hname in (('first', '前半'), ('second', '后半')):
                    k = 'tp%d_%s_%s_%s' % (tp, mode, 'add' if an else 'noadd', half)
                    add(fmt_row('%d%% / %s' % (tp, mname),
                                '%s(%s)' % (hname, alabel), r['halves'][k]))
    add('')
    add('## 低位阈值敏感性（止盈 5%，原始减仓规则）\n')
    add(HDR)
    add(SEP)
    for th in ('0.00', '0.30', '0.50', '0.70'):
        for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
            for an, alabel in ((False, '不加仓'), (True, '加仓')):
                k = '%s_%s' % (mode, 'add' if an else 'noadd')
                lbl = '无低位过滤' if th == '0.00' else '跌幅≥%s%%' % str(int(float(th) * 100))
                add(fmt_row('5%% / %s' % mname, '%s(%s)' % (lbl, alabel), r['sens'][th][k]))
    add('')
    add('## 低位阈值敏感性 · 前后半段（5% 收盘）\n')
    add('| 阈值 | 口径 | 段 | n | 净期望 | 胜率 | 盈亏比 | 打平胜率 |')
    add('|---|---|---|---:|---:|---:|---:|---:|')
    for th in ('0.00', '0.30', '0.50', '0.70'):
        for an, alabel in ((False, '不加仓'), (True, '加仓')):
            for half, hname in (('first', '前半'), ('second', '后半')):
                s = r['sens_halves']['%s_%s_%s' % (th, 'add' if an else 'noadd', half)]
                lbl = '无低位过滤' if th == '0.00' else '跌幅≥%d%%' % int(float(th) * 100)
                if s.get('n'):
                    add('| %s | %s | %s | %d | %+.2f%% | %.1f%% | %s | %s |'
                        % (lbl, alabel, hname, s['n'], pct(s['mean']), s['win'] * 100,
                           '%.2f' % s['payoff'] if s.get('payoff') else '∞',
                           '%.1f%%' % (s['breakeven_win'] * 100) if s.get('breakeven_win') else '—'))
                else:
                    add('| %s | %s | %s | 0 | — | — | — | — |' % (lbl, alabel, hname))
    add('')
    add('## 加仓 vs 不加仓 配对差\n')
    add('| 组 | n | 信号日 | 加仓均值 | 不加仓均值 | 差值 | t(按笔) | t(按信号日) |')
    add('|---|---:|---:|---:|---:|---:|---:|---:|')
    for tp in (3, 5, 8):
        for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
            p = r['paired']['tp%d_%s' % (tp, mode)]
            add('| %d%% / %s | %d | %d | %+.2f%% | %+.2f%% | %+.2fpp | %+.2f | %+.2f |'
                % (tp, mname, p['n'], p['n_days'], pct(p['mean_add']), pct(p['mean_noadd']),
                   pct(p['diff']), p['t'], p['t_day']))
    add('')
    add('## 主表 12 组 · 按信号日聚类\n')
    add('| 组 | n | 信号日 | 日均净收益 | t(净) | 日均超额 | t(超额) |')
    add('|---|---:|---:|---:|---:|---:|---:|')
    for tp in (3, 5, 8):
        for mode, mname in (('close', '收盘确认'), ('intraday', '盘中触及')):
            for an, alabel in ((False, '不加仓'), (True, '加仓')):
                s = r['main']['tp%d_%s_%s' % (tp, mode, 'add' if an else 'noadd')]
                cn, ce = s['cluster_net'], s['cluster_excess']
                add('| %d%% / %s / %s | %d | %d | %+.2f%% | %+.2f | %+.2f%% | %+.2f |'
                    % (tp, mname, alabel, s['n'], cn['n_days'], pct(cn['mean']), cn['t'],
                       pct(ce['mean']), ce['t']))
    add('')
    add('## 低位组 vs 非低位组（同配置 5% 收盘）\n')
    add('| 阈值 | 口径 | n低位 | 低位均值 | n非低位 | 非低位均值 | 差值 | t(按笔) | 低位日t | 非低位日t |')
    add('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|')
    for th in ('0.30', '0.50', '0.70'):
        for an, alabel in ((False, '不加仓'), (True, '加仓')):
            q = r['lowtest']['%s_%s' % (th, 'add' if an else 'noadd')]
            add('| −%s%% | %s | %d | %+.2f%% | %d | %+.2f%% | %+.2fpp | %+.2f | %+.2f | %+.2f |'
                % (str(int(float(th) * 100)), alabel, q['n_low'], pct(q['mean_low']),
                   q['n_high'], pct(q['mean_high']), pct(q['diff']), q['t'],
                   q['low_day']['t'], q['high_day']['t']))
    add('')
    add('## 漏斗\n')
    f = r['funnel']
    add('| 步骤 | 剩余/剔除 |')
    add('|---|---:|')
    add('| 涨停池记录（250 日） | %d |' % f['pool_rows'])
    add('| 剔非主板 | −%d |' % f['board'])
    add('| 剔 ST/退 | −%d |' % f['st'])
    add('| 剔 D 日无 K 线 | −%d |' % f['no_bar_d'])
    add('| 剔上市不足 60 日 | −%d |' % f['new_listing'])
    add('| 剔非「近3日1-2板」 | −%d |' % f['limit_pattern'])
    add('| 剔 D+1 停牌/无K | −%d |' % f['no_bar_d1'])
    add('| 剔 D+1 开盘涨幅>7%% | −%d |' % f['gap'])
    add('| 剔 D+1 一字涨停 | −%d |' % f['yizi_d1'])
    add('| 剔持有窗口内除权 | −%d |' % f['exdiv'])
    add('| **有效事件（含全部低位档）** | **%d** |' % f['ok'])
    with open(os.path.join(CACHE, 'tables.md'), 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(L) + '\n')
    print('表格写入', os.path.join(CACHE, 'tables.md'))


# ============================================================
# 8. 单日信号扫描（只出信号，不假设 D+1 开盘）
# ============================================================
def cmd_scan(args):
    cal = fetch_calendar()
    d = args.date or cal[-1]
    if d not in cal:
        raise SystemExit('%s 不是交易日' % d)
    di = cal.index(d)
    days = [cal[di - k] for k in (2, 1, 0)]
    pools = {}
    for x in days:
        p = _read_json(os.path.join(POOL_DIR, x.replace('-', '') + '.json'))
        if not p:
            raise SystemExit('缺 %s 涨停池，先跑 fetch' % x)
        pools[x] = p
    zt = {}
    for x, p in pools.items():
        for r in p['info']:
            if is_mainboard(r['code']):
                zt.setdefault(str(r['code']), set()).add(x)

    out = []
    for row in pools[d]['info']:
        code, name = str(row.get('code')), str(row.get('name') or '')
        if not is_mainboard(code):
            continue
        if 'ST' in name.upper() or '退' in name:
            continue
        k = _read_json(os.path.join(KLINE_DIR, code + '.json'))
        if not k or not k.get('data'):
            continue
        bars = k['data']
        m = {b['day']: i for i, b in enumerate(bars)}
        if d not in m:
            continue
        i = m[d]
        if i + 1 < 60:
            continue
        ztd = zt.get(code, set())
        cnt3 = sum(1 for x in days if x in ztd)
        consec = 0
        while di - consec >= 0 and cal[di - consec] in ztd:
            consec += 1
        if cnt3 not in (1, 2) or consec >= 3:
            continue
        f = adj_factor(bars)
        hi = max(bars[j]['h'] * f[j] for j in range(max(0, i - 249), i + 1))
        close = bars[i]['c']
        drop = close * f[i] / hi - 1
        if drop > -args.drop:
            continue
        out.append({'code': code, 'name': name, 'close': close, 'drop': drop,
                    'cnt3': cnt3, 'consec': consec, 'hi': hi, 'bars': len(bars),
                    'high_days': row.get('high_days'), 'turnover': row.get('turnover_rate')})

    out.sort(key=lambda x: x['drop'])
    print('D0=%s 候选 %d 只（主板/非ST/上市≥60日/近3日1-2板/跌幅≥%.0f%%）'
          % (d, len(out), args.drop * 100))
    if not out:
        return
    print('| 代码 | 名称 | D0收盘 | 250日高 | 跌幅 | 结构 | 买入区间 | 加仓位(成本×0.93) | 止盈(+5%) | 止损(-10%) |')
    print('|---|---|---:|---:|---:|---|---|---|---|---|')
    for x in out:
        c = x['close']
        print('| %s | %s | %.2f | %.2f | %.1f%% | %s | %.2f~%.2f | %.2f~%.2f | %.2f~%.2f | %.2f~%.2f |'
              % (x['code'], x['name'], c, x['hi'], x['drop'] * 100,
                 x['high_days'] or ('%d连板' % x['consec']),
                 c, c * 1.07, c * 0.93, c * 1.07 * 0.93,
                 c * 1.05, c * 1.07 * 1.05, c * 0.90, c * 1.07 * 0.90))


# ============================================================
# 9. 与 20261218《低位首板放量验证》对账
# ============================================================
def fixed_net(cal, bars, i_sig, h):
    """D+1 开盘买，D+h 收盘卖（h=2 为最早可卖的合法 T+1）。"""
    bidx = {b['day']: b for b in bars}
    ib, ie = i_sig + 1, i_sig + h
    if ie >= len(cal):
        return None
    b0, b1 = bidx.get(cal[ib]), bidx.get(cal[ie])
    if not b0 or not b1 or b0['o'] <= 0:
        return None
    return (1 - BUY_FEE) / b0['o'] * b1['c'] * (1 - SELL_FEE) - 1


def cmd_bridge(args):
    cal = fetch_calendar()
    end = args.end or '2026-12-17'
    start = args.start or '2025-12-03'
    days = [d for d in cal if start <= d <= end]
    pools = {}
    for d in days:
        p = _read_json(os.path.join(POOL_DIR, d.replace('-', '') + '.json'))
        if p:
            pools[d] = p
    print('对账窗口 %s ~ %s，有效涨停池 %d 日' % (start, end, len(pools)))
    zt = {}
    for d, p in pools.items():
        for r in p['info']:
            if is_mainboard(str(r['code'])):
                zt.setdefault(str(r['code']), set()).add(d)
    klines = {}
    for c in zt:
        k = _read_json(os.path.join(KLINE_DIR, c + '.json'))
        if k and k.get('data'):
            klines[c] = k['data']

    def events(gap_max, excl_yizi_d):
        out = []
        for d, p in pools.items():
            di = cal.index(d)
            for row in p['info']:
                code, name = str(row.get('code')), str(row.get('name') or '')
                if not is_mainboard(code) or 'ST' in name.upper() or '退' in name:
                    continue
                bars = klines.get(code) or []
                bidx = {b['day']: i for i, b in enumerate(bars)}
                if d not in bidx:
                    continue
                i = bidx[d]
                if i + 1 < 60 or i + 1 >= len(bars):
                    continue
                if bars[i + 1]['day'] != cal[di + 1]:
                    continue
                b0, b1 = bars[i], bars[i + 1]
                if excl_yizi_d and not (b0['o'] < b0['c']):
                    continue
                gap = b1['o'] / b0['c'] - 1
                if gap > gap_max:
                    continue
                f = adj_factor(bars)
                lo = max(0, i - 249)
                hi_adj = max(bars[j]['h'] * f[j] for j in range(lo, i + 1))
                lo_adj = min(bars[j]['l'] * f[j] for j in range(lo, i + 1))
                close_adj = b0['c'] * f[i]
                drop = close_adj / hi_adj - 1
                pos = ((close_adj - lo_adj) / (hi_adj - lo_adj)) if hi_adj > lo_adj else 0.5
                amt = [bars[j]['v'] * (bars[j]['o'] + bars[j]['h'] + bars[j]['l'] + bars[j]['c']) / 4
                       for j in range(len(bars))]
                vol = 0.0
                if i >= 20:
                    base = sum(amt[i - 20:i]) / 20
                    vol = amt[i] / base if base else 0.0
                ztd = zt.get(code, set())
                cnt3 = sum(1 for k in range(3) if cal[di - k] in ztd)
                consec = 0
                while di - consec >= 0 and cal[di - consec] in ztd:
                    consec += 1
                out.append({'code': code, 'D': d, 'i': di, 'drop': drop, 'pos': pos,
                            'vol': vol, 'first': row.get('high_days') == '首板',
                            'cnt3': cnt3, 'consec': consec})
        return out

    ev_97 = events(0.097, True)   # 20261218 口径
    ev_70 = events(0.07, False)   # 本次口径

    def run(label, evs, cond):
        sub = [e for e in evs if cond(e)]
        if not sub:
            return None
        row = {'label': label, 'n': len(sub)}
        for h in (2, 5, 10):
            xs = [fixed_net(cal, klines[e['code']], e['i'], h) for e in sub]
            xs = [x for x in xs if x is not None]
            row['d%d' % h] = sum(xs) / len(xs) if xs else None
            row['n%d' % h] = len(xs)
        trs = []
        for e in sub:
            r = simulate(cal, klines[e['code']], e['i'], 0.05, 'close', False)
            if r:
                trs.append(r['net'])
        row['tp5'] = sum(trs) / len(trs) if trs else None
        row['ntp'] = len(trs)
        return row

    rows = [
        ('① 全首板（1218 对照）', ev_97, lambda e: e['first']),
        ('② 全首板+放量2.0', ev_97, lambda e: e['first'] and e['vol'] >= 2.0),
        ('③ 首板+pos≤0.2', ev_97, lambda e: e['first'] and e['pos'] <= 0.2),
        ('④ 首板+pos≤0.2+放量2.0', ev_97, lambda e: e['first'] and e['pos'] <= 0.2 and e['vol'] >= 2.0),
        ('⑤ 首板+pos≤0.4', ev_97, lambda e: e['first'] and e['pos'] <= 0.4),
        ('⑥ 首板（本次口径 gap≤7）', ev_70, lambda e: e['first']),
        ('⑦ 首板+跌幅≥50%', ev_70, lambda e: e['first'] and e['drop'] <= -0.5),
        ('⑧ 首板+跌幅≥50%+放量2.0', ev_70,
         lambda e: e['first'] and e['drop'] <= -0.5 and e['vol'] >= 2.0),
        ('⑨ 首板+pos≤0.2（本次口径）', ev_70, lambda e: e['first'] and e['pos'] <= 0.2),
        ('⑩ 首板+pos≤0.4（本次口径）', ev_70, lambda e: e['first'] and e['pos'] <= 0.4),
        ('⑪ 1-2板（本次形态）', ev_70, lambda e: e['cnt3'] in (1, 2) and e['consec'] < 3),
        ('⑫ 1-2板+跌幅≥50%', ev_70,
         lambda e: e['cnt3'] in (1, 2) and e['consec'] < 3 and e['drop'] <= -0.5),
        ('⑬ 1-2板+跌幅≥50%+放量2.0', ev_70,
         lambda e: e['cnt3'] in (1, 2) and e['consec'] < 3 and e['drop'] <= -0.5 and e['vol'] >= 2.0),
        ('⑭ 1-2板+pos≤0.2', ev_70,
         lambda e: e['cnt3'] in (1, 2) and e['consec'] < 3 and e['pos'] <= 0.2),
    ]
    out = [run(a, b, c) for a, b, c in rows]
    print('| 组 | n | D+2收盘 | D+5收盘 | D+10收盘 | 止盈5%/10日 |')
    print('|---|---:|---:|---:|---:|---:|')
    for r in out:
        if not r:
            continue
        fmt = lambda x: ('%+.2f%%' % (x * 100)) if x is not None else '—'
        print('| %s | %d | %s | %s | %s | %s (n=%d) |'
              % (r['label'], r['n'], fmt(r.get('d2')), fmt(r.get('d5')),
                 fmt(r.get('d10')), fmt(r.get('tp5')), r['ntp']))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['fetch', 'run', 'scan', 'bridge'])
    ap.add_argument('--date', default=None)
    ap.add_argument('--start', default=None)
    ap.add_argument('--end', default=None)
    ap.add_argument('--drop', type=float, default=0.50)
    a = ap.parse_args()
    if a.cmd == 'fetch':
        cmd_fetch(a)
    elif a.cmd == 'run':
        cmd_run(a)
    elif a.cmd == 'scan':
        cmd_scan(a)
    else:
        cmd_bridge(a)
