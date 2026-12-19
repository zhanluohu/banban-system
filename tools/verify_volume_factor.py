#!/usr/bin/env python3
"""验证「低位首板里放量是减分项」是否成立（一次性研究脚本，不接生产）。

三种放量定义、分年度/半年、子样本拆分。数据沿用 verify_lowpos_add_backtest 的缓存与工具函数。
用法: python3 tools/verify_volume_factor.py
"""
import os
import sys
import math
import json
import collections

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import verify_lowpos_add_backtest as core  # noqa: E402

CACHE = core.CACHE
START, END = '2025-12-04', '2026-12-17'


def load():
    cal = core.fetch_calendar()
    days = [d for d in cal if START <= d <= END]
    pools = {}
    for d in days:
        p = core._read_json(os.path.join(core.POOL_DIR, d.replace('-', '') + '.json'))
        if p:
            pools[d] = p
    zt = {}
    for d, p in pools.items():
        for r in p['info']:
            if core.is_mainboard(str(r['code'])):
                zt.setdefault(str(r['code']), set()).add(d)
    klines = {}
    for c in zt:
        k = core._read_json(os.path.join(core.KLINE_DIR, c + '.json'))
        if k and k.get('data'):
            klines[c] = k['data']
    return cal, days, pools, zt, klines


def build(cal, days, pools, zt, klines):
    ev = []
    for d in days:
        di = cal.index(d)
        for row in pools[d]['info']:
            code, name = str(row.get('code')), str(row.get('name') or '')
            if not core.is_mainboard(code) or 'ST' in name.upper() or '退' in name:
                continue
            if row.get('high_days') != '首板':
                continue
            bars = klines.get(code) or []
            bi = {b['day']: i for i, b in enumerate(bars)}
            if d not in bi:
                continue
            i = bi[d]
            if i + 1 < 60 or i + 1 >= len(bars) or bars[i + 1]['day'] != cal[di + 1]:
                continue
            b0, b1 = bars[i], bars[i + 1]
            if not (b0['o'] < b0['c']):          # 1218 口径：剔 D 日一字
                continue
            gap = b1['o'] / b0['c'] - 1
            if gap >= 0.097:                     # 1218 口径：买不到
                continue
            f = core.adj_factor(bars)
            lo = max(0, i - 249)
            hi = max(bars[j]['h'] * f[j] for j in range(lo, i + 1))
            low = min(bars[j]['l'] * f[j] for j in range(lo, i + 1))
            c_adj = b0['c'] * f[i]
            pos = (c_adj - low) / (hi - low) if hi > low else 0.5
            drop = c_adj / hi - 1
            amt = [bars[j]['v'] * (bars[j]['o'] + bars[j]['h'] + bars[j]['l'] + bars[j]['c']) / 4
                   for j in range(len(bars))]
            vr = amt_r = to_r = 0.0
            shrink = 1.0
            if i >= 20:
                vbase = sum(b['v'] for b in bars[i - 20:i]) / 20
                abase = sum(amt[i - 20:i]) / 20
                vr = bars[i]['v'] / vbase if vbase else 0
                amt_r = amt[i] / abase if abase else 0
                shrink = (sum(b['v'] for b in bars[i - 10:i]) / 10) / vbase if vbase else 1.0
            turn = float(row.get('turnover_rate') or 0)
            # 换手率量比：流通股本用同花顺流通市值/收盘价近似
            cv, latest = float(row.get('currency_value') or 0), float(row.get('latest') or 0)
            fshare = cv / latest if cv and latest else 0
            if fshare and i >= 20:
                hist = [bars[j]['v'] / fshare * 100 for j in range(i - 20, i)]
                base = sum(hist) / len(hist)
                to_r = turn / base if base else 0
            prior_zt = any(cal[di - k] in zt.get(code, set()) for k in range(1, 21))
            nets = {}
            for h in (2, 5, 10):
                nets['d%d' % h] = core.fixed_net(cal, bars, di, h)
            tp = core.simulate(cal, bars, di, 0.05, 'close', False)
            ev.append({'code': code, 'D': d, 'i': di, 'pos': pos, 'drop': drop,
                       'vr': vr, 'amt_r': amt_r, 'turn': turn, 'to_r': to_r,
                       'shrink': shrink, 'prior_zt': prior_zt,
                       'nets': nets, 'tp': tp['net'] if tp else None})
    return ev


def q(xs, p):
    s = sorted(xs)
    if not s:
        return 0.0
    k = (len(s) - 1) * p
    a, b = int(k), min(int(k) + 1, len(s) - 1)
    return s[a] + (s[b] - s[a]) * (k - a)


def tstat(a, b):
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return 0.0
    m1, m2 = sum(a) / n1, sum(b) / n2
    v1 = sum((x - m1) ** 2 for x in a) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (n2 - 1)
    se = math.sqrt(v1 / n1 + v2 / n2)
    return (m1 - m2) / se if se else 0.0


def day_split(evs, key):
    d = collections.defaultdict(list)
    for e in evs:
        x = e['nets'].get(key) if key.startswith('d') else e.get(key)
        if x is not None:
            d[e['D']].append(x)
    return {k: sum(v) / len(v) for k, v in d.items()}


def day_t(a, b):
    """按信号日聚类的两组均值差 t（非配对，仅参考）。"""
    da, db = day_split(a, 'd5'), day_split(b, 'd5')
    return tstat(list(da.values()), list(db.values()))


def paired_day(a, b):
    """同一天同时有放量/不放量样本时，先算日内均值差，再对天做 t。"""
    da, db = day_split(a, 'd5'), day_split(b, 'd5')
    common = sorted(set(da) & set(db))
    d = [da[k] - db[k] for k in common]
    n = len(d)
    if n < 2:
        return {'n_days': n, 'diff': (d[0] if d else 0.0), 't': 0.0}
    m = sum(d) / n
    sd = (sum((x - m) ** 2 for x in d) / (n - 1)) ** 0.5
    return {'n_days': n, 'diff': m, 't': (m / (sd / math.sqrt(n))) if sd else 0.0}


def summarize(group, key='d5'):
    def val(e):
        return e.get('tp') if key == 'tp' else e['nets'].get(key)
    xs = [val(e) for e in group if val(e) is not None]
    if not xs:
        return {'n': 0}
    return {'n': len(xs), 'mean': sum(xs) / len(xs),
            'win': sum(1 for x in xs if x > 0) / len(xs)}


def main():
    cal, days, pools, zt, klines = load()
    ev = build(cal, days, pools, zt, klines)
    print('事件池（低位不限）%d 笔，窗口 %s~%s' % (len(ev), days[0], days[-1]))
    out = {'events': len(ev), 'window': [days[0], days[-1]]}

    universes = {
        'pos≤0.4（1218 的 (a)）': [e for e in ev if e['pos'] <= 0.4],
        'pos≤0.2': [e for e in ev if e['pos'] <= 0.2],
        '跌幅≥50%（本文）': [e for e in ev if e['drop'] <= -0.5],
    }
    defs = {
        'V1 量比≥2（量/前20日均量）': lambda e: e['vr'] >= 2,
        'V2 成交额≥前20日均额2倍': lambda e: e['amt_r'] >= 2,
        'V3 换手率≥10%（绝对分档）': lambda e: e['turn'] >= 10,
    }

    # T1 主表
    t1 = []
    for uname, uev in universes.items():
        for vname, fn in defs.items():
            hi = [e for e in uev if fn(e)]
            lo = [e for e in uev if not fn(e)]
            a, b = summarize(hi), summarize(lo)
            t1.append({'universe': uname, 'def': vname, 'hi': a, 'lo': b,
                       'diff': a.get('mean', 0) - b.get('mean', 0) if a['n'] and b['n'] else None,
                       't': tstat([e['nets']['d5'] for e in hi if e['nets'].get('d5') is not None],
                                  [e['nets']['d5'] for e in lo if e['nets'].get('d5') is not None]),
                       't_day': day_t(hi, lo),
                       'pte': paired_day(hi, lo),
                       'hi_d10': summarize(hi, 'd10')['mean'] if a['n'] else None,
                       'lo_d10': summarize(lo, 'd10')['mean'] if b['n'] else None,
                       'hi_tp': summarize(hi, 'tp')['mean'] if a['n'] else None,
                       'lo_tp': summarize(lo, 'tp')['mean'] if b['n'] else None})
    out['t1'] = t1

    # T2 分年度/半年符号
    periods = {
        '2025-12': lambda d: d.startswith('2025-'),
        '2026H1': lambda d: '2026-01-01' <= d <= '2026-06-30',
        '2026H2': lambda d: d >= '2026-07-01',
        '全样本': lambda d: True,
    }
    t2 = []
    for uname, uev in universes.items():
        for vname, fn in defs.items():
            row = {'universe': uname, 'def': vname}
            for pname, pf in periods.items():
                sub = [e for e in uev if pf(e['D'])]
                hi = [e for e in sub if fn(e)]
                lo = [e for e in sub if not fn(e)]
                a, b = summarize(hi), summarize(lo)
                row[pname] = {'n_hi': a['n'], 'n_lo': b['n'],
                              'diff': (a['mean'] - b['mean']) if a['n'] and b['n'] else None}
            t2.append(row)
    out['t2'] = t2

    # T2b 巨量 vs 不放量，分年度/半年
    t2b = []
    for uname, uev in universes.items():
        row = {'universe': uname}
        for pname, pf in periods.items():
            sub = [e for e in uev if pf(e['D'])]
            a = summarize([e for e in sub if e['vr'] >= 3])
            b = summarize([e for e in sub if e['vr'] < 1.5])
            row[pname] = {'n_hi': a['n'], 'n_lo': b['n'],
                          'diff': (a['mean'] - b['mean']) if a['n'] and b['n'] else None}
        t2b.append(row)
    out['t2b'] = t2b

    # T5 量比阈值敏感性
    t5 = []
    for uname, uev in universes.items():
        for th in (1.5, 2.0, 3.0):
            hi = [e for e in uev if e['vr'] >= th]
            lo = [e for e in uev if e['vr'] < th]
            a, b = summarize(hi), summarize(lo)
            t5.append({'universe': uname, 'th': th, 'n_hi': a['n'], 'n_lo': b['n'],
                       'hi': a.get('mean'), 'lo': b.get('mean'),
                       'diff': (a['mean'] - b['mean']) if a['n'] and b['n'] else None,
                       't': tstat([e['nets']['d5'] for e in hi if e['nets'].get('d5') is not None],
                                  [e['nets']['d5'] for e in lo if e['nets'].get('d5') is not None])})
    out['t5'] = t5

    # T3 子样本：巨量 vs 缩量后首次放量 vs 不放量
    t3 = []
    for uname, uev in universes.items():
        base = [e for e in uev if e['vr'] < 1.5]
        groups = {
            '巨量（量比≥3）': [e for e in uev if e['vr'] >= 3],
            '缩量整理后首次放量（前10/前20≤0.8，1.5≤量比<3，前20日无涨停）':
                [e for e in uev if e['shrink'] <= 0.8 and 1.5 <= e['vr'] < 3 and not e['prior_zt']],
            '不放量（量比<1.5）': base,
            '普通放量（1.5≤量比<3，不要求缩量）':
                [e for e in uev if 1.5 <= e['vr'] < 3],
        }
        for gname, g in groups.items():
            s = summarize(g)
            s10 = summarize(g, 'd10')
            stp = summarize(g, 'tp')
            bs = summarize(base)
            tt = tstat([e['nets']['d5'] for e in g if e['nets'].get('d5') is not None],
                       [e['nets']['d5'] for e in base if e['nets'].get('d5') is not None]) \
                if gname != '不放量（量比<1.5）' else 0.0
            p = paired_day(g, base) if gname != '不放量（量比<1.5）' else {'diff': 0, 't': 0}
            t3.append({'universe': uname, 'group': gname, 'n': s['n'],
                       'd5': s.get('mean'), 'win': s.get('win'),
                       'd10': s10.get('mean'), 'tp': stp.get('mean'),
                       'vs_novol': (s['mean'] - bs['mean']) if s['n'] and bs['n'] else None,
                       't': tt, 'pte': p})
    out['t3'] = t3

    # T4 换手率绝对分档（看单调性）
    t4 = []
    bins = [('≤5%', 0, 5), ('5~10%', 5, 10), ('10~20%', 10, 20), ('>20%', 20, 999)]
    for uname, uev in universes.items():
        for bname, lo, hi in bins:
            g = [e for e in uev if lo < e['turn'] <= hi]
            s = summarize(g)
            t4.append({'universe': uname, 'bin': bname, 'n': s['n'],
                       'mean': s.get('mean'), 'win': s.get('win')})
    out['t4'] = t4

    # 打印
    print('\n## T1 三种放量定义（D+5 收盘，扣 0.3%）\n')
    print('| 低位口径 | 放量定义 | 放量n | 放量均值 | 放量胜率 | 不放量n | 不放量均值 | 不放量胜率 | 差(放量−不放量) | t(按笔) | 日内配对差 | 配对t |')
    print('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
    for r in t1:
        if not r['hi']['n'] or not r['lo']['n']:
            continue
        p = r['pte']
        print('| %s | %s | %d | %+.2f%% | %.1f%% | %d | %+.2f%% | %.1f%% | %+.2fpp | %+.2f | %+.2fpp | %+.2f |'
              % (r['universe'], r['def'], r['hi']['n'], r['hi']['mean'] * 100,
                 r['hi']['win'] * 100, r['lo']['n'], r['lo']['mean'] * 100,
                 r['lo']['win'] * 100, r['diff'] * 100, r['t'],
                 p['diff'] * 100, p['t']))

    print('\n## T2 分年度/半年：放量−不放量 的 D+5 差（pp）\n')
    print('| 低位口径 | 放量定义 | 2025-12 | 2026H1 | 2026H2 | 全样本 |')
    print('|---|---|---:|---:|---:|---:|')
    for r in t2:
        cells = []
        for pname in ('2025-12', '2026H1', '2026H2', '全样本'):
            v = r[pname]
            cells.append('%+.2f (n=%d/%d)' % (v['diff'] * 100, v['n_hi'], v['n_lo'])
                         if v['diff'] is not None else '— (n=%d/%d)' % (v['n_hi'], v['n_lo']))
        print('| %s | %s | %s |' % (r['universe'], r['def'], ' | '.join(cells)))

    print('\n## T2b 巨量(量比≥3) − 不放量(量比<1.5) 的 D+5 差（pp）\n')
    print('| 低位口径 | 2025-12 | 2026H1 | 2026H2 | 全样本 |')
    print('|---|---|---:|---:|---:|')
    for r in t2b:
        cells = []
        for pname in ('2025-12', '2026H1', '2026H2', '全样本'):
            v = r[pname]
            cells.append('%+.2f (n=%d/%d)' % (v['diff'] * 100, v['n_hi'], v['n_lo'])
                         if v['diff'] is not None else '— (n=%d/%d)' % (v['n_hi'], v['n_lo']))
        print('| %s | %s |' % (r['universe'], ' | '.join(cells)))

    print('\n## T5 量比阈值敏感性（D+5）\n')
    print('| 低位口径 | 阈值 | 放量n | 放量均值 | 不放量n | 不放量均值 | 差 | t(按笔) |')
    print('|---|---|---:|---:|---:|---:|---:|---:|')
    for r in t5:
        if not r['n_hi'] or not r['n_lo']:
            continue
        print('| %s | ≥%.1f | %d | %+.2f%% | %d | %+.2f%% | %+.2fpp | %+.2f |'
              % (r['universe'], r['th'], r['n_hi'], r['hi'] * 100, r['n_lo'],
                 r['lo'] * 100, r['diff'] * 100, r['t']))

    print('\n## T3 巨量 vs 缩量后首次放量 vs 不放量\n')
    print('| 低位口径 | 子样本 | n | D+5均值 | D+5胜率 | D+10均值 | 止盈5%/10日 | 相对不放量 | t(按笔) | 配对t |')
    print('|---|---|---:|---:|---:|---:|---:|---:|---:|---:|')
    for r in t3:
        print('| %s | %s | %d | %s | %s | %s | %s | %s | %+.2f | %+.2f |'
              % (r['universe'], r['group'], r['n'],
                 '%+.2f%%' % (r['d5'] * 100) if r['d5'] is not None else '—',
                 '%.1f%%' % (r['win'] * 100) if r['win'] is not None else '—',
                 '%+.2f%%' % (r['d10'] * 100) if r['d10'] is not None else '—',
                 '%+.2f%%' % (r['tp'] * 100) if r['tp'] is not None else '—',
                 '%+.2fpp' % (r['vs_novol'] * 100) if r['vs_novol'] is not None else '—',
                 r['t'], r['pte']['t']))

    print('\n## T4 换手率绝对分档\n')
    print('| 低位口径 | 换手率 | n | D+5均值 | 胜率 |')
    print('|---|---|---:|---:|---:|')
    for r in t4:
        if not r['n']:
            continue
        print('| %s | %s | %d | %+.2f%% | %.1f%% |'
              % (r['universe'], r['bin'], r['n'], r['mean'] * 100, r['win'] * 100))

    core._write_json(os.path.join(CACHE, 'volume_results.json'), out)
    print('\nJSON ->', os.path.join(CACHE, 'volume_results.json'))


if __name__ == '__main__':
    main()
