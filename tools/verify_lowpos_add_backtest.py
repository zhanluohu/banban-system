#!/usr/bin/env python3
"""低位 1-2 板 + 敢加仓 打法验证（一次性研究脚本，不接生产、不改 RULES）。

用法:
  python3 tools/verify_lowpos_add_backtest.py fetch   # 取数（日历/涨停池/日K，全部落 .cache/lowpos_add）
  python3 tools/verify_lowpos_add_backtest.py run     # 建事件 + 12 组模拟 + 统计 -> results.json / tables.md

口径（与 docs 正文一致）:
  D0 = 信号日（涨停日）；D+1 = 买入日（开盘价买）；最早 D+2 收盘/盘中卖（合法 T+1）。
  买入费 0.03%、卖出费 0.27%，合计双边 0.30%。
  一字跌停 / 停牌 = 无法卖出，顺延；顺延到 D+20 仍无法卖出则剔除并单独计数。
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
    # 涨停池需要覆盖 信号日 -2 个交易日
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
    """不复权 -> 连续序列。单日跌幅 < -11% 视为除权送转，按 0 收益处理。
    返回与 bars 等长的累计因子（越早的 bar 因子越小）。"""
    n = len(bars)
    f = [1.0] * n
    for i in range(1, n):
        r = bars[i]['c'] / bars[i - 1]['c'] if bars[i - 1]['c'] else 1.0
        if r < 0.885:            # 主板跌停 -10%，低于 -11.5% 只可能是除权
            f[i] = f[i - 1] * r  # 该日按 0 收益接续
        else:
            f[i] = f[i - 1]
    return f


def is_yizi_limit_down(bar, prev_c):
    return prev_c is not None and bar['h'] == bar['l'] and bar['c'] < prev_c * 0.985


def build_events(cal, pools, zt_days, klines, lowpct):
    """返回 (events, funnel)。事件 = 通过主板/ST/上市60日/1-2板/低位/gap 的 (code, D)。"""
    sig_days = cal[-SIGNAL_DAYS:]
    ci = {d: i for i, d in enumerate(cal)}
    events, funnel = [], {'pool_rows': 0, 'board': 0, 'st': 0, 'no_bar_d': 0,
                          'limit_pattern': 0, 'new_listing': 0, 'lowpos': 0,
                          'no_bar_d1': 0, 'gap': 0, 'yizi_d1': 0, 'ok': 0}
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
            # 上市不足 60 个交易日
            if i + 1 < 60:
                funnel['new_listing'] += 1
                continue
            # 近 3 个交易日涨停次数 ∈ {1,2}，且末端连板数 ≤ 2
            di = ci[d]
            ztd = zt_days.get(code, set())
            cnt3 = sum(1 for k in range(3) if cal[di - k] in ztd)
            if cnt3 not in (1, 2):
                funnel['limit_pattern'] += 1
                continue
            consec = 0
            k = 0
            while di - k >= 0 and cal[di - k] in ztd:
                consec += 1
                k += 1
            if consec >= 3:
                funnel['limit_pattern'] += 1
                continue
            # 低位：D 收盘距过去 250 日最高价（连续化）跌幅
            f = adj_factor(bars)
            lo = max(0, i - 249)
            hi250 = max(bars[j]['h'] * f[j] for j in range(lo, i + 1))
            close_adj = bars[i]['c'] * f[i]
            drop = close_adj / hi250 - 1 if hi250 else 0.0
            if lowpct > 0 and drop > -lowpct:
                funnel['lowpos'] += 1
                continue
            # D+1 可买性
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
            # 持有窗口内除权 -> 剔除（无法用不复权价算真实收益）
            if any(j < len(bars) and j <= i + 20 and f[j] != f[j - 1] for j in range(i + 1, min(len(bars), i + 21))):
                funnel['exdiv'] = funnel.get('exdiv', 0) + 1
                continue
            funnel['ok'] += 1
            events.append({'code': code, 'name': name, 'D': d, 'i': i,
                           'drop': drop, 'gap': gap, 'cnt3': cnt3, 'consec': consec,
                           'high_days': row.get('high_days')})
    return events, funnel


# ============================================================
# 5. 单笔模拟（现金/手续费/仓位真算）
# ============================================================
def simulate(cal, bars, i_sig, target, mode, add, max_hold=10, max_carry=20):
    """返回交易记录；无法平仓返回 None。资金口径：每笔 1.0 单位本金。
    add=True: 开盘投 0.5，收盘跌破成本 7% 再投 0.5（只加一次）。"""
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
    exit_i = None
    exit_px = None
    reason = None
    daily = []          # (day, 市值)
    min_close = None
    hit_limit_down = False
    peak_px = entry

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
        if bar['c'] < (min_close if min_close is not None else 1e18):
            min_close = bar['c']
        if prev_c and bar['c'] / prev_c - 1 <= -0.098:
            hit_limit_down = True

        if off == 0:
            # 买入日：只允许收盘加仓，不允许卖出（T+1）
            if add and not added and bar['c'] < avg * 0.93:
                shares += 0.5 * (1 - BUY_FEE) / bar['c']
                invested += 0.5
                avg = invested / shares
                added = True
            daily.append((day, shares * bar['c']))
            continue

        if off <= max_hold and exit_i is None:
            if mode == 'intraday' and not untradeable:
                # 止损减仓优先（同日双触发按保守顺序）
                if not reduced and bar['l'] <= avg * 0.90:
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
            elif mode == 'close':
                c = bar['c']
                if untradeable:
                    pass
                elif not reduced and c <= avg * 0.90:
                    qty = shares * 0.5
                    cash_out += qty * c * (1 - SELL_FEE)
                    shares -= qty
                    reduced = True
                elif shares > 1e-12 and c >= avg * (1 + target):
                    cash_out += shares * c * (1 - SELL_FEE)
                    shares = 0.0
                    exit_i, exit_px, reason = i, c, 'target_close'
                elif add and not added and c < avg * 0.93:
                    shares += 0.5 * (1 - BUY_FEE) / c
                    invested += 0.5
                    avg = invested / shares
                    added = True
        if shares <= 1e-12:
            break
        daily.append((day, shares * bar['c']))
        if off > max_hold and not untradeable:
            # 超过 10 日：第一个可成交日无条件清仓
            cash_out += shares * bar['c'] * (1 - SELL_FEE)
            shares = 0.0
            exit_i, exit_px, reason = i, bar['c'], 'timeout_carry'
            break

    if shares > 1e-12:
        return None                      # 顺延到 D+20 仍无法卖出 -> 剔除
    if exit_i is None:                   # 第 10 日恰好清仓
        exit_i = min(i_buy + max_hold, len(cal) - 1)
        reason = reason or 'timeout'
    net = cash_out - invested
    return {
        'net': net,                       # 以 1.0 单位本金为分母
        'net_deployed': net / invested if invested else 0.0,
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
        return {'n': 0}
    nets = [t['net'] for t in trades]
    mean = sum(nets) / n
    win = sum(1 for x in nets if x > 0) / n
    # 组合权益（每笔 1 单位，现金 0 收益），逐日盯市
    contrib = {}
    for t in trades:
        for day, mv in t['daily']:
            contrib[day] = contrib.get(day, 0.0) + (mv - t['invested'])
        contrib[t['exit']] = contrib.get(t['exit'], 0.0) + t['net'] - (t['daily'][-1][1] - t['invested'] if t['daily'] else 0)
    eq, peak, mdd, cur = 1.0, 1.0, 0.0, 0.0
    ordered = [d for d in cal if d in contrib]
    for d in ordered:
        cur += contrib[d]
        eq = 1.0 + cur
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    return {
        'n': n, 'mean': mean, 'win': win, 'median': pctl(nets, 0.5),
        'p10': pctl(nets, 0.1), 'p25': pctl(nets, 0.25), 'p75': pctl(nets, 0.75),
        'std': (sum((x - mean) ** 2 for x in nets) / max(n - 1, 1)) ** 0.5,
        'hold': sum(t['hold'] for t in trades) / n,
        'worst': min(nets), 'best': max(nets),
        'mdd_units': mdd,
        'd7': sum(1 for t in trades if t['min_close_vs_entry'] <= -0.07) / n,
        'ld': sum(1 for t in trades if t['limit_down']) / n,
        'add_rate': sum(1 for t in trades if t['added']) / n,
        'reduce_rate': sum(1 for t in trades if t['reduced']) / n,
        'mean_deployed': sum(t['net_deployed'] for t in trades) / n,
        'timeout_rate': sum(1 for t in trades if (t['reason'] or '').startswith('timeout')) / n,
    }


def diff_test(a, b):
    """配对差值检验（a、b 为同一批事件的 net 列表）。"""
    n = len(a)
    if n < 2:
        return 0.0, 0.0, n
    d = [x - y for x, y in zip(a, b)]
    m = sum(d) / n
    sd = (sum((x - m) ** 2 for x in d) / (n - 1)) ** 0.5
    se = sd / math.sqrt(n) if sd else 0.0
    t = m / se if se else 0.0
    return m, t, n


def two_sample(a, b):
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return 0.0, 0.0
    m1, m2 = sum(a) / n1, sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    return m1 - m2, (m1 - m2) / se if se else 0.0


def fmt_stats(s):
    if not s or not s.get('n'):
        return '| — | 0 | — | — | — | — | — | — | — | — | — |'
    return ('| %d | %+.2f | %.1f | %+.2f | %+.2f | %.1f | %.1f | %+.2f | %.2f | %+.2f | %.2f |'
            % (s['n'], pct(s['mean']), s['win'] * 100, pct(s['p10']), pct(s['mean_deployed']),
               s['hold'], s['d7'] * 100, pct(s['worst']), s['mdd_units'], pct(s['median']),
               s['ld'] * 100))


def cmd_run(args):
    _ensure_dirs()
    cal = fetch_calendar()
    sig_days = cal[-SIGNAL_DAYS:]
    start_i = cal.index(sig_days[0]) - 2
    pool_days = cal[start_i:]
    pools, missing_pool = {}, []
    for d in pool_days:
        p = _read_json(os.path.join(POOL_DIR, d.replace('-', '') + '.json'))
        if p is None:
            missing_pool.append(d)
        else:
            pools[d] = p
    if missing_pool:
        print('缺涨停池: %d 日 %s' % (len(missing_pool), missing_pool[:5]))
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

    # 数据校验：涨停池 latest vs 新浪收盘
    diffs, chk = [], 0
    for d in sig_days:
        for r in pools[d]['info'][:200]:
            bars = klines.get(str(r['code']))
            if not bars:
                continue
            m = {b['day']: b['c'] for b in bars}
            if d in m and r.get('latest'):
                diffs.append(abs(m[d] / float(r['latest']) - 1))
                chk += 1
    diffs.sort()
    print('涨停价 vs 新浪收盘: n=%d 中位偏差=%.6f 超1%%占比=%.4f'
          % (chk, diffs[len(diffs) // 2] if diffs else -1,
             sum(1 for x in diffs if x > 0.01) / len(diffs) if diffs else -1))

    base_events, funnel = build_events(cal, pools, zt_days, klines, 0.0)
    print('漏斗(无低位过滤):', funnel)

    results = {'caliber': {}, 'main': {}, 'funnel': funnel,
               'pool_days': len(pool_days), 'sig_days': [sig_days[0], sig_days[-1]]}

    # 低位阈值敏感性（含 0 = 无过滤）
    sens = {}
    for th in (0.0, 0.30, 0.50, 0.70):
        evs = [e for e in base_events if th == 0 or e['drop'] <= -th]
        sens['%.2f' % th] = {'events': len(evs)}
        for add in (False, True):
            for mode in ('close', 'intraday'):
                key = 'th%.2f_%s_%s' % (th, mode, 'add' if add else 'noadd')
                trs = []
                for e in evs:
                    bars = klines[e['code']]
                    r = simulate(cal, bars, e['i'], 0.05, mode, add)
                    if r is None:
                        continue
                    r.update({'code': e['code'], 'D': e['D'], 'drop': e['drop']})
                    trs.append(r)
                sens[key] = stats(trs, cal)
                sens[key]['trades'] = [{k: v for k, v in t.items() if k != 'daily'} for t in trs]

    results['sens'] = sens

    # 主表：3 档止盈 × 2 触发 × 加仓/不加仓（低位 50%）
    evs50 = [e for e in base_events if e['drop'] <= -0.50]
    print('低位≥50%% 事件: %d' % len(evs50))
    main = {}
    for tp in (0.03, 0.05, 0.08):
        for mode in ('close', 'intraday'):
            for add in (False, True):
                key = 'tp%d_%s_%s' % (int(tp * 100), mode, 'add' if add else 'noadd')
                trs, skipped = [], 0
                for e in evs50:
                    r = simulate(cal, klines[e['code']], e['i'], tp, mode, add)
                    if r is None:
                        skipped += 1
                        continue
                    r.update({'code': e['code'], 'D': e['D'], 'drop': e['drop']})
                    trs.append(r)
                s = stats(trs, cal)
                s['skipped'] = skipped
                s['trades'] = [{k: v for k, v in t.items() if k != 'daily'} for t in trs]
                main[key] = s
    results['main'] = main

    # 前后半段（按信号日切分）
    mid = sig_days[len(sig_days) // 2]
    results['split_day'] = mid
    halves = {}
    for key, s in main.items():
        tp = int(key.split('_')[0][2:]) / 100
        mode = 'intraday' if 'intraday' in key else 'close'
        add = key.endswith('add') and not key.endswith('noadd')
        for half, cond in (('first', lambda d: d < mid), ('second', lambda d: d >= mid)):
            trs = []
            for e in evs50:
                if not cond(e['D']):
                    continue
                r = simulate(cal, klines[e['code']], e['i'], tp, mode, add)
                if r:
                    trs.append(r)
            halves['%s_%s' % (key, half)] = stats(trs, cal)
    results['halves'] = halves

    # 加仓 vs 不加仓 配对检验（同一事件、同参数）
    paired = {}
    for tp in (0.03, 0.05, 0.08):
        for mode in ('close', 'intraday'):
            a, b = [], []
            for e in evs50:
                ra = simulate(cal, klines[e['code']], e['i'], tp, mode, True)
                rb = simulate(cal, klines[e['code']], e['i'], tp, mode, False)
                if ra and rb:
                    a.append(ra['net'])
                    b.append(rb['net'])
            m, t, n = diff_test(a, b)
            paired['tp%d_%s' % (int(tp * 100), mode)] = {'diff': m, 't': t, 'n': n,
                                                         'mean_add': sum(a) / n if n else 0,
                                                         'mean_noadd': sum(b) / n if n else 0}
    results['paired'] = paired

    # 低位阈值 vs 无过滤（同一配置：tp5% 收盘 不加仓 / 加仓）
    lowtest = {}
    for add in (False, True):
        for th in (0.30, 0.50, 0.70):
            lo = [e for e in base_events if e['drop'] <= -th]
            hi = [e for e in base_events if e['drop'] > -th]
            sl = [simulate(cal, klines[e['code']], e['i'], 0.05, 'close', add) for e in lo]
            sh = [simulate(cal, klines[e['code']], e['i'], 0.05, 'close', add) for e in hi]
            sl = [x['net'] for x in sl if x]
            sh = [x['net'] for x in sh if x]
            m, t = two_sample(sl, sh)
            lowtest['%.2f_%s' % (th, 'add' if add else 'noadd')] = {
                'n_low': len(sl), 'n_high': len(sh), 'mean_low': sum(sl) / len(sl) if sl else 0,
                'mean_high': sum(sh) / len(sh) if sh else 0, 'diff': m, 't': t}
    results['lowtest'] = lowtest

    _write_json(os.path.join(CACHE, 'results.json'), results)
    print('结果写入', os.path.join(CACHE, 'results.json'))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['fetch', 'run'])
    a = ap.parse_args()
    if a.cmd == 'fetch':
        cmd_fetch(a)
    else:
        cmd_run(a)
