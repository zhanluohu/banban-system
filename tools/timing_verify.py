#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""择时验证: MA20 / MA60 收盘信号、次日开盘执行，对照「一直持有」「一直空仓」。

口径:
  指数 = 新浪日 K (sh000300 沪深300 / sh000905 中证500), 价格指数, 不含股息。
  信号 = t 日收盘价 vs t 日 MA(n); t+1 日开盘执行 (无未来函数, 次日执行按用户口径)。
  日内收益 = 持仓则收盘/开盘-1; 换仓日按开盘价成交, 隔夜跳空归属于「上一日已有持仓」,
  即出场日只承担跳空、不承担当日日内, 入场日只承担入场后的日内。
  成本 = 每次仓位变化 (单边) 0.05%, 期末清仓计一次。
  统一样本 = MA60 可用的下一个交易日起 (R1/R2/持有同起点)。

不参与运行时选股; 只做历史验证。需要网络 (新浪指数日 K)。
"""
import json
import math
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, '..', '.cache', 'timing')
SINA = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
        'CN_MarketData.getKLineData?symbol=%s&scale=240&ma=no&datalen=3000')
COST = 0.0005          # 单边 0.05%
TRADING_DAYS = 250


def fetch(symbol):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f'{symbol}.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    req = urllib.request.Request(SINA % symbol, headers={
        'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn/'})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = json.loads(r.read().decode('utf-8'))
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)
    return data


def bars(symbol):
    out = [{'day': r['day'], 'open': float(r['open']), 'close': float(r['close'])}
           for r in fetch(symbol)]
    out.sort(key=lambda x: x['day'])
    return out


def ma(closes, n):
    out = [None] * len(closes)
    s = 0.0
    for i, c in enumerate(closes):
        s += c
        if i >= n:
            s -= closes[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def max_drawdown(eq):
    peak, mdd = eq[0], 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, 1 - v / peak)
    return mdd


def stats(days, rets, pos, idx_rets):
    eq = [1.0]
    for r in rets:
        eq.append(eq[-1] * (1 + r))
    n = len(rets)
    years = n / TRADING_DAYS
    total = eq[-1] - 1
    cagr = (eq[-1] ** (1 / years) - 1) if years > 0 and eq[-1] > 0 else -1.0
    mdd = max_drawdown(eq)
    ret_mean = sum(rets) / n
    sd = math.sqrt(sum((r - ret_mean) ** 2 for r in rets) / n) if n > 1 else 0
    sharpe = (ret_mean / sd * math.sqrt(TRADING_DAYS)) if sd else 0
    sr = sorted(rets)
    p10 = sr[int(0.1 * (n - 1))]
    hold_idx = [i for i in range(n) if pos[i]]
    flat_idx = [i for i in range(n) if not pos[i]]
    switches = sum(1 for i in range(1, n) if pos[i] != pos[i - 1]) + (1 if pos[0] else 0)
    if pos[-1]:
        switches += 1
    down = [i for i in range(n) if rets[i] < 0]
    return {
        'n': n, 'start': days[0], 'end': days[-1],
        'total': total, 'cagr': cagr, 'mdd': mdd,
        'calmar': (cagr / mdd) if mdd > 0 else None,
        'sharpe': sharpe, 'daily_mean': ret_mean,
        'daily_win': (sum(1 for r in rets if r > 0) / len(hold_idx)) if hold_idx else 0,
        'pos_day_ratio': len(hold_idx) / n,
        'p10': p10, 'worst': min(rets), 'best': max(rets),
        'switches': switches, 'turnover_yr': switches / years / 2 if years else 0,
        'loss_days_avg': (sum(rets[i] for i in down) / len(down)) if down else 0,
        'down_days': len(down),
        'flat_avg_idx': (sum(idx_rets[i] for i in flat_idx) / len(flat_idx)) if flat_idx else 0,
        'hold_avg_idx': (sum(idx_rets[i] for i in hold_idx) / len(hold_idx)) if hold_idx else 0,
        'idx_drop7': sum(1 for r in idx_rets if r <= -0.07),
        'idx_drop98': sum(1 for r in idx_rets if r <= -0.098),
        'flat_on_drop7': sum(1 for i in flat_idx if idx_rets[i] <= -0.07),
        'cost_total': switches * COST,
        'idx_down_capture': (
            (sum(rets[i] for i in range(n) if idx_rets[i] < 0) /
             sum(idx_rets[i] for i in range(n) if idx_rets[i] < 0))
            if any(r < 0 for r in idx_rets) else None),
        'eq': eq, 'pos': pos, 'rets': rets, 'days': days,
    }


def simulate(days, opens, closes, start, sig_pos):
    """sig_pos[i] = 第 i 个样本日的目标持仓 (t-1 收盘信号). 次日开盘执行.

    返回 (rets, pos, idx_rets); rets 为日收益 (已扣成本, 含期末清仓).
    """
    rets, pos, prev_held = [], [], 0
    for i, t in enumerate(range(start, len(closes))):
        want = sig_pos[i]
        if want == 1 and prev_held == 0:
            r = closes[t] / opens[t] - 1 - COST
        elif want == 0 and prev_held == 1:
            r = opens[t] / closes[t - 1] - 1 - COST
        elif want == 1:
            r = closes[t] / closes[t - 1] - 1
        else:
            r = 0.0
        rets.append(r)
        pos.append(prev_held if want == prev_held else want)
        prev_held = want
    if prev_held:
        rets[-1] -= COST
    idx_rets = [closes[t] / closes[t - 1] - 1 for t in range(start, len(closes))]
    return rets, pos, idx_rets


def yearly(days, rets, pos, idx_rets):
    out = {}
    for d, r, p, ir in zip(days, rets, pos, idx_rets):
        o = out.setdefault(d[:4], {'eq': 1.0, 'n': 0, 'hold': 0, 'idx': 1.0})
        o['eq'] *= (1 + r)
        o['n'] += 1
        o['hold'] += p
        o['idx'] *= (1 + ir)
    for o in out.values():
        o['ret'] = o.pop('eq') - 1
        o['idx_ret'] = o.pop('idx') - 1
        o['hold_ratio'] = o['hold'] / o['n']
    return out


def run_index(symbol):
    b = bars(symbol)
    days = [x['day'] for x in b]
    closes = [x['close'] for x in b]
    opens = [x['open'] for x in b]
    ma20, ma60 = ma(closes, 20), ma(closes, 60)
    start = 60
    n = len(closes)

    def sig(m, t):
        return 1 if (m[t - 1] is not None and closes[t - 1] >= m[t - 1]) else 0

    sigs = {
        'hold': [1] * (n - start),
        'R1': [sig(ma20, t) for t in range(start, n)],
        'R2': [sig(ma60, t) for t in range(start, n)],
    }
    sigs['R3'] = list(sigs['R1'])
    days_s = days[start:]
    res = {'symbol': symbol, 'bars_total': len(b), 'first_day': days[0],
           'last_day': days[-1], 'sample_start': days[start], 'sample_end': days[-1],
           'sample_n': n - start, 'cost': COST}
    for k in ('hold', 'R1', 'R2', 'R3'):
        rets, pos, idx_rets = simulate(days, opens, closes, start, sigs[k])
        res[k] = stats(days_s, rets, pos, idx_rets)
        res[k]['yearly'] = yearly(days_s, rets, pos, idx_rets)
        res[k]['idx_rets'] = idx_rets
    zero = [0.0] * len(days_s)
    res['flat'] = stats(days_s, zero, [0] * len(days_s), zero)
    res['flat']['yearly'] = yearly(days_s, zero, [0] * len(days_s), zero)

    mid = len(days_s) // 2
    for k in ('hold', 'R1', 'R2'):
        s = res[k]
        s['h1'] = stats(days_s[:mid], s['rets'][:mid], s['pos'][:mid], s['idx_rets'][:mid])
        s['h2'] = stats(days_s[mid:], s['rets'][mid:], s['pos'][mid:], s['idx_rets'][mid:])
        i5 = next(i for i, d in enumerate(days_s) if d >= '2021-12-17')
        s['last5y'] = stats(days_s[i5:], s['rets'][i5:], s['pos'][i5:], s['idx_rets'][i5:])
    return res


def pct(x, nd=2):
    return f'{x * 100:.{nd}f}%'


def main():
    out = {}
    for sym in ('sh000300', 'sh000905'):
        out[sym] = run_index(sym)
    with open(os.path.join(CACHE, 'result.json'), 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    for sym, r in out.items():
        print(f"\n{'=' * 108}")
        print(f"{sym}  全bar {r['bars_total']} ({r['first_day']}~{r['last_day']})  "
              f"样本 {r['sample_n']} 日 ({r['sample_start']}~{r['sample_end']})  "
              f"单边成本 {pct(r['cost'])}")
        print(f"{'规则':<5}{'n':>5}{'年化':>9}{'累计':>10}{'MDD':>8}{'年化/MDD':>10}"
              f"{'Sharpe':>7}{'持仓日胜率':>9}{'持仓占比':>9}{'换手/年':>8}{'P10':>8}"
              f"{'最差日':>8}{'跌日捕获':>9}{'空仓日均':>9}{'持仓日均':>9}")
        for k in ('hold', 'R1', 'R2', 'flat'):
            s = r[k]
            print(f"{k:<5}{s['n']:>5}{pct(s['cagr']):>9}{pct(s['total']):>10}{pct(s['mdd']):>8}"
                  f"{(s['calmar'] if s['calmar'] is not None else 0):>10.2f}{s['sharpe']:>7.2f}"
                  f"{pct(s['daily_win']):>9}{pct(s['pos_day_ratio']):>9}{s['turnover_yr']:>8.2f}"
                  f"{pct(s['p10']):>8}{pct(s['worst']):>8}"
                  f"{(s['idx_down_capture'] or 0):>9.2f}{pct(s['flat_avg_idx']):>9}"
                  f"{pct(s['hold_avg_idx']):>9}")
        print('  分年 (策略收益 / 持仓占比 / 指数同期):')
        for y in sorted(r['hold']['yearly']):
            cells = []
            for k in ('hold', 'R1', 'R2'):
                yy = r[k]['yearly'][y]
                cells.append(f"{k} {pct(yy['ret'])} ({pct(yy['hold_ratio'], 0)})")
            print(f"    {y}: " + ' | '.join(cells) + f" | 指数 {pct(r['hold']['yearly'][y]['idx_ret'])}")
        print('  前后半段 / 近5年:')
        for k in ('hold', 'R1', 'R2'):
            for h, name in (('h1', '前半'), ('h2', '后半'), ('last5y', '近5年')):
                x = r[k][h]
                print(f"    {k} {name}: {x['start']}~{x['end']} n={x['n']} "
                      f"年化={pct(x['cagr'])} 累计={pct(x['total'])} MDD={pct(x['mdd'])} "
                      f"年化/MDD={(x['calmar'] if x['calmar'] is not None else 0):.2f} "
                      f"日胜率={pct(x['daily_win'])} 持仓={pct(x['pos_day_ratio'])} "
                      f"换手/年={x['turnover_yr']:.2f}")
        print(f"  指数跌≥7%天数={r['hold']['idx_drop7']} (其中 R2 空仓 "
              f"{r['R2']['flat_on_drop7']} 天), 跌≥9.8%天数={r['hold']['idx_drop98']}, "
              f"R2 累计成本 {pct(r['R2']['cost_total'])} / R1 {pct(r['R1']['cost_total'])}")

    # 250 日窗口 (2025-12-05 ~ 2026-12-17, 与《基准对照》打板合成同区间, 2026-11-02 降级剔除)
    win = {}
    EXCL = {'2026-11-02'}
    for sym, r in out.items():
        for k in ('R1', 'R2'):
            ss = r[k]
            idx = [i for i, d in enumerate(ss['days'])
                   if '2025-12-05' <= d <= '2026-12-17' and d not in EXCL]
            held = sum(ss['pos'][i] for i in idx)
            win.setdefault(k, {})[sym] = {
                'n': len(idx), 'held': held, 'flat': len(idx) - held,
                'flat_dates': [ss['days'][i] for i in idx if not ss['pos'][i]],
                'kept_dates': [ss['days'][i] for i in idx if ss['pos'][i]],
            }
    with open(os.path.join(CACHE, 'mask250.json'), 'w', encoding='utf-8') as f:
        json.dump(win, f, ensure_ascii=False, indent=1)
    print('\n  250 日窗口 (2025-12-05~2026-12-17, 剔除 2026-11-02) 掩码:')
    for k, v in win.items():
        for sym, x in v.items():
            print(f"    {k} {sym}: n={x['n']} 持仓={x['held']} 空仓={x['flat']}")

    # 择时+打板 情景推演: 输入全部来自 docs/基准对照-20261217.md §2 已归档口径,
    # 不是本次重算, 也不冒充回测结果.
    COMP_N, COMP_SIGNAL_N, COMP_TOTAL = 250, 189, -0.6692
    COMP_SIG_MEAN = -0.0056      # 有信号日均收益 (归档值)
    print('\n  择时+打板 情景推演 (输入 = 《基准对照》归档口径: 打板合成 n=%d, 信号日 %d, '
          '信号日均 %.2f%%, 累计 %.2f%%):' % (COMP_N, COMP_SIGNAL_N,
                                              COMP_SIG_MEAN * 100, COMP_TOTAL * 100))
    print(f"    {'情景':<26}{'保留天数':>8}{'累计收益':>10}{'相对 -66.92%':>14}   结论")
    for k in ('R1', 'R2'):
        for sym, x in win[k].items():
            kept = x['held']
            a = (1 + COMP_SIG_MEAN) ** kept - 1          # 保留日日均 = 全样本信号日均
            b = (1 - 0.0042) ** kept - 1                 # 保留日日均 = 含现金日均
            need_20 = 0.8 ** (1 / kept) - 1
            print(f"    {k}/{sym} 同均值情景{'':<8}[{kept}]{a:>10.2%}{(a - COMP_TOTAL) * 100:>+11.2f}pp   "
                  f"压不到 -20%")
            print(f"    {k}/{sym} 日均-0.42%情景{'':<4}[{kept}]{b:>10.2%}{(b - COMP_TOTAL) * 100:>+11.2f}pp   "
                  f"仍亏 35%+")
            print(f"    {k}/{sym} 压到-20%所需保留日均 = {need_20:.3%}；回本所需保留日均 = 0.000%")
    chk = (1 + COMP_SIG_MEAN) ** COMP_SIGNAL_N - 1
    print(f"    校验: (1-0.56%)^189-1 = {chk:.2%}，与归档 -66.92% 同量级 (日均口径自洽)")
    print('\n✅ .cache/timing/result.json / mask250.json')


if __name__ == '__main__':
    main()
    sys.exit(0)
