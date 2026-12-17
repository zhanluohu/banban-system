#!/usr/bin/env python3
"""埋伏形态验证（唯一目的：回答「提前 1~3 天埋伏、持有 3~10 天、吃 3~30 点」是否成立）

只读分析脚本，不参与 run_all.py / backtest.py 生产链路，不改任何生产代码。
数据源：新浪（日 K 未复权 + qfq.js 前复权因子），东财/腾讯在本环境被封。

用法:
  python3 tools/ambush_backtest.py --fetch    # 拉全主板日K + 前复权因子到 .cache/ambush/
  python3 tools/ambush_backtest.py --run      # 统计 -> .cache/ambush/result.json + tables.md
  python3 tools/ambush_backtest.py --report   # 仅用缓存重出表格

口径（写进报告顶部）:
  - 买入价 = D 日收盘价（前复权），卖出席位 = D+3/D+5/D+10 收盘（前复权）
  - 成本 = 双边 0.3%（卖出收益直接减 0.003）
  - 剔除：非主板（300/301/688/8/4 开头）、ST/退市名、上市不足 120 个交易日、
          D 日无量（停牌）、D 日收盘涨停（买不进）
"""
import os, sys, json, time, re, math, argparse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
CACHE = os.path.join(_ROOT, '.cache', 'ambush')
RAW = os.path.join(CACHE, 'raw')
os.makedirs(RAW, exist_ok=True)

COST = 0.003           # 双边成本
MIN_BARS = 120         # 上市不足 120 交易日剔除
HOLD_MAX = 10          # 观察窗口 D+1..D+10
D_START = '2021-01-04'  # 信号日起点（统一窗口，避免个股数据长度差异造成年份偏斜）
HALF_DATE = '2024-01-01'  # 前后半段切分
UA = {'User-Agent': 'Mozilla/5.0'}


# ============================================================
# 1. 抓取
# ============================================================
def _get(url, timeout=15):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', errors='ignore')


def is_mainboard(code):
    return code[:3] in ('600', '601', '603', '605', '000', '001', '002', '003')


def fetch_universe():
    out, page = {}, 1
    while True:
        url = ('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/'
               'Market_Center.getHQNodeData?page=%d&num=100&sort=symbol&asc=1&node=hs_a' % page)
        try:
            arr = json.loads(_get(url))
        except Exception:
            break
        if not arr:
            break
        for it in arr:
            code, name, sym = it.get('code', ''), it.get('name', ''), it.get('symbol', '')
            if not is_mainboard(code):
                continue
            if 'ST' in name.upper() or '退' in name:
                continue
            out[sym] = {'code': code, 'name': name, 'symbol': sym}
        if len(arr) < 100:
            break
        page += 1
    return out


def fetch_one(sym):
    cp = os.path.join(RAW, sym + '.json')
    if os.path.exists(cp):
        try:
            with open(cp) as f:
                d = json.load(f)
            if len(d.get('bars') or []) >= 60:
                return sym, d
        except Exception:
            pass
    rec = {'bars': [], 'qfq': []}
    try:
        u = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
             'CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=1500' % sym)
        rec['bars'] = json.loads(_get(u))
    except Exception:
        pass
    try:
        s = _get('https://finance.sina.com.cn/realstock/company/%s/qfq.js' % sym)
        s = s[s.index('{'):s.rindex('}') + 1]
        rec['qfq'] = json.loads(s).get('data', [])
    except Exception:
        pass
    try:
        with open(cp, 'w') as f:
            json.dump(rec, f)
    except Exception:
        pass
    return sym, rec


def do_fetch(workers=8):
    uni_p = os.path.join(CACHE, 'universe.json')
    if os.path.exists(uni_p):
        with open(uni_p) as f:
            uni = json.load(f)
    else:
        uni = fetch_universe()
        with open(uni_p, 'w') as f:
            json.dump(uni, f)
    syms = sorted(uni)
    print('主板非ST 代码数: %d' % len(syms), flush=True)
    t0, ok = time.time(), 0
    with ThreadPoolExecutor(workers) as ex:
        for i, (_sym, rec) in enumerate(ex.map(fetch_one, syms), 1):
            if len(rec.get('bars') or []) >= MIN_BARS:
                ok += 1
            if i % 200 == 0:
                print('  %d/%d ok=%d %.0fs' % (i, len(syms), ok, time.time() - t0), flush=True)
    print('抓取完成 ok=%d/%d 用时 %.0fs' % (ok, len(syms), time.time() - t0), flush=True)


# ============================================================
# 2. 装载面板
# ============================================================
def load_stock(sym):
    with open(os.path.join(RAW, sym + '.json')) as f:
        rec = json.load(f)
    bars = rec.get('bars') or []
    if len(bars) < MIN_BARS + HOLD_MAX + 61:
        return None
    days = np.array([b['day'] for b in bars])
    o = np.array([float(b['open']) for b in bars], dtype=np.float64)
    h = np.array([float(b['high']) for b in bars], dtype=np.float64)
    l = np.array([float(b['low']) for b in bars], dtype=np.float64)
    c = np.array([float(b['close']) for b in bars], dtype=np.float64)
    v = np.array([float(b['volume']) for b in bars], dtype=np.float64)
    if (h <= 0).any() or (c <= 0).any():
        return None
    # 前复权：新浪 qfq.js 的 f = hfq(最新)/hfq(t)，故 前复权价 = 未复权价 / f
    # （用除法而非乘法：已用 600519 除权日验证，除法可消掉除权缺口）
    q = rec.get('qfq') or []
    if q:
        qd = [x['d'] for x in q]
        qf = [float(x['f']) for x in q]
        order = np.argsort(qd)
        qd = np.array([qd[k] for k in order])
        qf = np.array([qf[k] for k in order])
        idx = np.searchsorted(qd, days, side='right') - 1
        idx = np.clip(idx, 0, len(qf) - 1)
        f = 1.0 / qf[idx]
    else:
        f = np.ones(len(days))
    adj_c = c * f
    # 数据质量闸门：主板非 ST 除权调整后单日涨跌幅不可能超过 ±11%（新股首日除外，
    # 已在 MIN_BARS 前 120 根内排除）。超出即前复权因子异常，整只剔除。
    ar = np.full(len(adj_c), np.nan)
    ar[1:] = adj_c[1:] / adj_c[:-1] - 1
    dirty = bool(np.nanmax(np.abs(ar[MIN_BARS:])) > 0.115) if len(ar) > MIN_BARS else True
    return {'sym': sym, 'days': days, 'o': o * f, 'h': h * f, 'l': l * f, 'c': adj_c,
            'v': v, 'raw_c': c, 'dirty': dirty}


def _roll(a, w, fn):
    """简单滚动（窗口 w，含当日）"""
    out = np.full(len(a), np.nan)
    if len(a) < w:
        return out
    if fn == 'mean':
        cs = np.cumsum(np.insert(a, 0, 0.0))
        out[w - 1:] = (cs[w:] - cs[:-w]) / w
    else:
        sw = np.lib.stride_tricks.sliding_window_view(a, w)
        out[w - 1:] = sw.max(axis=1) if fn == 'max' else sw.min(axis=1)
    return out


def _fwd_max(a, w):
    """前向窗口最大值：out[i] = max(a[i+1..i+w])，尾部不足填 nan"""
    n = len(a)
    out = np.full(n, np.nan)
    if n <= w:
        return out
    res = np.full(n - w, -np.inf)
    for k in range(1, w + 1):
        res = np.maximum(res, a[k:n - w + k])
    out[:n - w] = res
    return out


def _fwd_min(a, w):
    n = len(a)
    out = np.full(n, np.nan)
    if n <= w:
        return out
    res = np.full(n - w, np.inf)
    for k in range(1, w + 1):
        res = np.minimum(res, a[k:n - w + k])
    out[:n - w] = res
    return out


def build(d):
    """单只股票 -> 逐日指标数组（全部前复权）"""
    c, h, l, v, raw_c = d['c'], d['h'], d['l'], d['v'], d['raw_c']
    n = len(c)
    adj_ret = np.full(n, np.nan)
    adj_ret[1:] = c[1:] / c[:-1] - 1
    out = {
        'n': n,
        'c': c, 'h': h, 'l': l, 'v': v,
        'adj_ret': adj_ret,
        'ma5': _roll(c, 5, 'mean'), 'ma10': _roll(c, 10, 'mean'),
        'ma20': _roll(c, 20, 'mean'), 'ma60': _roll(c, 60, 'mean'),
        'vma20_prev': np.concatenate(([np.nan], _roll(v, 20, 'mean')[:-1])),  # 不含当日
        'hi10': _fwd_max(h, HOLD_MAX),
        'hi5': _fwd_max(h, 5),
        'lo5': _fwd_min(l, 5),
        'lo10': _fwd_min(l, HOLD_MAX),
        'c1': np.concatenate(([np.nan], c[:-1])),
    }
    for k in (3, 5, 10):
        fk = np.full(n, np.nan)
        fk[:n - k] = c[k:]
        out['c%d' % k] = fk
    # 涨停 / 跌停（主板 10%，用前复权涨幅判断，避免除权日价格断层）
    out['limit_up'] = adj_ret >= 0.095
    out['limit_dn'] = adj_ret <= -0.095
    return out


# ============================================================
# 3. 样本构造 + 统计
# ============================================================
FIELDS = ['date_idx', 'year', 'ret3', 'ret5', 'ret10', 'touch3', 'touch10', 'touch30',
          'touch3w5', 'mae5', 'mae10', 'drop7', 'limitdn5', 'close5', 'close10']


def run_all():
    uni_p = os.path.join(CACHE, 'universe.json')
    with open(uni_p) as f:
        uni = json.load(f)
    syms = sorted(uni)
    all_days = set()
    panels = []
    for i, s in enumerate(syms, 1):
        try:
            d = load_stock(s)
        except Exception:
            d = None
        if d is None:
            continue
        d['name'] = uni[s]['name']
        d['code'] = uni[s]['code']
        panels.append(d)
        all_days.update(d['days'].tolist())
        if i % 400 == 0:
            print('  load %d/%d' % (i, len(syms)), flush=True)
    cal = sorted(all_days)
    cal_arr = np.array(cal)
    print('股票 %d 只，交易日 %d 个 %s ~ %s' % (len(panels), len(cal), cal[0], cal[-1]), flush=True)
    d_start_idx = int(np.searchsorted(cal_arr, D_START))
    mid_idx = int(np.searchsorted(cal_arr, HALF_DATE))

    store = {k: [] for k in FIELDS}
    pat = {p: [] for p in ('P1', 'P2', 'P2L', 'P3', 'P4', 'P5')}
    n_base, n_dirty, dirty_syms = 0, 0, []
    for pi, d in enumerate(panels, 1):
        if d.get('dirty'):
            n_dirty += 1
            dirty_syms.append(d['sym'])
            continue
        b = build(d)
        n = b['n']
        idx = np.arange(n)
        ok = (idx >= MIN_BARS - 1) & (idx <= n - HOLD_MAX - 1)
        ok &= ~np.isnan(b['hi10']) & ~np.isnan(b['lo10'])
        ok &= (b['v'] > 0) & ~b['limit_up']          # 停牌 / 涨停收盘 剔除
        ok &= ~np.isnan(b['ma60'])
        di = np.searchsorted(cal_arr, d['days']).astype(np.int32)
        ok &= di >= d_start_idx
        sel = np.where(ok)[0]
        if not len(sel):
            continue
        entry = b['c'][sel]
        ld_cs = np.concatenate(([0], np.cumsum(b['limit_dn'].astype(np.int32))))
        rec = {
            'date_idx': di[sel],
            'year': np.array([int(cal[k][:4]) for k in di[sel]], dtype=np.int16),
            'ret3': b['c3'][sel] / entry - 1 - COST,
            'ret5': b['c5'][sel] / entry - 1 - COST,
            'ret10': b['c10'][sel] / entry - 1 - COST,
            'touch3': (b['hi10'][sel] / entry - 1 >= 0.03).astype(np.int8),
            'touch10': (b['hi10'][sel] / entry - 1 >= 0.10).astype(np.int8),
            'touch30': (b['hi10'][sel] / entry - 1 >= 0.30).astype(np.int8),
            'touch3w5': (b['hi5'][sel] / entry - 1 >= 0.03).astype(np.int8),
            'mae5': b['lo5'][sel] / entry - 1,
            'mae10': b['lo10'][sel] / entry - 1,
            'drop7': (b['lo5'][sel] / entry - 1 <= -0.07).astype(np.int8),
            'limitdn5': ((ld_cs[sel + 6] - ld_cs[sel + 1]) > 0).astype(np.int8),
            'close5': b['c5'][sel] / entry - 1,
            'close10': b['c10'][sel] / entry - 1,
        }
        for k in FIELDS:
            store[k].append(rec[k])

        # ---- 形态（每条独立，不做参数搜索） ----
        c, v, ma5, ma10, ma20, ma60 = b['c'], b['v'], b['ma5'], b['ma10'], b['ma20'], b['ma60']
        vma = b['vma20_prev']
        pct1 = np.full(n, np.nan)
        pct1[1:] = c[1:] / c[:-1] - 1
        # P1 缩量回踩 MA20：收盘在 MA20 上方 0~2%，量能 < 20 日均量 0.8 倍
        p1 = (c >= ma20) & (c <= ma20 * 1.02) & (v < 0.8 * vma)
        # P2 底部放量启动：20 日新低后「首次」放量（量 > 20 日均量 2 倍）且当日涨幅 ≥3%
        low20 = _roll(b['l'], 20, 'min')
        is_new_low = np.zeros(n, dtype=bool)
        is_new_low[19:] = b['l'][19:] <= low20[19:] + 1e-9
        last_low = np.maximum.accumulate(np.where(is_new_low, np.arange(n), -1))
        surge = (v > 2.0 * vma) & ~np.isnan(vma)
        cs_surge = np.concatenate(([0], np.cumsum(surge.astype(np.int32))))
        ipos = np.arange(n)
        first_surge = (cs_surge[ipos] - cs_surge[np.clip(last_low + 1, 0, n)]) == 0
        age = ipos - last_low
        base_p2 = (v > 2.0 * vma) & (pct1 >= 0.03) & (age >= 1) & (age <= 5)
        p2 = base_p2 & first_surge          # 严格：新低后首次放量
        p2l = base_p2                        # 宽松：不校验「首次」（仅作稳健性对照）
        # P3 平台突破：收盘 > 前 60 日最高价，量 > 20 日均量 1.5 倍
        hi60_prev = np.concatenate(([np.nan], _roll(b['h'], 60, 'max')[:-1]))
        p3 = (c > hi60_prev) & (v > 1.5 * vma)
        # P4 均线多头回踩：MA5>MA20>MA60，收盘回踩 MA10 ±1%
        p4 = (ma5 > ma20) & (ma20 > ma60) & (np.abs(c / ma10 - 1) <= 0.01)
        # P5 强势回调：20 日涨幅 >20%，收盘落在 MA20 ±2%，且低于近 5 日最高收盘（确有回调）
        hi5_prev = np.concatenate(([np.nan], _roll(c, 5, 'max')[:-1]))
        g20 = np.full(n, np.nan)
        g20[20:] = c[20:] / c[:-20] - 1
        p5 = (g20 > 0.20) & (np.abs(c / ma20 - 1) <= 0.02) & (c < hi5_prev)
        # 形态命中记录的是「全局基线序号」= 本股样本起点 + 股内位置
        g_off = n_base
        mm = np.zeros(n, dtype=bool)
        mm[sel] = True
        for name, m in (('P1', p1), ('P2', p2), ('P2L', p2l), ('P3', p3), ('P4', p4), ('P5', p5)):
            # 股内下标 -> 全局下标：sel 中第 j 个样本的全局序号是 g_off+j
            rank = np.searchsorted(sel, np.where(m & mm)[0])
            pat[name].append((rank + g_off).astype(np.int64))
        n_base += len(sel)

    base = {k: np.concatenate(store[k]) for k in FIELDS}
    for p in pat:
        pat[p] = np.concatenate(pat[p]) if pat[p] else np.array([], dtype=np.int64)
    print('基线样本 %d（剔除因子异常股票 %d 只）；各形态命中 %s'
          % (n_base, n_dirty, {p: len(pat[p]) for p in pat}), flush=True)

    meta = {'cal': [cal[0], cal[-1]], 'n_days': len(cal), 'n_stocks': len(panels) - n_dirty,
            'n_dirty': n_dirty, 'n_base': n_base, 'd_start': cal[d_start_idx],
            'mid_idx': mid_idx, 'dirty_syms': dirty_syms,
            'n_patterns': {p: len(pat[p]) for p in pat}}
    arrs = {'base_' + k: base[k] for k in FIELDS}
    for p in pat:
        for k in FIELDS:
            arrs['%s_%s' % (p, k)] = base[k][pat[p]]
    np.savez_compressed(os.path.join(CACHE, 'result.npz'), **arrs)
    with open(os.path.join(CACHE, 'meta.json'), 'w') as f:
        json.dump(meta, f, ensure_ascii=False)
    print('result.npz 写入完成 %s' % meta['n_patterns'], flush=True)


# ============================================================
# 4. 统计与表格
# ============================================================
def stats(rec):
    n = len(rec['ret5'])
    if n == 0:
        return {'n': 0}
    r5 = rec['ret5']
    win = r5 > 0
    pos, neg = r5[win], r5[~win]
    return {
        'n': int(n),
        'touch3': float(rec['touch3'].mean()),
        'touch10': float(rec['touch10'].mean()),
        'touch30': float(rec['touch30'].mean()),
        'mean3': float(rec['ret3'].mean()), 'med3': float(np.median(rec['ret3'])),
        'win3': float((rec['ret3'] > 0).mean()),
        'mean5': float(r5.mean()), 'med5': float(np.median(r5)),
        'win5': float(win.mean()), 'p10_5': float(np.percentile(r5, 10)),
        'pl5': float(pos.mean() / abs(neg.mean())) if len(pos) and len(neg) else float('nan'),
        'mean10': float(rec['ret10'].mean()), 'med10': float(np.median(rec['ret10'])),
        'win10': float((rec['ret10'] > 0).mean()), 'p10_10': float(np.percentile(rec['ret10'], 10)),
        'mae5_med': float(np.median(rec['mae5'])), 'mae5_p10': float(np.percentile(rec['mae5'], 10)),
        'mae10_med': float(np.median(rec['mae10'])), 'mae10_p10': float(np.percentile(rec['mae10'], 10)),
        'drop7': float(rec['drop7'].mean()), 'limitdn5': float(rec['limitdn5'].mean()),
        # 摸到 +3% 但 D+5 / D+10 收盘没拿到 +3%
        'touch3_fade5': float((rec['close5'][rec['touch3'] == 1] < 0.03).mean()) if rec['touch3'].sum() else float('nan'),
        'touch3_fade10': float((rec['close10'][rec['touch3'] == 1] < 0.03).mean()) if rec['touch3'].sum() else float('nan'),
        'touch3_neg5': float((rec['close5'][rec['touch3'] == 1] <= 0).mean()) if rec['touch3'].sum() else float('nan'),
    }


def pct(x, d=2):
    return '—' if x is None or (isinstance(x, float) and math.isnan(x)) else ('%.*f%%' % (d, x * 100))


def pp(x, d=2):
    return '—' if x is None or (isinstance(x, float) and math.isnan(x)) else ('%+.*f%%' % (d, x * 100))


def num(x, d=2):
    return '—' if x is None or (isinstance(x, float) and math.isnan(x)) else ('%.*f' % (d, x))


def build_tables():
    with open(os.path.join(CACHE, 'meta.json')) as f:
        meta = json.load(f)
    z = np.load(os.path.join(CACHE, 'result.npz'))
    base = {k: z['base_' + k] for k in FIELDS}
    pats = {p: {k: z['%s_%s' % (p, k)] for k in FIELDS} for p in meta['n_patterns']}
    mid = int(meta['mid_idx'])
    L = []
    L.append('数据窗口 %s ~ %s（信号日起点 %s），%d 个交易日，%d 只股票，基线样本 %d；'
             '前复权因子异常剔除 %d 只'
             % (meta['cal'][0], meta['cal'][1], meta['d_start'], meta['n_days'],
                meta['n_stocks'], meta['n_base'], meta['n_dirty']))
    L.append('')

    # 主表
    L.append('### 主表（A 触及 / B 实现 / C 风险，全部扣 0.3% 成本）')
    L.append('')
    L.append('| 形态 | n | 触及+3% | 触及+10% | 触及+30% | D+3均值 | D+5均值 | D+5中位 | D+5胜率 | D+5 P10 | D+10均值 | D+10胜率 | 盈亏比(D+5) | MAE5中位 | MAE5 P10 | 5日跌7% | 5日跌停 |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    rows = [('基线(全主板随机)', stats(base))] + [(p, stats(pats[p])) for p in sorted(pats)]
    for name, s in rows:
        if s['n'] == 0:
            L.append('| %s | 0 | — | — | — | — | — | — | — | — | — | — | — | — | — | — | — |' % name)
            continue
        L.append('| %s | %d | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
            name, s['n'], pct(s['touch3']), pct(s['touch10']), pct(s['touch30']),
            pp(s['mean3']), pp(s['mean5']), pp(s['med5']), pct(s['win5']), pp(s['p10_5']),
            pp(s['mean10']), pct(s['win10']), num(s['pl5']), pp(s['mae5_med']), pp(s['mae5_p10']),
            pct(s['drop7']), pct(s['limitdn5'])))
    L.append('')

    # 回落
    L.append('### 摸到 +3% 之后没拿到（分母 = 触及 +3% 的样本）')
    L.append('')
    L.append('| 形态 | 触及+3%样本 | D+5 收盘 <+3% | D+10 收盘 <+3% | D+5 收盘 ≤0 |')
    L.append('|---|---:|---:|---:|---:|')
    for name, s in rows:
        if s['n'] == 0:
            continue
        L.append('| %s | %d | %s | %s | %s |' % (
            name, int(pats[name if name.startswith('P') else '__base__']['touch3'].sum())
            if name.startswith('P') else int(base['touch3'].sum()),
            pct(s['touch3_fade5']), pct(s['touch3_fade10']), pct(s['touch3_neg5'])))
    L.append('')

    # 自然年
    L.append('### 自然年分段（D+5 收盘卖出，扣成本）')
    L.append('')
    years = sorted(set(base['year'].tolist()))
    L.append('| 形态 | 年份 | n | 触及+3% | D+5均值 | D+5胜率 | 5日跌7% |')
    L.append('|---|---|---:|---:|---:|---:|---:|')
    for name, rec in [('基线', base)] + [(p, pats[p]) for p in sorted(pats)]:
        for y in years:
            m = rec['year'] == y
            if m.sum() == 0:
                continue
            s = stats({k: rec[k][m] for k in FIELDS})
            L.append('| %s | %d | %d | %s | %s | %s | %s |' % (
                name, y, s['n'], pct(s['touch3']), pp(s['mean5']), pct(s['win5']), pct(s['drop7'])))
    L.append('')

    # 前后半段
    L.append('### 前后半段（2021-01~2023-12 / 2024-01~2026-12，切点 date_idx=%d）' % mid)
    L.append('')
    L.append('| 形态 | 段 | n | 触及+3% | D+3均值 | D+5均值 | D+5胜率 | D+10均值 | 5日跌7% |')
    L.append('|---|---|---:|---:|---:|---:|---:|---:|---:|')
    for name, rec in [('基线', base)] + [(p, pats[p]) for p in sorted(pats)]:
        for lab, m in (('前半', rec['date_idx'] <= mid), ('后半', rec['date_idx'] > mid)):
            if m.sum() == 0:
                continue
            s = stats({k: rec[k][m] for k in FIELDS})
            L.append('| %s | %s | %d | %s | %s | %s | %s | %s | %s |' % (
                name, lab, s['n'], pct(s['touch3']), pp(s['mean3']), pp(s['mean5']),
                pct(s['win5']), pp(s['mean10']), pct(s['drop7'])))
    L.append('')

    # 稳健性
    def day_stats(rec):
        u, inv = np.unique(rec['date_idx'], return_inverse=True)
        cnt = np.bincount(inv)
        m = np.bincount(inv, weights=rec['ret5']) / cnt
        se = m.std(ddof=1) / math.sqrt(len(u)) if len(u) > 2 else float('nan')
        return len(u), (m.mean() / se if se and not math.isnan(se) else float('nan'))

    L.append('### 稳健性（D+5 收盘卖出，扣成本）')
    L.append('')
    L.append('| 形态 | 全样本均值 | 剔除2024 | 年份等权 | 剔除Top10日 | 有信号交易日 | 日均信号数 | 日级 t（按日聚合） |')
    L.append('|---|---:|---:|---:|---:|---:|---:|---:|')
    for name, rec in [('基线', base)] + [(p, pats[p]) for p in sorted(pats)]:
        s = stats(rec)
        allm = s['mean5']
        ex24 = rec['year'] != 2024
        ex24m = float(rec['ret5'][ex24].mean()) if ex24.sum() else float('nan')
        ym = [rec['ret5'][rec['year'] == y].mean() for y in sorted(set(rec['year'].tolist()))]
        ymean = float(np.mean(ym)) if ym else float('nan')
        nd, t = day_stats(rec)
        u, inv = np.unique(rec['date_idx'], return_inverse=True)
        ssum = np.bincount(inv, weights=rec['ret5'])
        top = np.argsort(-ssum)[:10]
        ex10 = float(rec['ret5'][~np.isin(inv, top)].mean())
        L.append('| %s | %s | %s | %s | %s | %d | %.1f | %s |' % (
            name, pp(allm), pp(ex24m), pp(ymean), pp(ex10), nd, len(rec['ret5']) / nd, num(t)))
    L.append('')

    L.append('> 剔除Top10日 = 去掉收益合计最大的 10 个信号日的全部样本后重算均值；基线/负期望形态该列无意义可忽略。')
    L.append('')

    # 辅助：+3% 止盈
    def tp_stat(rec, w):
        touch = rec['touch3w5'] if w == 5 else rec['touch3']
        r = np.where(touch == 1, 0.03 - COST, rec['ret10'])
        return len(r), float(touch.mean()), float(r.mean()), float((r > 0).mean())

    L.append('### 辅助：若「摸到 +3% 就止盈」（未触发则 D+10 收盘卖，扣成本）')
    L.append('')
    L.append('| 形态 | 5 日窗口触发 | 5 日窗口期望 | 5 日窗口胜率 | 10 日窗口触发 | 10 日窗口期望 | 10 日窗口胜率 |')
    L.append('|---|---:|---:|---:|---:|---:|---:|')
    for name, rec in [('基线', base)] + [(p, pats[p]) for p in sorted(pats)]:
        _n5, t5, m5, w5 = tp_stat(rec, 5)
        _n10, t10, m10, w10 = tp_stat(rec, 10)
        L.append('| %s | %s | %s | %s | %s | %s | %s |' % (
            name, pct(t5), pp(m5), pct(w5), pct(t10), pp(m10), pct(w10)))
    L.append('')

    # 判定
    L.append('### 判定：是否同时满足「触及+3% ≥50%」与「D+5 期望 > 0」')
    L.append('')
    L.append('| 形态 | 触及+3% ≥50% | D+5 期望>0 | 双条件 |')
    L.append('|---|---|---|---|')
    for p in sorted(pats):
        s = stats(pats[p])
        a = s['touch3'] >= 0.5
        b = s['mean5'] > 0
        L.append('| %s | %s (%s) | %s (%s) | %s |' % (
            p, '是' if a else '否', pct(s['touch3']), '是' if b else '否', pp(s['mean5']),
            '**成立**' if (a and b) else '不成立'))
    L.append('')
    txt = '\n'.join(L)
    out = os.path.join(CACHE, 'tables.md')
    with open(out, 'w') as f:
        f.write(txt)
    print(txt)
    print('\n表格已写入 ' + out)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--fetch', action='store_true')
    ap.add_argument('--run', action='store_true')
    ap.add_argument('--report', action='store_true')
    a = ap.parse_args()
    if a.fetch:
        do_fetch()
    if a.run:
        run_all()
    if a.report or a.run:
        build_tables()
