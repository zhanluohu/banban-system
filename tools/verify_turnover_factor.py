#!/usr/bin/env python3
"""把「换手率」这条做扎实：市值分档、分周期、封板质量共线、阈值建议。

数据沿用 verify_lowpos_add_backtest 的缓存。用法: python3 tools/verify_turnover_factor.py
"""
import os
import sys
import math
import json
import collections
import datetime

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


def seal_minutes(ts):
    try:
        t = int(float(ts))
    except (TypeError, ValueError):
        return None
    if t <= 0:
        return None
    dt = datetime.datetime.fromtimestamp(t, datetime.timezone.utc) + datetime.timedelta(hours=8)
    return (dt.hour * 60 + dt.minute) - 570      # 距 9:30 的分钟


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
            if not (b0['o'] < b0['c']):
                continue
            if b1['o'] / b0['c'] - 1 >= 0.097:
                continue
            f = core.adj_factor(bars)
            lo = max(0, i - 249)
            hi = max(bars[j]['h'] * f[j] for j in range(lo, i + 1))
            low = min(bars[j]['l'] * f[j] for j in range(lo, i + 1))
            c_adj = b0['c'] * f[i]
            pos = (c_adj - low) / (hi - low) if hi > low else 0.5
            turn = float(row.get('turnover_rate') or 0)
            mcap = float(row.get('currency_value') or 0) / 1e8
            on = row.get('open_num')
            open_num = int(on) if on not in (None, '') else 0
            sm = seal_minutes(row.get('first_limit_up_time'))
            tp = core.simulate(cal, bars, di, 0.05, 'close', False)
            ev.append({'code': code, 'D': d, 'i': di, 'pos': pos,
                       'turn': turn, 'mcap': mcap, 'open_num': open_num,
                       'seal': sm, 'ltype': row.get('limit_up_type') or '',
                       'suc': float(row.get('limit_up_suc_rate') or 0),
                       'd5': core.fixed_net(cal, bars, di, 5),
                       'd10': core.fixed_net(cal, bars, di, 10),
                       'tp': tp['net'] if tp else None})
    return ev


def summarize(g, key='d5'):
    xs = [e[key] for e in g if e.get(key) is not None]
    if not xs:
        return {'n': 0}
    return {'n': len(xs), 'mean': sum(xs) / len(xs),
            'win': sum(1 for x in xs if x > 0) / len(xs), 'xs': xs}


def tstat(a, b):
    if len(a) < 2 or len(b) < 2:
        return 0.0
    m1, m2 = sum(a) / len(a), sum(b) / len(b)
    v1 = sum((x - m1) ** 2 for x in a) / (len(a) - 1)
    v2 = sum((x - m2) ** 2 for x in b) / (len(b) - 1)
    se = math.sqrt(v1 / len(a) + v2 / len(b))
    return (m1 - m2) / se if se else 0.0


def fmt(x):
    return '%+.2f%%' % (x * 100) if x is not None else '—'


def main():
    cal, days, pools, zt, klines = load()
    ev = build(cal, days, pools, zt, klines)
    base = [e for e in ev if e['pos'] <= 0.4]
    print('首板 %d 笔，pos≤0.4 %d 笔；窗口 %s~%s' % (len(ev), len(base), days[0], days[-1]))
    out = {'n_base': len(base), 'window': [days[0], days[-1]]}

    bins = [('≤5%', 0, 5), ('5~10%', 5, 10), ('10~20%', 10, 20), ('>20%', 20, 1e9)]
    cap_bins = [('<30亿', 0, 30), ('30~100亿', 30, 100), ('>100亿', 100, 1e9)]

    # T1 市值 × 换手
    print('\n## T1 市值分档 × 换手率分档（D+5）\n')
    print('| 市值 | 换手率 | n | D+5均值 | 胜率 | D+10均值 | 止盈5%/10日 |')
    print('|---|---|---:|---:|---:|---:|---:|')
    t1 = []
    for cname, clo, chi in cap_bins:
        for bname, lo, hi in bins:
            g = [e for e in base if clo < e['mcap'] <= chi and lo < e['turn'] <= hi]
            s = summarize(g)
            s10 = summarize(g, 'd10')
            stp = summarize(g, 'tp')
            t1.append({'cap': cname, 'bin': bname, 'n': s['n'], 'd5': s.get('mean'),
                       'win': s.get('win'), 'd10': s10.get('mean'), 'tp': stp.get('mean')})
            print('| %s | %s | %d | %s | %s | %s | %s |'
                  % (cname, bname, s['n'], fmt(s.get('mean')),
                     '%.1f%%' % (s['win'] * 100) if s.get('win') is not None else '—',
                     fmt(s10.get('mean')), fmt(stp.get('mean'))))
    out['t1'] = t1

    # T2 >20% 组：分周期
    print('\n## T2 >20% 组的分周期稳定性\n')
    print('| 周期 | >20% n | >20%均值 | >20%胜率 | ≤20% n | ≤20%均值 | 差 | t(按笔) |')
    print('|---|---:|---:|---:|---:|---:|---:|---:|')
    periods = {'2025-12': lambda d: d.startswith('2025-'),
               '2026H1': lambda d: '2026-01-01' <= d <= '2026-06-30',
               '2026H2': lambda d: d >= '2026-07-01',
               '全样本': lambda d: True}
    t2 = []
    for pname, pf in periods.items():
        sub = [e for e in base if pf(e['D'])]
        hi = [e for e in sub if e['turn'] > 20]
        lo = [e for e in sub if e['turn'] <= 20]
        a, b = summarize(hi), summarize(lo)
        t = tstat(a.get('xs', []), b.get('xs', []))
        t2.append({'period': pname, 'hi_n': a['n'], 'hi': a.get('mean'),
                   'hi_win': a.get('win'), 'lo_n': b['n'], 'lo': b.get('mean'),
                   'diff': (a['mean'] - b['mean']) if a['n'] and b['n'] else None, 't': t})
        print('| %s | %d | %s | %s | %d | %s | %s | %+.2f |'
              % (pname, a['n'], fmt(a.get('mean')),
                 '%.1f%%' % (a['win'] * 100) if a.get('win') is not None else '—',
                 b['n'], fmt(b.get('mean')),
                 '%+.2fpp' % ((a['mean'] - b['mean']) * 100) if a['n'] and b['n'] else '—', t))
    out['t2'] = t2

    # T3 共线性：换手分档 × 封板质量
    print('\n## T3 换手率与封板质量是否共线\n')
    print('| 换手率 | n | 开板≥1比例 | 平均开板次数 | 平均封板时间 | 尾盘封板比例 | 换手板比例 | 平均流通市值 |')
    print('|---|---:|---:|---:|---:|---:|---:|---:|')
    t3 = []
    for bname, lo, hi in bins:
        g = [e for e in base if lo < e['turn'] <= hi]
        n = len(g)
        if not n:
            continue
        opened = sum(1 for e in g if e['open_num'] >= 1) / n
        avg_open = sum(e['open_num'] for e in g) / n
        seals = [e['seal'] for e in g if e['seal'] is not None]
        avg_seal = sum(seals) / len(seals) if seals else None
        late = sum(1 for e in g if e['seal'] is not None and e['seal'] >= 240) / n
        huan = sum(1 for e in g if '换手' in e['ltype']) / n
        mc = sum(e['mcap'] for e in g) / n
        row = {'bin': bname, 'n': n, 'open_rate': opened, 'avg_open': avg_open,
               'avg_seal': avg_seal, 'late_rate': late, 'huan_rate': huan, 'mcap': mc}
        t3.append(row)
        print('| %s | %d | %.1f%% | %.2f | %s | %.1f%% | %.1f%% | %.1f亿 |'
              % (bname, n, opened * 100, avg_open,
                 ('%.0f分' % avg_seal) if avg_seal is not None else '—',
                 late * 100, huan * 100, mc))
    out['t3'] = t3

    # T4 分层：好板内部换手率还成不成立
    def quality(e):
        if e['open_num'] >= 2 or (e['seal'] is not None and e['seal'] >= 300):
            return '烂板'
        if e['open_num'] == 0 and e['seal'] is not None and e['seal'] <= 60:
            return '好板'
        return '中板'

    print('\n## T4 分层：同封板质量内部，换手率还有没有区分度\n')
    print('| 封板质量 | 换手率 | n | D+5均值 | 胜率 |')
    print('|---|---|---:|---:|---:|')
    t4 = []
    for q in ('好板', '中板', '烂板'):
        for bname, lo, hi in (('≤10%', 0, 10), ('10~20%', 10, 20), ('>20%', 20, 1e9)):
            g = [e for e in base if quality(e) == q and lo < e['turn'] <= hi]
            s = summarize(g)
            t4.append({'q': q, 'bin': bname, 'n': s['n'], 'd5': s.get('mean'), 'win': s.get('win')})
            print('| %s | %s | %d | %s | %s |'
                  % (q, bname, s['n'], fmt(s.get('mean')),
                     '%.1f%%' % (s['win'] * 100) if s.get('win') is not None else '—'))
    out['t4'] = t4

    # T4b 好板 vs 烂板 整体
    print('\n## T4b 封板质量本身（不看你换手）\n')
    print('| 质量 | n | D+5均值 | 胜率 |')
    print('|---|---:|---:|---:|')
    t4b = []
    for q in ('好板', '中板', '烂板'):
        g = [e for e in base if quality(e) == q]
        s = summarize(g)
        t4b.append({'q': q, 'n': s['n'], 'd5': s.get('mean'), 'win': s.get('win')})
        print('| %s | %d | %s | %s |' % (q, s['n'], fmt(s.get('mean')),
                                         '%.1f%%' % (s['win'] * 100) if s.get('win') is not None else '—'))
    out['t4b'] = t4b

    # T5 阈值规则
    print('\n## T5 阈值规则：保留量与期望\n')
    print('| 规则 | 保留n | 保留率 | D+5均值 | 胜率 | 相对全样本 |')
    print('|---|---:|---:|---:|---:|---:|')
    alls = summarize(base)
    t5 = [{'rule': '不筛（全样本）', 'n': alls['n'], 'mean': alls['mean'], 'win': alls['win'],
           'diff': 0.0}]
    for th in (10, 15, 20):
        g = [e for e in base if e['turn'] <= th]
        s = summarize(g)
        t5.append({'rule': '剔换手>%d%%' % th, 'n': s['n'], 'mean': s['mean'], 'win': s['win'],
                   'diff': s['mean'] - alls['mean']})
    for rule, cond in (('仅剔烂板', lambda e: quality(e) != '烂板'),
                       ('剔烂板 且 换手≤20%',
                        lambda e: quality(e) != '烂板' and e['turn'] <= 20),
                       ('仅好板', lambda e: quality(e) == '好板'),
                       ('仅好板 且 换手≤20%',
                        lambda e: quality(e) == '好板' and e['turn'] <= 20)):
        g = [e for e in base if cond(e)]
        s = summarize(g)
        t5.append({'rule': rule, 'n': s['n'], 'mean': s['mean'], 'win': s['win'],
                   'diff': s['mean'] - alls['mean']})
    for r in t5:
        print('| %s | %d | %.1f%% | %s | %.1f%% | %+.2fpp |'
              % (r['rule'], r['n'], r['n'] / alls['n'] * 100, fmt(r['mean']),
                 r['win'] * 100, r['diff'] * 100))
    out['t5'] = t5

    # T7 控制开板次数：同开板层级内换手率还有没有区分度（文档 §5 的依据）
    print('\n## T7 控制开板次数后的换手率梯度（D+5，含段内对照）\n')
    print('| 开板次数 | ≤10% | 10~20% | >20% |')
    print('|---|---|---|---|')
    t7 = []
    groups = [('0 次', lambda e: e['open_num'] == 0),
              ('1 次', lambda e: e['open_num'] == 1),
              ('2 次', lambda e: e['open_num'] == 2),
              ('≥3 次', lambda e: e['open_num'] >= 3)]
    for gname, gf in groups:
        cells = []
        for bname, lo, hi in (('≤10%', 0, 10), ('10~20%', 10, 20), ('>20%', 20, 1e9)):
            s = summarize([e for e in base if gf(e) and lo < e['turn'] <= hi])
            cells.append(s)
            t7.append({'open': gname, 'bin': bname, 'n': s['n'], 'd5': s.get('mean'),
                       'win': s.get('win')})
        print('| %s | %s | %s | %s |'
              % (gname,
                 *['%s（n=%d）' % (fmt(c.get('mean')), c['n']) if c['n'] else '—（n=0）'
                   for c in cells]))
    seg = [e for e in base if 30 < e['mcap'] <= 100 and e['open_num'] >= 1]
    print('\n30~100 亿且开板≥1：')
    for bname, lo, hi in (('≤10%', 0, 10), ('10~20%', 10, 20), ('>20%', 20, 1e9)):
        s = summarize([e for e in seg if lo < e['turn'] <= hi])
        print('- %s：%s（n=%d）' % (bname, fmt(s.get('mean')), s['n']))
        t7.append({'open': '30~100亿&开板≥1', 'bin': bname, 'n': s['n'], 'd5': s.get('mean'),
                   'win': s.get('win')})
    out['t7'] = t7

    # T6 只在 30~100 亿段执行阈值（文档 §6 的依据）
    print('\n## T6 30~100 亿段单独执行阈值\n')
    print('| 规则 | 保留n | 段内占比 | D+5均值 | 相对段内全样本 |')
    print('|---|---:|---:|---:|---:|')
    seg = [e for e in base if 30 < e['mcap'] <= 100]
    sa = summarize(seg)
    t6 = [{'rule': '不筛', 'n': sa['n'], 'mean': sa['mean'], 'diff': 0.0}]
    for th in (10, 15, 20):
        s = summarize([e for e in seg if e['turn'] <= th])
        t6.append({'rule': '剔 >%d%%' % th, 'n': s['n'], 'mean': s['mean'],
                   'diff': s['mean'] - sa['mean']})
    for r in t6:
        print('| %s | %d | %.1f%% | %s | %+.2fpp |'
              % (r['rule'], r['n'], r['n'] / sa['n'] * 100, fmt(r['mean']), r['diff'] * 100))
    seg_hi = [e for e in seg if e['turn'] > 20]
    print('\n30~100 亿段 >20%% 的分周期 n：2025-12 %d / 2026H1 %d / 2026H2 %d'
          % (sum(1 for e in seg_hi if e['D'].startswith('2025-')),
             sum(1 for e in seg_hi if '2026-01-01' <= e['D'] <= '2026-06-30'),
             sum(1 for e in seg_hi if e['D'] >= '2026-07-01')))
    print('\n30~100 亿段 10~20% 分周期均值：')
    for pname, pf in periods.items():
        s = summarize([e for e in seg if pf(e['D']) and 10 < e['turn'] <= 20])
        print('- %s：%s（n=%d）' % (pname, fmt(s.get('mean')), s['n']))
    out['t6'] = t6

    core._write_json(os.path.join(CACHE, 'turnover_results.json'), out)
    print('\nJSON ->', os.path.join(CACHE, 'turnover_results.json'))


if __name__ == '__main__':
    main()
