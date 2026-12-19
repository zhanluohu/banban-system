#!/usr/bin/env python3
"""s12 低位判据 A/B: 旧「距250日高点跌幅 >= 50%」 vs 新「close/MA60 - 1 <= -20%」.

只做度量, 不改任何策略/配置. 结论见 docs/A-B-低位判据-s12-20261219.md.

口径
  窗口     最近 250 个交易日 (--offset 250 用上一窗口复核)
  出票     旧: D 收盘 / max(high, D-249..D) - 1 <= -50%
           新: D 收盘 / MA60(D) - 1 <= -20%   (MA60 = 最近 60 个交易日收盘均值, 含 D)
           交集: 两条同时成立
  买入     D+1 开盘 (可成交价); D+1 开盘涨幅 >= 9.7% 剔除 (一字/买不进)
  卖出     D+2 收盘 (2 个交易日持有)
  成本     双边合计 0.3%
  去重     同一只票 3 个交易日内只取第一笔 (按判据各自去重)
  尾部     D+2 亏损率 / P10; 持到 D+5 收盘的亏损率 / 期间跌 7% / 期间跌停
  显著性   日级聚类 t (每个信号日 1 个观测); 新-旧 用同日配对日均差
  基线     全主板任意日买入同口径 (--baseline)

先跑 python3 tools/lowpos_5pct_survey.py --fetch 准备缓存, 再跑本脚本.
缓存目录: LOWPOS_DIR (默认 .cache/lowpos5), 只读不写仓库.
"""
import argparse
import json
import math
import os
import statistics
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lowpos_5pct_survey import DIR, adjust, exdiv_days, load_bars  # noqa: E402

LOOKBACK, SAMPLE_DAYS, OFF = 250, 250, 250
GAP_MAX, COST, DEDUP = 0.097, 0.003, 3
OLD_DD, NEW_MA60 = -0.50, -0.20


def rolling_max(xs, w):
    out = [None] * len(xs)
    dq = []
    for i, x in enumerate(xs):
        while dq and xs[dq[-1]] <= x:
            dq.pop()
        dq.append(i)
        if dq[0] <= i - w:
            dq.pop(0)
        if i >= w - 1:
            out[i] = xs[dq[0]]
    return out


def pref_mean(xs, w):
    ps = [0.0]
    for x in xs:
        ps.append(ps[-1] + x)
    return [None if i < w - 1 else (ps[i + 1] - ps[i + 1 - w]) / w for i in range(len(xs))]


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(math.floor(k)), math.ceil(k)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def build(offset):
    uni = json.load(open(os.path.join(DIR, 'universe.json')))
    rows = json.load(open(os.path.join(DIR, 'index.json')))['rows']
    cal = [r[0] for r in rows]
    idx = {r[0]: r for r in rows}
    end = len(cal) - 12 - offset
    start = end - SAMPLE_DAYS + 1
    mid = cal[start + SAMPLE_DAYS // 2]
    sk = defaultdict(int)
    recs = []
    for u in uni:
        code = u['code']
        raw = load_bars(code)
        if not raw:
            sk['无K线'] += 1
            continue
        ex = exdiv_days(raw)
        bars = adjust(raw)
        if len(bars) < LOOKBACK + 8:
            sk['K线不足'] += 1
            continue
        c = [b['c'] for b in bars]
        rm = rolling_max([b['h'] for b in bars], LOOKBACK)
        ma60 = pref_mean(c, 60)
        byday = {b['day']: k for k, b in enumerate(bars)}
        last = {'old': -10 ** 9, 'new': -10 ** 9}
        for di in range(start, end + 1):
            i = byday.get(cal[di])
            if i is None or i < LOOKBACK - 1:
                sk['D无K线'] += 1
                continue
            dd = c[i] / rm[i] - 1
            dm = c[i] / ma60[i] - 1
            f_old, f_new = dd <= OLD_DD, dm <= NEW_MA60
            if not (f_old or f_new):
                continue
            k_old = f_old and di - last['old'] >= DEDUP
            k_new = f_new and di - last['new'] >= DEDUP
            if not (k_old or k_new):
                sk['重叠去重'] += 1
                continue
            i1, i2 = byday.get(cal[di + 1]), byday.get(cal[di + 2])
            if i1 is None:
                sk['D+1停牌'] += 1
                continue
            if i2 is None:
                sk['D+2停牌'] += 1
                continue
            buy = bars[i1]['o']
            if buy / c[i] - 1 >= GAP_MAX:
                sk['D+1开盘买不进'] += 1
                continue
            if any(i1 <= e <= i2 for e in ex):
                sk['持有期除权'] += 1
                continue
            i5 = byday.get(cal[di + 5])
            ret5 = mdd5 = ld5 = None
            if i5 is not None and not any(i1 <= e <= i5 for e in ex):
                ret5 = bars[i5]['c'] / buy - 1 - COST
                mdd5 = min(bars[j]['l'] for j in range(i2, i5 + 1)) / buy - 1
                ld5 = int(any(bars[j]['c'] / bars[j - 1]['c'] - 1 <= -0.098
                              for j in range(i2, i5 + 1)))
            ir = None
            if cal[di + 1] in idx and cal[di + 2] in idx:
                ir = idx[cal[di + 2]][4] / idx[cal[di + 1]][1] - 1
            recs.append({'code': code, 'D': cal[di],
                         'half': 'H1' if cal[di] < mid else 'H2',
                         'ret2': bars[i2]['c'] / buy - 1 - COST, 'ret5': ret5,
                         'mdd5': mdd5, 'limitdown5': ld5, 'idx_ret': ir,
                         'old': int(k_old), 'new': int(k_new)})
            if k_old:
                last['old'] = di
            if k_new:
                last['new'] = di
    return recs, dict(sk), cal[start], cal[end], mid


def daily(rows, field='ret2', excess=False):
    by = defaultdict(list)
    for r in rows:
        v = r[field]
        if v is None or (excess and r['idx_ret'] is None):
            continue
        by[r['D']].append(v - r['idx_ret'] if excess else v)
    ds = [sum(v) / len(v) for v in by.values()]
    if len(ds) < 3:
        return (None, 0.0), 0
    m = sum(ds) / len(ds)
    sd = statistics.stdev(ds)
    return (m, m / (sd / math.sqrt(len(ds))) if sd else 0.0), len(ds)


def summarize(rows, label):
    n = len(rows)
    if not n:
        return {'判据': label, 'n': 0}
    r2 = [r['ret2'] for r in rows]
    r5 = [r['ret5'] for r in rows if r['ret5'] is not None]
    d7 = [r['mdd5'] for r in rows if r['mdd5'] is not None]
    ld = [r['limitdown5'] for r in rows if r['limitdown5'] is not None]
    (dm, dt), nd = daily(rows)
    (xm, xt), _ = daily(rows, excess=True)
    out = {'判据': label, 'n': n,
           '胜率': sum(1 for x in r2 if x > 0) / n,
           '净期望': sum(r2) / n,
           'D+2亏损率': sum(1 for x in r2 if x < 0) / n,
           'P10': pct(r2, 0.10),
           'D+5亏损率': sum(1 for x in r5 if x < 0) / len(r5) if r5 else None,
           '跌7%': sum(1 for x in d7 if x <= -0.07) / len(d7) if d7 else None,
           '跌停': sum(ld) / len(ld) if ld else None,
           '日级均': dm, '日级t': dt, '日数': nd,
           '日级超额': xm, '超额t': xt}
    for h in ('H1', 'H2'):
        sub = [r['ret2'] for r in rows if r['half'] == h]
        out[h] = {'n': len(sub),
                  '胜率': sum(1 for x in sub if x > 0) / len(sub) if sub else None,
                  '净期望': sum(sub) / len(sub) if sub else None}
    return out


def paired(recs):
    by = defaultdict(lambda: [[], []])
    for r in recs:
        if r['old']:
            by[r['D']][0].append(r['ret2'])
        if r['new']:
            by[r['D']][1].append(r['ret2'])
    ds = [(sum(b) / len(b)) - (sum(a) / len(a)) for a, b in by.values() if a and b]
    if len(ds) < 3:
        return None
    m = sum(ds) / len(ds)
    sd = statistics.stdev(ds)
    return {'差': m, 't': m / (sd / math.sqrt(len(ds))), '日数': len(ds)}


def baseline(offset):
    uni = json.load(open(os.path.join(DIR, 'universe.json')))
    rows = json.load(open(os.path.join(DIR, 'index.json')))['rows']
    cal = [r[0] for r in rows]
    end = len(cal) - 12 - offset
    start = end - SAMPLE_DAYS + 1
    by = defaultdict(list)
    allret = []
    for u in uni:
        raw = load_bars(u['code'])
        if not raw:
            continue
        ex = exdiv_days(raw)
        bars = adjust(raw)
        if len(bars) < 70:
            continue
        pos = {b['day']: k for k, b in enumerate(bars)}
        for di in range(start, end + 1):
            i, i1, i2 = pos.get(cal[di]), pos.get(cal[di + 1]), pos.get(cal[di + 2])
            if i is None or i1 is None or i2 is None:
                continue
            buy = bars[i1]['o']
            if buy / bars[i]['c'] - 1 >= GAP_MAX:
                continue
            if any(i1 <= e <= i2 for e in ex):
                continue
            r = bars[i2]['c'] / buy - 1 - COST
            by[cal[di]].append(r)
            allret.append(r)
    ds = [sum(v) / len(v) for v in by.values()]
    m = sum(ds) / len(ds)
    sd = statistics.stdev(ds)
    return {'窗口': f'{cal[start]}~{cal[end]}', 'n': len(allret),
            '净期望': sum(allret) / len(allret), 'P10': pct(allret, 0.10),
            '胜率': sum(1 for x in allret if x > 0) / len(allret),
            '日级均': m, '日级t': m / (sd / math.sqrt(len(ds))), '日数': len(ds)}


def fmt(o):
    if not o.get('n'):
        return f"{o['判据']:<14} n=0 (样本不足)"
    f = lambda x: '—' if x is None else f'{x*100:+.2f}%'
    p = lambda x: '—' if x is None else f'{x*100:.1f}%'
    return (f"{o['判据']:<14} n={o['n']:>5}  胜率 {o['胜率']*100:5.1f}%  净期望 {f(o['净期望'])}  "
            f"D+2亏 {p(o['D+2亏损率'])}  P10 {f(o['P10'])}  D+5亏 {p(o['D+5亏损率'])}  "
            f"跌7% {p(o['跌7%'])}  跌停 {p(o['跌停'])}  日t {o['日级t']:+.2f}({o['日数']}d)  "
            f"超额 {f(o['日级超额'])}(t{o['超额t']:+.2f})  "
            f"H1 {f(o['H1']['净期望'])}(n={o['H1']['n']}) / H2 {f(o['H2']['净期望'])}(n={o['H2']['n']})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--offset', type=int, default=0, help='0=最近250日; 250=上一窗口')
    ap.add_argument('--baseline', action='store_true', help='附全市场同口径基线')
    ap.add_argument('--json', help='把结果另存为 json')
    a = ap.parse_args()
    recs, sk, d0, d1, mid = build(a.offset)
    print(f'窗口 {d0} ~ {d1}  中点 {mid}  剔除 {sk}')
    ol = [r for r in recs if r['old']]
    nw = [r for r in recs if r['new']]
    groups = [('旧 dd250<=-50%', ol), ('新 MA60<=-20%', nw),
              ('交集(两判据都过)', [r for r in recs if r['old'] and r['new']]),
              ('仅旧(new 不含)', [r for r in recs if r['old'] and not r['new']]),
              ('仅新(old 不含)', [r for r in recs if r['new'] and not r['old']])]
    out = {}
    for lab, rows in groups:
        out[lab] = summarize(rows, lab)
        print(fmt(out[lab]))
    pd_ = paired(recs)
    out['paired_new_minus_old'] = pd_
    if pd_:
        print(f"同日配对 新−旧: {pd_['差']*100:+.2f}pp  t={pd_['t']:+.2f}  ({pd_['日数']} 天)")
    if a.baseline:
        out['baseline'] = baseline(a.offset)
        print(f"基线(全主板任意日, 同口径) n={out['baseline']['n']} "
              f"净期望 {out['baseline']['净期望']*100:+.2f}% "
              f"P10 {out['baseline']['P10']*100:+.2f}% "
              f"胜率 {out['baseline']['胜率']*100:.1f}% "
              f"日级 {out['baseline']['日级均']*100:+.2f}% "
              f"(t={out['baseline']['日级t']:+.2f})")
    if a.json:
        json.dump(out, open(a.json, 'w'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
