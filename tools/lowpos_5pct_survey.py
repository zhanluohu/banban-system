#!/usr/bin/env python3
"""低位买入「拿 2~10 个交易日、+5% 就走」的可判定条件度量 (只做观察, 不接策略).

用法
  python3 tools/lowpos_5pct_survey.py --fetch     # 首次: 拉名单/日K/涨停池 (约 3000 只 × 800 根)
  python3 tools/lowpos_5pct_survey.py             # 用缓存出报告
  LOWPOS_DIR=/path/to/cache python3 tools/lowpos_5pct_survey.py   # 指定缓存目录

口径 (与 docs/低位2-10日5%打法-条件验证-20261219.md 一致)
  数据     新浪日 K (不复权) → 单日收盘跌幅 > 11% 视为除权, 前复权
  股票池   新浪全市场快照 → 主板非 ST (600/601/603/605/000/001/002/003)
  窗口     最近 250 个交易日 (D+11 须已走完); lookback 250 个交易日
  位置     D 收盘 / max(high, D-249..D) - 1 <= -50%
  买入     D+1 开盘 (可成交价); D+1 开盘涨幅 >= 9.7% 剔除 (买不进)
  卖出     买入日之后第 1~10 个交易日 (合法 T+1); 任一日 high >= 买价*1.05 → 按
           max(当日开盘, 目标价) 成交; 到期未触及 → 第 10 个交易日收盘卖
  成本     双边合计 0.3%
  分组     成功 = 触及 +5%; 失败 = 未触及且到期收盘 <= 买价; 其余为「中间」, 不进两组
  去重     同一只票 11 个交易日内只取第一笔

只读 .cache, 不写仓库任何生产文件。
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.environ.get('LOWPOS_DIR') or os.path.join(ROOT, '.cache', 'lowpos5')
KDIR = os.path.join(DIR, 'kline')
ZDIR = os.path.join(DIR, 'ztpool')

LOOKBACK, SAMPLE_DAYS, HOLD = 250, 250, 10
TARGET, DD, GAP_MAX, COST = 0.05, -0.50, 0.097, 0.003
UA = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://finance.sina.com.cn/'}

ASSESS = [
    ('位置', 'dd250', '距250日高点跌幅', True),
    ('位置', 'pct250', '250日价格分位', True),
    ('位置', 'up_from_low60', '距60日低点涨幅', True),
    ('位置', 'days_since_high', '距250日高点天数', False),
    ('量能', 'turnover', '换手率%', False),
    ('量能', 'amount_yi', '成交额(亿)', False),
    ('量能', 'volratio', '量比(当日/前5日均)', True),
    ('量能', 'vol_trend5', '5日量能/前15日', True),
    ('结构', 'is_zt', '当日涨停', False),
    ('结构', 'zt20', '近20日涨停次数', False),
    ('结构', 'days_since_zt', '距最近涨停天数', False),
    ('结构', 'chg_d', '当日涨幅', True),
    ('结构', 'down_streak', '连续下跌天数', False),
    ('结构', 'ret5', '近5日涨幅', True),
    ('结构', 'ret20', '近20日涨幅', True),
    ('结构', 'amp20', '近20日振幅', True),
    ('结构', 'dist_ma20', '距MA20', True),
    ('结构', 'dist_ma60', '距MA60', True),
    ('时间', 'bottom_days', '底部横盘天数', False),
    ('时间', 'dd_streak', '跌幅≥50%持续天数', False),
]


# ---------------- 取数 ----------------

def _get(url, headers, timeout=15, decode='utf-8'):
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode(decode, 'ignore')
        except Exception:
            if i == 2:
                return None
            time.sleep(0.5 * (i + 1))
    return None


def fetch_universe():
    p = os.path.join(DIR, 'universe.json')
    if os.path.exists(p):
        return json.load(open(p))
    base = ('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
            'Market_Center.getHQNodeData?page={}&num=100&sort=symbol&asc=1&node=hs_a')
    rows = []
    for page in range(1, 70):
        txt = _get(base.format(page), UA, decode='gbk')
        if not txt:
            sys.exit(f'❌ 新浪全市场第 {page} 页失败 (不拿半份名单)')
        data = json.loads(txt)
        if not data:
            break
        rows += data
    out = []
    for r in rows:
        code, name = str(r.get('code', '')), str(r.get('name', ''))
        if not code.startswith(('600', '601', '603', '605', '000', '001', '002', '003')):
            continue
        if 'ST' in name.upper() or '退' in name:
            continue
        try:
            price, nmc = float(r['trade']), float(r['nmc']) * 1e4
        except (KeyError, TypeError, ValueError):
            continue
        if price > 0 and nmc > 0:
            out.append({'code': code, 'name': name, 'float_shares': round(nmc / price)})
    json.dump(out, open(p, 'w'))
    return out


def fetch_kline(code):
    cp = os.path.join(KDIR, f'{code}.json')
    if os.path.exists(cp):
        try:
            if json.load(open(cp)).get('rows'):
                return True
        except (OSError, ValueError):
            pass
    sym = ('sh' if code.startswith(('6', '9')) else 'sz') + code
    txt = _get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
               f'CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen=800', UA)
    if not txt:
        return False
    try:
        rows = [[b['day'], float(b['open']), float(b['high']), float(b['low']),
                 float(b['close']), float(b['volume'])] for b in json.loads(txt)]
    except (ValueError, KeyError, TypeError):
        return False
    json.dump({'rows': rows}, open(cp, 'w'))
    return True


def fetch_index():
    p = os.path.join(DIR, 'index.json')
    if os.path.exists(p):
        return json.load(open(p))['rows']
    txt = _get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/'
               'CN_MarketData.getKLineData?symbol=sh000300&scale=240&ma=no&datalen=800', UA)
    rows = [[b['day'], float(b['open']), float(b['high']), float(b['low']),
             float(b['close']), float(b['volume'])] for b in json.loads(txt)]
    json.dump({'rows': rows}, open(p, 'w'))
    return rows


def fetch_ztpool(days):
    """同花顺涨停池历史 (含涨停原因). 接口只回溯约 240 个交易日, 更早的日期当日返回空."""
    os.makedirs(ZDIR, exist_ok=True)
    fields = '199112,10,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9004'
    hdr = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://data.10jqka.com.cn/'}

    def one(day):
        cp = os.path.join(ZDIR, f'{day}.json')
        if os.path.exists(cp):
            return
        base = ('https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?page={}&limit=200'
                f'&field={fields}&filter=HS,GEM2STAR&order_field=330324&order_type=0&date='
                + day.replace('-', ''))
        rows = []
        for page in (1, 2, 3):
            txt = _get(base.format(page), hdr)
            if not txt:
                return
            obj = json.loads(txt)
            if obj.get('status_code') not in (0, '0'):
                return
            info = (obj.get('data') or {}).get('info') or []
            rows += [{'code': str(x['code']), 'reason': x.get('reason_type') or '',
                      'high_days': x.get('high_days'), 'turnover': x.get('turnover_rate')}
                     for x in info]
            if len(rows) >= ((obj.get('data') or {}).get('page') or {}).get('total', 0) or not info:
                break
        json.dump(rows, open(cp, 'w'), ensure_ascii=False)

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(one, days))


# ---------------- 指标 ----------------

def load_bars(code):
    p = os.path.join(KDIR, f'{code}.json')
    if not os.path.exists(p):
        return []
    return [{'day': d, 'o': o, 'h': h, 'l': l, 'c': c, 'v': v}
            for d, o, h, l, c, v in json.load(open(p)).get('rows') or [] if c > 0 and o > 0]


def adjust(bars):
    """以最新价为锚做前复权: 单日收盘跌幅 > 11% 视为除权, 该日收益记 0.

    fac[i-1] = fac[i] * r / eff  (正常日 eff=r → fac 不变; 除权日 eff=1 → 价格按 r 缩放)
    """
    n = len(bars)
    fac = [1.0] * n
    for i in range(n - 1, 0, -1):
        r = bars[i]['c'] / bars[i - 1]['c']
        eff = 1.0 if r < 0.89 else r
        fac[i - 1] = fac[i] * r / eff
    return [{'day': b['day'], 'o': b['o'] * fac[i], 'h': b['h'] * fac[i],
             'l': b['l'] * fac[i], 'c': b['c'] * fac[i], 'v': b['v']}
            for i, b in enumerate(bars)]


def exdiv_days(bars):
    return {i for i in range(1, len(bars)) if bars[i]['c'] / bars[i - 1]['c'] < 0.89}


def features(bars, i, shares):
    c = [b['c'] for b in bars]
    h = [b['h'] for b in bars]
    l = [b['l'] for b in bars]
    v = [b['v'] for b in bars]
    wh, wl = h[i - LOOKBACK + 1:i + 1], l[i - LOOKBACK + 1:i + 1]
    hi, lo = max(wh), min(wl)
    f = {'dd250': c[i] / hi - 1,
         'pct250': (c[i] - lo) / (hi - lo) if hi > lo else None,
         'up_from_low60': c[i] / min(l[i - 59:i + 1]) - 1,
         'days_since_high': i - (i - LOOKBACK + 1 + wh.index(hi)),
         'turnover': v[i] / shares * 100 if shares else None,
         'amount_yi': v[i] * (bars[i]['o'] + bars[i]['h'] + bars[i]['l'] + c[i]) / 4 / 1e8,
         'volratio': v[i] / statistics.mean(v[i - 5:i]) if statistics.mean(v[i - 5:i]) else None,
         'vol_trend5': (statistics.mean(v[i - 4:i + 1]) / statistics.mean(v[i - 19:i - 4])
                        if statistics.mean(v[i - 19:i - 4]) else None),
         'chg_d': c[i] / c[i - 1] - 1,
         'ret5': c[i] / c[i - 5] - 1,
         'ret20': c[i] / c[i - 20] - 1,
         'amp20': max(h[i - 19:i + 1]) / min(l[i - 19:i + 1]) - 1,
         'dist_ma20': c[i] / statistics.mean(c[i - 19:i + 1]) - 1,
         'dist_ma60': c[i] / statistics.mean(c[i - 59:i + 1]) - 1}
    f['is_zt'] = 1 if f['chg_d'] >= 0.098 else 0
    zt20, since = 0, None
    for k in range(60):
        if i - k - 1 < 0:
            break
        if c[i - k] / c[i - k - 1] - 1 >= 0.098:
            if k < 20:
                zt20 += 1
            if since is None:
                since = k
    f['zt20'], f['days_since_zt'] = zt20, since
    k = 0
    while i - k - 1 >= 0 and c[i - k] < c[i - k - 1]:
        k += 1
    f['down_streak'] = k
    n, j = 0, i
    while j - LOOKBACK + 1 >= 0:
        lo2, hi2 = min(l[j - LOOKBACK + 1:j + 1]), max(h[j - LOOKBACK + 1:j + 1])
        if hi2 <= lo2 or (c[j] - lo2) / (hi2 - lo2) > 0.20:
            break
        n, j = n + 1, j - 1
    f['bottom_days'] = n
    m, j = 0, i
    while j - LOOKBACK + 1 >= 0:
        if c[j] / max(h[j - LOOKBACK + 1:j + 1]) - 1 <= DD:
            m, j = m + 1, j - 1
        else:
            break
    f['dd_streak'] = m
    return f


# ---------------- 样本 ----------------

def build(uni, cal, offset=0):
    fs = {x['code']: x['float_shares'] for x in uni}
    names = {x['code']: x['name'] for x in uni}
    end = len(cal) - HOLD - 2 - offset
    start = end - SAMPLE_DAYS + 1
    sk, samples = defaultdict(int), []
    for code, sh in fs.items():
        raw = load_bars(code)
        ex = exdiv_days(raw)          # 除权日必须在原始序列上识别 (复权后已无 >11% 跌幅)
        bars = adjust(raw)
        if len(bars) < LOOKBACK + 5:
            sk['k线不足'] += 1
            continue
        by = {b['day']: k for k, b in enumerate(bars)}
        last = -10 ** 9
        for di in range(start, end + 1):
            day = cal[di]
            i = by.get(day)
            if i is None or i < LOOKBACK - 1:
                sk['D无K线'] += 1
                continue
            if bars[i]['c'] / max(b['h'] for b in bars[i - LOOKBACK + 1:i + 1]) - 1 > DD:
                continue
            if di - last < HOLD + 1:
                sk['重叠去重'] += 1
                continue
            oi = by.get(cal[di + 1])
            if oi is None:
                sk['D+1停牌'] += 1
                continue
            buy = bars[oi]['o']
            if buy / bars[i]['c'] - 1 >= GAP_MAX:
                sk['D+1开盘买不进'] += 1
                continue
            win = [(k, by.get(cal[di + 1 + k])) for k in range(1, HOLD + 1)]
            if any(j is None for _, j in win):
                sk['窗口停牌/未走完'] += 1
                continue
            # 持有期内除权 (调整前后价格不可比) → 剔除
            if any(oi <= e <= oi + HOLD + 1 for e in ex):
                sk['持有期除权'] += 1
                continue
            tgt = buy * (1 + TARGET)
            hit, px = None, None
            for k, j in win:
                if bars[j]['h'] >= tgt:
                    hit, px = k, (bars[j]['o'] if bars[j]['o'] > tgt else tgt)
                    break
            if hit is None:
                px = bars[win[-1][1]]['c']
                ret = px / buy - 1
                grp = 'fail' if ret <= 0 else 'middle'
            else:
                ret = px / buy - 1
                grp = 'success'
            f = features(bars, i, sh)
            f.update({'code': code, 'name': names.get(code), 'D': day,
                      'buy_day': bars[oi]['day'], 'buy': round(buy, 3),
                      'exit': round(px, 3), 'ret_gross': ret, 'ret_net': ret - COST,
                      'group': grp, 'hit_day': hit, 'open_gap': buy / bars[i]['c'] - 1})
            samples.append(f)
            last = di
    return samples, dict(sk), cal[start], cal[end]


# ---------------- 统计 ----------------

def mean(xs):
    return sum(xs) / len(xs) if xs else None


def qtl(xs, p):
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k // 1), math.ceil(k)
    return xs[lo] if lo == hi else xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def rank(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def auc(a, b):
    """P(成功组 > 失败组); <0.5 表示成功组数值更低."""
    r = rank(a + b)
    return (sum(r[:len(a)]) - len(a) * (len(a) + 1) / 2) / (len(a) * len(b))


def enrich_market(S, idx, cal):
    pos = {d: i for i, d in enumerate(cal)}
    out = []
    for x in S:
        p = pos[x['D']]
        k = x['hit_day'] or HOLD
        if p + 1 + k >= len(cal):
            continue
        x['idx_d'] = idx[x['D']][4] / idx[cal[p - 1]][4] - 1
        x['idx_fwd'] = idx[cal[p + 1 + k]][4] / idx[x['buy_day']][1] - 1
        x['excess'] = x['ret_net'] - x['idx_fwd']
        out.append(x)
    return out


def daily_t(g, key):
    by = defaultdict(list)
    for x in g:
        by[x['D']].append(x[key])
    dm = [mean(v) for v in by.values()]
    m = mean(dm)
    sd = statistics.stdev(dm)
    return m, m / (sd / math.sqrt(len(dm)))


def report(S, tag):
    print(f'\n=== {tag} ===')
    for g, name in (('success', '成功组'), ('fail', '失败组'), ('middle', '中间组')):
        part = [x for x in S if x['group'] == g]
        r = [x['ret_net'] for x in part]
        print(f'  {name} n={len(part):>6} ({len(part)/len(S):.1%}) 净收益均值 '
              f'{mean(r)*100:+.2f}% 中位 {qtl(r,.5)*100:+.2f}% P10 {qtl(r,.1)*100:+.1f}%')
    r = [x['ret_net'] for x in S]
    dm, t = daily_t(S, 'ret_net')
    de, te = daily_t(S, 'excess')
    print(f'  全池 净收益 {mean(r)*100:+.2f}% | 日级等权 {dm*100:+.2f}% (t={t:+.2f}) | '
          f'超额(扣沪深300同窗口) {mean([x["excess"] for x in S])*100:+.2f}% | '
          f'日级超额 {de*100:+.2f}% (t={te:+.2f})')

    succ = [x for x in S if x['group'] == 'success']
    fail = [x for x in S if x['group'] == 'fail']
    print(f'\n  -- A. 两组分布 (AUC=P(成功>失败), |AUC-0.5|>=0.05 记为有区分度) --')
    print(f'  {"类别":<4}{"字段":<20}{"成功中位":>10}{"失败中位":>10}{"AUC":>7}{"判定":>9}')
    for cat, key, label, _ in ASSESS:
        a = [x[key] for x in succ if x.get(key) is not None]
        b = [x[key] for x in fail if x.get(key) is not None]
        if len(a) < 30 or len(b) < 30:
            continue
        A = auc(a, b)
        d = abs(A - 0.5)
        v = '有区分度' if d >= 0.05 else ('弱' if d >= 0.02 else '分不开')
        fmt = (lambda z: f'{z*100:+.1f}%') if key in (
            'dd250', 'pct250', 'up_from_low60', 'chg_d', 'ret5', 'ret20', 'amp20',
            'dist_ma20', 'dist_ma60', 'vol_trend5', 'volratio') else (lambda z: f'{z:.2f}')
        print(f'  {cat:<4}{label:<20}{fmt(qtl(a,.5)):>10}{fmt(qtl(b,.5)):>10}{A:>7.3f}{v:>9}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fetch', action='store_true', help='先补数据 (名单/日K/涨停池)')
    ap.add_argument('--offset', type=int, default=0, help='0=最近250日, 250=上一窗口')
    a = ap.parse_args()
    os.makedirs(KDIR, exist_ok=True)
    uni = fetch_universe()
    cal = [r[0] for r in fetch_index()]
    if a.fetch:
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=16) as ex:
            list(ex.map(fetch_kline, [x['code'] for x in uni]))
        print(f'日K 就绪 {time.time()-t0:.0f}s')
        fetch_ztpool(cal[-330:-9])
    S, sk, d0, d1 = build(uni, cal, a.offset)
    if not S:
        sys.exit('❌ 无样本 (先 --fetch)')
    idx = {r[0]: r for r in fetch_index()}
    S = enrich_market(S, idx, cal)
    print(f'样本窗口 {d0} ~ {d1} | 剔除 {sk}')
    report(S, f'offset={a.offset}')


if __name__ == '__main__':
    main()
