#!/usr/bin/env python3
"""入场模式对比回测（只读）— 一板 / 二板 / 低吸 × 开盘买 / 回踩买 × 持有 1~5 日

口径（与 backtest_history.py 对外口径对齐）:
  信号日 D0 = 涨停日; 数据源 = 同花顺 limit_up_pool(历史全量) + 新浪日K(不复权)
  买入: 可执行价 —— D+1 开盘 or 回踩限价成交; 涨停价(昨收×1.1)封住 → no_fill, 不进分母
  卖出: 入场后第 h 个交易日收盘 (h=1..5), h>=1 满足 A 股 T+1
  成本: 逐笔扣双边 0.3%
  剔除: 一字板/全天封死(no_fill)、停牌缺K线、除权异常(单日 <= -11%)、ST/退、非主板

用法:
  python3 tools/entry_mode_backtest.py --start 20251205 --end 20261218
  python3 tools/entry_mode_backtest.py --days 250 --end 20261218 --json backtest_out/entry_mode.json
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import run_all as R  # noqa: E402

CACHE = os.path.join(_ROOT, '.cache', 'entrymode')
COST_PCT = 0.3
LIMIT_UP_RATIO = 1.1
LIMIT_UP_TOL = 0.005
ZT_PCT = 0.095            # 连板判定: 收盘涨幅 >= 9.5% (主板 10%, 留 0.5pp 容差)
EX_DIV_DROP = -0.11
MIN_N = 30

THS_API = 'https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool'
THS_FIELDS = ('199112,10,9001,330323,330324,330325,9002,330329,'
              '133971,133970,1968584,3475914,9003,9004')
THS_PAGE = 200
SINA_K = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
          'CN_MarketData.getKLineData?symbol={}&scale=240&ma=no&datalen={}')
KLINE_LEN = 340
TZ_CN = timezone(timedelta(hours=8))


# ============================================================
# 0. 工具
# ============================================================
def _cache_path(*parts):
    p = os.path.join(CACHE, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


def _f(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _ymd(iso):
    return str(iso).replace('-', '')


def _iso(ymd):
    s = str(ymd)
    return f'{s[:4]}-{s[4:6]}-{s[6:]}'


def _gap(lo=0.12, hi=0.22):
    time.sleep(random.uniform(lo, hi))


# ============================================================
# 1. 交易日历 (新浪 上证指数)
# ============================================================
def fetch_calendar(end_iso, need=KLINE_LEN):
    cp = _cache_path('calendar.json')
    cached = _read_json(cp)
    if cached and cached.get('end') == end_iso and len(cached.get('days') or []) >= need - 5:
        return cached['days']
    raw = R.http_get(SINA_K.format('sh000001', KLINE_LEN),
                     headers={'Referer': 'https://finance.sina.com.cn'}, timeout=15)
    data = json.loads(raw) if raw else []
    days = [b['day'] for b in data if b.get('day') and b['day'] <= end_iso]
    _write_json(cp, {'end': end_iso, 'days': days})
    return days


# ============================================================
# 2. 同花顺涨停池 (历史全量, 逐日缓存)
# ============================================================
def fetch_zt_day(ymd, force=False):
    """单日涨停池 → list[dict]; 失败返回 None (不静默补空)."""
    cp = _cache_path('zt', f'{ymd}.json')
    if not force:
        cached = _read_json(cp)
        if isinstance(cached, dict) and cached.get('ok'):
            return cached['rows']
    rows, total, page = [], None, 1
    while page <= 5:
        url = (f'{THS_API}?page={page}&limit={THS_PAGE}&field={THS_FIELDS}'
               f'&filter=HS,GEM2STAR&order_field=330324&order_type=0&date={ymd}')
        raw = R.http_get(url, headers={'Referer': 'https://data.10jqka.com.cn/'},
                         timeout=20, max_retries=2)
        if not raw:
            return None
        try:
            obj = json.loads(raw)
        except Exception:
            return None
        if obj.get('status_code') not in (0, '0'):
            return None
        data = obj.get('data') or {}
        pg = data.get('page') or {}
        if total is None:
            total = int(pg.get('total') or 0)
        info = data.get('info') or []
        rows.extend(info)
        if len(rows) >= total or not info:
            break
        page += 1
        _gap(0.25, 0.35)
    if total is not None and len(rows) < total:
        # 翻页没拉满 → 视为不完整, 不落盘, 交上层计缺数
        return None
    _write_json(cp, {'ok': True, 'date': ymd, 'total': total, 'rows': rows})
    return rows


# ============================================================
# 3. 新浪日 K (不复权, 逐票缓存)
# ============================================================
def _sina_symbol(code):
    c = str(code)
    if c.startswith(('sh', 'sz', 'bj')):
        return c
    return ('sh' if c.startswith('6') else 'sz') + c


def fetch_kline(code, force=False):
    cp = _cache_path('kline', f'{code}.json')
    if not force:
        cached = _read_json(cp)
        if isinstance(cached, dict) and cached.get('ok'):
            return cached['bars']
    url = SINA_K.format(_sina_symbol(code), KLINE_LEN)
    raw = R.http_get(url, headers={'Referer': 'https://finance.sina.com.cn'}, timeout=15)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    bars = []
    for b in data or []:
        try:
            bars.append({'day': b['day'], 'open': float(b['open']), 'high': float(b['high']),
                         'low': float(b['low']), 'close': float(b['close']),
                         'vol': float(b.get('volume') or 0)})
        except (KeyError, TypeError, ValueError):
            continue
    if not bars:
        return None
    _write_json(cp, {'ok': True, 'code': code, 'bars': bars})
    return bars


# ============================================================
# 4. 涨停池行解析
# ============================================================
def _hhmmss(ts):
    v = _f(ts)
    if not v:
        return None
    try:
        return datetime.fromtimestamp(v, TZ_CN).strftime('%H:%M:%S')
    except (OverflowError, OSError, ValueError):
        return None


def _fbt_min(hms):
    if not hms:
        return None
    try:
        h, m = int(hms[:2]), int(hms[3:5])
    except (ValueError, IndexError):
        return None
    if h < 9 or h > 15:
        return None
    return h * 60 + m


def _lbc(text):
    """同花顺 high_days → 板数: 首板=1, N连板=N, N天M板=M."""
    s = str(text or '')
    if s == '首板':
        return 1
    m = re.match(r'^(\d+)天(\d+)板$', s)
    if m:
        return int(m.group(2))
    m = re.match(r'^(\d+)连板$', s)
    if m:
        return int(m.group(1))
    return None


def parse_zt_row(r):
    """同花顺 → 统一行; 只保留主板非 ST."""
    code = str(r.get('code') or '').strip()
    name = str(r.get('name') or '')
    if not R.is_mainboard(code) or R.is_st_or_delist(name):
        return None
    if str(r.get('market_type') or 'HS') != 'HS':
        return None
    hms = _hhmmss(r.get('first_limit_up_time'))
    return {
        'code': code, 'name': name,
        'close': _f(r.get('latest')),
        'pct': _f(r.get('change_rate')),
        'fbt': hms, 'fbt_min': _fbt_min(hms),
        'zbc': int(_f(r.get('open_num'), 0) or 0),
        'hs': _f(r.get('turnover_rate')),                 # 换手率 %
        'ltsz': _f(r.get('currency_value')),              # 流通市值 元
        'high_days': str(r.get('high_days') or ''),
        'lbc': _lbc(str(r.get('high_days') or '')),       # 同花顺板数 (对照用)
        'zt_type': str(r.get('limit_up_type') or ''),
        'suc_rate': _f(r.get('limit_up_suc_rate')),
        'amount': _f(r.get('order_amount')),              # 封单额
    }


# ============================================================
# 5. K 线工具
# ============================================================
def limit_price(prev_close):
    try:
        return round(float(prev_close) * LIMIT_UP_RATIO + 1e-9, 2)
    except (TypeError, ValueError):
        return None


def bar_pct(bars, i):
    if i <= 0 or i >= len(bars):
        return None
    p = bars[i - 1]['close']
    return (bars[i]['close'] / p - 1) * 100 if p else None


def is_zt_bar(bars, i):
    """收盘是否封住涨停 (round(昨收×1.1,2), 容差 0.005)."""
    if i <= 0 or i >= len(bars):
        return False
    lu = limit_price(bars[i - 1]['close'])
    return bool(lu) and bars[i]['close'] >= lu - LIMIT_UP_TOL


def is_one_word(bars, i):
    """一字板: 开=高=低=收 且封在涨停价."""
    if i <= 0 or i >= len(bars):
        return False
    lu = limit_price(bars[i - 1]['close'])
    if not lu or bars[i]['close'] < lu - LIMIT_UP_TOL:
        return False
    b = bars[i]
    return (abs(b['open'] - b['close']) <= LIMIT_UP_TOL
            and abs(b['high'] - b['close']) <= LIMIT_UP_TOL
            and abs(b['low'] - b['close']) <= LIMIT_UP_TOL)


def sealed_all_day(bars, i):
    """全天封死: 开盘即涨停 且 最低价仍在涨停价 (买不进)."""
    if i <= 0 or i >= len(bars):
        return False
    lu = limit_price(bars[i - 1]['close'])
    if not lu:
        return False
    return bars[i]['open'] >= lu - LIMIT_UP_TOL and bars[i]['low'] >= lu - LIMIT_UP_TOL


def consec_boards(bars, i):
    """截至 i 的连续涨停天数 (含 i)."""
    n = 0
    while i - n >= 0 and is_zt_bar(bars, i - n):
        n += 1
    return n


def ma(bars, i, n):
    if i - n + 1 < 0:
        return None
    vals = [bars[k]['close'] for k in range(i - n + 1, i + 1)]
    return sum(vals) / n


def ex_div_in_window(bars, i0, i1):
    for k in range(max(1, i0), min(i1, len(bars) - 1) + 1):
        p = bars[k - 1]['close']
        if p and (bars[k]['close'] / p - 1) <= EX_DIV_DROP:
            return True
    return False


# ============================================================
# 6. 回测主体
# ============================================================
def build_signals(days, klines, split_idx, tag):
    """生成三种入场模式的信号 + 成交 + 1~5 日收益."""
    out = []
    dixi_seen = set()

    def add(mode, sub, meta, bars, d, e, entry_px, note=''):
        """e = 入场 bar 下标; entry_px 已按可执行价确定."""
        gap = (bars[e]['open'] / bars[d]['close'] - 1) * 100 if bars[d]['close'] else None
        rec = {'mode': mode, 'sub': sub, 'group': tag,
               'date': bars[d]['day'], 'code': meta['code'], 'name': meta['name'],
               'consec': meta.get('consec'), 'lbc_ths': meta.get('lbc'),
               'fbt': meta.get('fbt'), 'fbt_min': meta.get('fbt_min'), 'hs': meta.get('hs'),
               'ltsz': meta.get('ltsz'), 'zbc': meta.get('zbc', 0),
               'high_days': meta.get('high_days'), 'zt_type': meta.get('zt_type'),
               'strict1': meta.get('strict1'), 'gap': round(gap, 2) if gap is not None else None,
               'half': 0 if d < split_idx else 1, 'year': bars[d]['day'][:4],
               'entry_date': bars[e]['day'], 'entry': round(entry_px, 3),
               'lag': e - d, 'note': note, 'rets': {}}
        for h in range(1, 6):
            if e + h < len(bars):
                rec['rets'][h] = round((bars[e + h]['close'] / entry_px - 1) * 100 - COST_PCT, 2)
                lp = bars[e + h - 1]['close']
                rec.setdefault('ld', {})[h] = bool(lp and (bars[e + h]['close'] / lp - 1) * 100 <= -9.8)
                # 持有期路径最低收盘 (收盘口径, 不含盘中插针)
                lowc = min(bars[e + k]['close'] for k in range(1, h + 1))
                rec.setdefault('path', {})[h] = round((lowc / entry_px - 1) * 100 - COST_PCT, 2)
            else:
                rec['rets'][h] = None
        out.append(rec)

    for date, zrows in rows_by_date.items():
        for meta in zrows:
            code = meta['code']
            bars = klines.get(code)
            if not bars:
                continue
            idx = {b['day']: k for k, b in enumerate(bars)}
            if date not in idx:
                continue
            i = idx[date]
            if not is_zt_bar(bars, i):
                meta['bad_close'] = True
                continue
            if i + 1 >= len(bars):
                continue
            meta['consec'] = consec_boards(bars, i)
            meta['strict1'] = not any(is_zt_bar(bars, i - k) for k in range(1, 6) if i - k >= 0)
            if i + 6 < len(bars) and ex_div_in_window(bars, i - 1, i + 6):
                meta['ex_div'] = True
                continue

            # ---- A. 一板 / 二板: D+1 开盘买 & D+1 回踩买 ----
            modes = []
            if meta['consec'] == 1:
                modes.append(('yiban', '一板'))
            elif meta['consec'] == 2:
                modes.append(('erban', '二板'))
            elif meta['consec'] >= 3:
                modes.append(('gaoban', '高位板'))
            for mkey, mname in modes:
                # A1 开盘买
                lu1 = limit_price(bars[i]['close'])
                px = bars[i + 1]['open']
                if px >= lu1 - LIMIT_UP_TOL:
                    meta.setdefault('nofill_open', 0)
                    meta['nofill_open'] += 1
                else:
                    add(mkey, 'open', meta, bars, i, i + 1, px)
                # A2 回踩 -3% / -5% 限价买 (D+1 当日)
                for dev, dname in ((0.03, 'pull3'), (0.05, 'pull5')):
                    level = bars[i]['close'] * (1 - dev)
                    if level >= lu1 - LIMIT_UP_TOL:
                        continue
                    b1 = bars[i + 1]
                    if b1['open'] <= level:
                        add(mkey, dname, meta, bars, i, i + 1, b1['open'], 'open<=level')
                    elif b1['low'] <= level:
                        add(mkey, dname, meta, bars, i, i + 1, level, 'low<=level')

            # ---- C. 低吸: 涨停后 D+1~D+3 首次回踩 MA5 ----
            for k in (1, 2, 3):
                e = i + k
                if e >= len(bars):
                    break
                pct_e = bar_pct(bars, e)
                if pct_e is None or pct_e >= ZT_PCT or pct_e <= -9.5:
                    continue
                if is_one_word(bars, e):
                    continue
                m5 = ma(bars, e, 5)
                if m5 is None:
                    continue
                b = bars[e]
                if b['low'] > m5 + 1e-9:
                    continue
                if (code, b['day']) in dixi_seen:      # 同票同入场日只计一次
                    break
                dixi_seen.add((code, b['day']))
                px = b['open'] if b['open'] <= m5 else m5
                add('dixi', 'ma5', meta, bars, i, e, px, f'k={k}')
                break
    return out


# ============================================================
# 7. 统计
# ============================================================
def _pctl(s, q):
    n = len(s)
    if not n:
        return None
    if n == 1:
        return s[0]
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def agg(rows, h):
    rets = [r['rets'][h] for r in rows if r.get('rets', {}).get(h) is not None]
    n = len(rets)
    if not n:
        return {'n': 0}
    s = sorted(rets)
    lds = [r['ld'][h] for r in rows if r.get('ld', {}).get(h) is not None]
    paths = [r['path'][h] for r in rows if r.get('path', {}).get(h) is not None]
    return {
        'n': n,
        'win': round(sum(1 for x in rets if x > 0) / n * 100, 1),
        'loss': round(sum(1 for x in rets if x <= 0) / n * 100, 1),
        'mean': round(sum(rets) / n, 2),
        'median': round(_pctl(s, 0.5), 2),
        'p10': round(_pctl(s, 0.10), 2),
        'dd7': round(sum(1 for x in rets if x <= -7) / n * 100, 1),
        'dd7p': round(sum(1 for x in paths if x <= -7) / len(paths) * 100, 1) if paths else None,
        'ld': round(sum(1 for x in lds if x) / len(lds) * 100, 1) if lds else None,
        'avg_win': round(sum(x for x in rets if x > 0) / max(1, sum(1 for x in rets if x > 0)), 2),
        'avg_loss': round(sum(x for x in rets if x <= 0) / max(1, sum(1 for x in rets if x <= 0)), 2),
    }


def kpi(rows):
    return {h: agg(rows, h) for h in range(1, 6)}


def mdd_of(rows, h):
    """按入场日等权净值 (不复利加仓, 同日多票等权) 的最大回撤 %.
    仅作风险量级参考: 未建模资金上限/仓位闸门."""
    by_day = {}
    for r in rows:
        v = r.get('rets', {}).get(h)
        if v is None:
            continue
        by_day.setdefault(r['entry_date'], []).append(v)
    if not by_day:
        return None
    eq, peak, mdd = 1.0, 1.0, 0.0
    for d in sorted(by_day):
        vals = by_day[d]
        eq *= (1 + (sum(vals) / len(vals)) / 100.0)
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    return round(mdd * 100, 1)


def md_table(rows_map, title):
    """rows_map: [(label, rows)] → 逐持有期 n/胜率/均值 一行一 mode."""
    lines = [f'### {title}', '',
             '| 模式 | 持有 | n | 胜率% | 均值% | 中位% | P10% | 亏损概率% | 跌7%(收盘)% | 跌7%(路径)% | 跌停% |',
             '|---|---|---|---|---|---|---|---|---|---|---|']
    for label, rows in rows_map:
        k = kpi(rows)
        for h in range(1, 6):
            a = k[h]
            if not a.get('n'):
                continue
            flag = '' if a['n'] >= MIN_N else ' ⚠️样本不足'
            lines.append(f"| {label} | {h}日 | {a['n']}{flag} | {a['win']} | {a['mean']} | "
                         f"{a['median']} | {a['p10']} | {a['loss']} | {a['dd7']} | "
                         f"{a['dd7p'] if a['dd7p'] is not None else '-'} | "
                         f"{a['ld'] if a['ld'] is not None else '-'} |")
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default=None)
    ap.add_argument('--end', default='20261218')
    ap.add_argument('--days', type=int, default=250)
    ap.add_argument('--json', default='backtest_out/entry_mode_20261220.json')
    ap.add_argument('--force-zt', action='store_true')
    ap.add_argument('--force-kline', action='store_true')
    args = ap.parse_args()

    end_iso = _iso(args.end)
    cal = fetch_calendar(end_iso)
    if not cal:
        print('❌ 交易日历取不到')
        return 2
    if args.start:
        days = [d for d in cal if d >= _iso(args.start)]
    else:
        days = cal[-args.days:]
    print(f'📅 信号日 {len(days)} 个: {days[0]} ~ {days[-1]}')

    # --- 涨停池 ---
    global rows_by_date
    rows_by_date, miss = {}, []
    for n, d in enumerate(days, 1):
        z = fetch_zt_day(_ymd(d), force=args.force_zt)
        if z is None:
            miss.append(d)
            continue
        parsed = [p for p in (parse_zt_row(r) for r in z) if p]
        rows_by_date[d] = parsed
        if n % 25 == 0 or n == len(days):
            print(f'  池 {n}/{len(days)}  当日 {len(parsed)} 只  缺 {len(miss)} 日')
        _gap()
    print(f'📊 涨停池合计 {sum(len(v) for v in rows_by_date.values())} 行, 缺 {len(miss)} 日')
    if miss:
        print(f'   缺数日: {miss[:10]}{"..." if len(miss) > 10 else ""}')

    # --- K 线 ---
    codes = sorted({m['code'] for v in rows_by_date.values() for m in v})
    print(f'📈 待取 K 线 {len(codes)} 只')
    klines, kmiss = {}, []

    def _one(c):
        try:
            return c, fetch_kline(c, force=args.force_kline)
        except Exception:
            return c, None

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as ex:
        for n, (c, bars) in enumerate(ex.map(_one, codes), 1):
            if bars:
                klines[c] = [b for b in bars if b['day'] <= end_iso]
            else:
                kmiss.append(c)
            if n % 300 == 0:
                print(f'  K 线 {n}/{len(codes)}  用时 {time.time() - t0:.0f}s')
    print(f'   K 线完成 {len(klines)}/{len(codes)}, 失败 {len(kmiss)}, 用时 {time.time() - t0:.0f}s')

    # --- 信号 ---
    split_idx = len(days) // 2
    trades = build_signals(days, klines, split_idx, 'all')
    print(f'🧾 成交记录 {len(trades)} 条')

    # --- 基准: 沪深300 同时间窗 ---
    bench = {}
    try:
        ib = fetch_kline('sh000300') or []
        imap = {b['day']: k for k, b in enumerate(ib)}
        for r in trades:
            k = imap.get(r['entry_date'])
            if k is None:
                continue
            for h in range(1, 6):
                if k + h < len(ib):
                    r.setdefault('bench', {})[h] = round(
                        (ib[k + h]['close'] / ib[k]['open'] - 1) * 100, 2)
        print(f'   沪深300 对齐 {sum(1 for r in trades if r.get("bench"))} 条')
    except Exception as e:                      # noqa: BLE001
        print(f'   ⚠️ 基准取数失败: {e}')

    # --- 统计 ---
    def sel(mode, sub, rows=None):
        src = trades if rows is None else rows
        return [r for r in src if r['mode'] == mode and r['sub'] == sub]

    groups = [
        ('一板 · D+1开盘买', sel('yiban', 'open'), 'yiban', 'open'),
        ('一板 · D+1回踩3%买', sel('yiban', 'pull3'), 'yiban', 'pull3'),
        ('一板 · D+1回踩5%买', sel('yiban', 'pull5'), 'yiban', 'pull5'),
        ('二板 · D+1开盘买', sel('erban', 'open'), 'erban', 'open'),
        ('二板 · D+1回踩3%买', sel('erban', 'pull3'), 'erban', 'pull3'),
        ('二板 · D+1回踩5%买', sel('erban', 'pull5'), 'erban', 'pull5'),
        ('高位板(≥3) · D+1开盘买', sel('gaoban', 'open'), 'gaoban', 'open'),
        ('低吸 · D+1~3回踩MA5', sel('dixi', 'ma5'), 'dixi', 'ma5'),
    ]

    result = {'meta': {'start': days[0], 'end': days[-1], 'days': len(days),
                       'missing_pool_days': miss, 'cost_pct': COST_PCT,
                       'kline_codes': len(klines), 'kline_missing': len(kmiss),
                       'signals': len(trades), 'min_n': MIN_N},
              'groups': {}, 'strata': {}, 'split': {}}

    for label, rows, m, sb in groups:
        result['groups'][label] = {'n': len(rows), 'by_h': kpi(rows)}
        for h in range(1, 6):
            if result['groups'][label]['by_h'][h].get('n'):
                result['groups'][label]['by_h'][h]['mdd'] = mdd_of(rows, h)
        bench_means = {}
        for h in range(1, 6):
            vals = [r['bench'][h] for r in rows if r.get('bench', {}).get(h) is not None]
            bench_means[h] = round(sum(vals) / len(vals), 2) if vals else None
        result['groups'][label]['bench'] = bench_means
        # 分年 / 前后半段
        result['split'][label] = {
            'half1': kpi([r for r in rows if r['half'] == 0]),
            'half2': kpi([r for r in rows if r['half'] == 1]),
            'y2025': kpi([r for r in rows if r['year'] == '2025']),
            'y2026': kpi([r for r in rows if r['year'] == '2026']),
        }

    # --- 分层: 对三种主模式 x 5 个维度 ---
    def bucket(row, dim):
        if dim == 'fbt':
            v = row['fbt_min']
            if v is None:
                return '未知'
            if v <= 10 * 60:
                return '封板<=10:00'
            if v <= 11 * 60 + 30:
                return '10:00~11:30'
            if v <= 14 * 60:
                return '13:00~14:00'
            return '14:00后'
        if dim == 'hs':
            v = row['hs']
            if v is None:
                return '未知'
            if v < 5:
                return '换手<5%'
            if v < 10:
                return '5~10%'
            if v < 20:
                return '10~20%'
            return '>=20%'
        if dim == 'ltsz':
            v = row['ltsz']
            if not v:
                return '未知'
            y = v / 1e8
            if y < 30:
                return '<30亿'
            if y < 100:
                return '30~100亿'
            if y < 300:
                return '100~300亿'
            return '>=300亿'
        if dim == 'consec':
            c = row['consec']
            if c == 1:
                return '1板'
            if c == 2:
                return '2板'
            if c == 3:
                return '3板'
            return '>=4板'
        if dim == 'zbc':
            return '炸板过' if row['zbc'] else '未炸板'
        if dim == 'gap':
            v = row.get('gap')
            if v is None:
                return '未知'
            if v < 0:
                return '低开<0'
            if v <= 3:
                return '0~3%'
            if v < 7:
                return '3~7%'
            return '>=7%'
        if dim == 'strict1':
            return '5日内无涨停' if row.get('strict1') else '5日内有涨停'
        return '?'

    DIMS = [('fbt', '封板时间'), ('hs', '换手率'), ('ltsz', '流通市值'),
            ('consec', '连板高度'), ('zbc', '是否炸板'), ('gap', '竞价gap'),
            ('strict1', '一板纯度')]
    main_modes = [('一板·开盘', 'yiban', 'open'), ('二板·开盘', 'erban', 'open'),
                  ('二板·回踩3%', 'erban', 'pull3'), ('低吸·MA5', 'dixi', 'ma5')]
    for mlabel, m, sb in main_modes:
        base = sel(m, sb)
        for dim, dname in DIMS:
            if dim == 'strict1' and m != 'yiban':
                continue
            src = base
            if dim == 'consec' and m in ('yiban', 'erban', 'gaoban'):
                # 连板高度要跨 1/2/高位板 一起看
                src = [r for r in trades if r['sub'] == sb and r['mode'] in
                       ('yiban', 'erban', 'gaoban')]
            key = f'{mlabel}|{dname}'
            buckets = {}
            for r in src:
                buckets.setdefault(bucket(r, dim), []).append(r)
            result['strata'][key] = {}
            for b, rs in buckets.items():
                result['strata'][key][b] = {'n': len(rs),
                                            'h1': agg(rs, 1), 'h3': agg(rs, 3), 'h5': agg(rs, 5)}

    # --- 输出 markdown 到 stdout ---
    lines = ['## 主表 (n/胜率/均值)', '']
    lines += md_table([(l, r) for l, r, _, _ in groups], '三种入场 × 1~5 日')
    print('\n'.join(lines))

    out = os.path.join(_ROOT, args.json)
    _write_json(out, result)
    print(f'\n💾 {out}')

    # 逐笔明细 (中间产物, 供二次切片/复核)
    dump = os.path.join(CACHE, 'trades.jsonl')
    with open(dump, 'w', encoding='utf-8') as f:
        for r in trades:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    print(f'💾 {dump}  ({len(trades)} 行)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
